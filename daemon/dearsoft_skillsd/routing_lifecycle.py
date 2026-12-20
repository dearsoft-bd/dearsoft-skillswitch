"""Routing lifecycle: daemon startup recovery, re-attach and quit restore (M2f).

Wires crash-safe routing intents, auto-start of the loopback routing service,
re-application of routed client configs after address/key changes or drift,
and optional restore-direct-on-quit.
"""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from .routing_clients import (
    ROUTING_APP_MOUNTS,
    ROUTING_APPS,
    RoutingClientService,
)


def _intent_payload(raw: Any) -> Dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


class RoutingLifecycle:
    def __init__(
        self,
        store: Any,
        cards: Any,
        *,
        vault: Any = None,
        service: Any = None,
        clients: Optional[RoutingClientService] = None,
    ) -> None:
        self.store = store
        self.cards = cards
        self.vault = vault
        self.service = service
        self.clients = clients or RoutingClientService(
            store, cards, vault
        )

    # -- intents ---------------------------------------------------------

    def _pending_intents(self) -> List[Dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM routing_intents "
                "WHERE state IN ('pending','interrupted') "
                "ORDER BY created_at ASC, id ASC"
            ).fetchall()
        result: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["payload"] = _intent_payload(item.get("payload_json"))
            result.append(item)
        return result

    def _set_intent_state(self, intent_id: str, state: str) -> None:
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE routing_intents SET state=?, updated_at=? WHERE id=?",
                (state, time.time(), intent_id),
            )
            self.store._conn.commit()

    def recover_pending_intents(self) -> List[Dict[str, Any]]:
        pending = self._pending_intents()
        if not pending:
            return []
        running = bool(self.service and self.service.is_running())
        address = self.service.address() if running else None
        key = self.service.access_key() if running else None
        results: List[Dict[str, Any]] = []
        for intent in pending:
            intent_id = intent["id"]
            app_id = intent.get("app_id") or ""
            entry: Dict[str, Any] = {
                "intent_id": intent_id,
                "app_id": app_id,
                "previous_state": intent.get("state"),
            }
            if app_id not in ROUTING_APPS:
                self._set_intent_state(intent_id, "failed")
                entry.update({"state": "failed", "error": "unsupported_app"})
                results.append(entry)
                continue
            if not running or not address or not key:
                if intent.get("state") == "pending":
                    self._set_intent_state(intent_id, "interrupted")
                entry.update({"state": "interrupted"})
                results.append(entry)
                continue
            payload = intent.get("payload") or {}
            try:
                applied = self.clients.apply(
                    app_id,
                    address,
                    key,
                    model=payload.get("model"),
                )
            except Exception as exc:  # noqa: BLE001
                self._set_intent_state(intent_id, "failed")
                entry.update({"state": "failed", "error": str(exc)})
                results.append(entry)
                continue
            if applied.get("ok"):
                self._set_intent_state(intent_id, "recovered")
                entry.update(
                    {
                        "state": "recovered",
                        "new_intent_id": applied.get("intent_id"),
                    }
                )
            else:
                self._set_intent_state(intent_id, "failed")
                entry.update({"state": "failed", "error": "apply_failed"})
            results.append(entry)
        return results

    # -- service + clients ----------------------------------------------

    def start_service_if_configured(self) -> Dict[str, Any]:
        if self.service is None:
            return {"started": False, "reason": "service_unavailable"}
        config = self.service.get_config()
        if self.service.is_running():
            return {"started": False, "running": True, "reason": "already_running"}
        if not config.get("auto_start"):
            return {"started": False, "running": False, "reason": "auto_start_disabled"}
        try:
            self.service.start()
        except Exception as exc:  # noqa: BLE001
            return {
                "started": False,
                "running": False,
                "reason": "start_failed",
                "error": str(exc),
            }
        return {
            "started": True,
            "running": True,
            "address": self.service.address(),
        }

    def _client_drift(
        self, app_id: str, stored: Dict[str, Any], address: str, key: str
    ) -> tuple[bool, str]:
        expected_base = address + ROUTING_APP_MOUNTS[app_id]
        if stored.get("base_url") != expected_base:
            return True, "address_changed"
        try:
            preview = self.clients.apply(
                app_id,
                address,
                key,
                model=stored.get("model"),
                dry_run=True,
            )
        except Exception:  # noqa: BLE001
            return True, "preview_failed"
        if not preview.get("ok"):
            return True, "preview_not_ok"
        result = preview.get("result")
        files: List[Any] = []
        if isinstance(result, dict):
            changed_files = result.get("changed_files")
            if isinstance(changed_files, list) and changed_files:
                return True, "config_drifted"
            for candidate in (result.get("preview"), result.get("files")):
                if isinstance(candidate, list):
                    files.extend(candidate)
        if any(isinstance(item, dict) and item.get("changed") for item in files):
            return True, "config_drifted"
        return False, ""

    def reconcile_routed_clients(self) -> Dict[str, Any]:
        routed = self.clients.routed_apps()
        if not routed:
            return {"ok": True, "results": [], "reattached": []}
        running = bool(self.service and self.service.is_running())
        if not running:
            return {
                "ok": True,
                "skipped": "service_not_running",
                "results": [],
                "reattached": [],
            }
        address = self.service.address()
        key = self.service.access_key()
        results: List[Dict[str, Any]] = []
        reattached: List[str] = []
        for app_id, stored in routed.items():
            if app_id not in ROUTING_APPS or not isinstance(stored, dict):
                continue
            needs, reason = self._client_drift(app_id, stored, address, key)
            if not needs:
                results.append(
                    {"app_id": app_id, "ok": True, "reattached": False}
                )
                continue
            try:
                applied = self.clients.apply(
                    app_id,
                    address,
                    key,
                    model=stored.get("model"),
                )
                ok = bool(applied.get("ok"))
                results.append(
                    {
                        "app_id": app_id,
                        "ok": ok,
                        "reattached": ok,
                        "reason": reason,
                    }
                )
                if ok:
                    reattached.append(app_id)
            except Exception as exc:  # noqa: BLE001
                results.append(
                    {
                        "app_id": app_id,
                        "ok": False,
                        "reattached": False,
                        "reason": reason,
                        "error": str(exc),
                    }
                )
        return {
            "ok": all(item.get("ok") for item in results),
            "results": results,
            "reattached": reattached,
        }

    # -- lifecycle entrypoints ------------------------------------------

    def startup(self) -> Dict[str, Any]:
        service_result = self.start_service_if_configured()
        recovered = self.recover_pending_intents()
        reconciled = self.reconcile_routed_clients()
        return {
            "ok": bool(
                service_result.get("reason") != "start_failed"
                and reconciled.get("ok", True)
            ),
            "service": service_result,
            "recovered_intents": recovered,
            "routed": reconciled,
        }

    def shutdown(self) -> Dict[str, Any]:
        restore_result: Optional[Dict[str, Any]] = None
        config = self.service.get_config() if self.service is not None else {}
        if config.get("restore_direct_on_quit") and self.clients.routed_apps():
            restore_result = self.clients.switch_all_direct()
        stopped = False
        if self.service is not None and self.service.is_running():
            self.service.stop()
            stopped = True
        return {
            "ok": bool(restore_result is None or restore_result.get("ok")),
            "restore_direct_on_quit": bool(config.get("restore_direct_on_quit")),
            "restored_direct": restore_result,
            "service_stopped": stopped,
        }


def _lifecycle_for(daemon: Any) -> RoutingLifecycle:
    lifecycle = getattr(daemon, "_routing_lifecycle", None)
    if lifecycle is not None:
        return lifecycle
    from .m2_routes import _cards, _routing_clients, _routing_service

    lifecycle = RoutingLifecycle(
        daemon.store,
        _cards(daemon),
        vault=getattr(daemon, "vault", None),
        service=_routing_service(daemon),
        clients=_routing_clients(daemon),
    )
    try:
        daemon._routing_lifecycle = lifecycle
    except Exception:  # noqa: BLE001
        pass
    return lifecycle


def startup_routing_lifecycle(daemon: Any) -> Dict[str, Any]:
    lifecycle = _lifecycle_for(daemon)
    result = lifecycle.startup()
    try:
        daemon._routing_lifecycle_result = result
    except Exception:  # noqa: BLE001
        pass
    return result


def shutdown_routing_lifecycle(daemon: Any) -> Dict[str, Any]:
    lifecycle = _lifecycle_for(daemon)
    result = lifecycle.shutdown()
    try:
        daemon._routing_lifecycle_result = result
    except Exception:  # noqa: BLE001
        pass
    return result


__all__ = [
    "RoutingLifecycle",
    "shutdown_routing_lifecycle",
    "startup_routing_lifecycle",
]
