"""HTTP dispatch for M2d routing service + per-app routing endpoints."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .app_providers import AppProviderStore
from .app_registry import APP_IDS
from .app_switching import AppSwitchService
from .config_engine import IntentJournal
from .gateway.aggregation import AggregationService
from .gateway.pipeline import DEFAULT_ROUTE_SETTINGS
from .gateway.service import RoutingService
from .routing_clients import RoutingClientService, ROUTING_APPS
from .writers import (
    ExternalChangeError,
    NeedsRoutingError,
    WriterError,
)

_APP_ROUTING_RE = re.compile(r"^/api/apps/([a-z0-9-]+)/routing/?$")
_APP_ROUTING_QUEUE_RE = re.compile(r"^/api/apps/([a-z0-9-]+)/routing/queue/?$")
_APP_ROUTING_APPLY_RE = re.compile(r"^/api/apps/([a-z0-9-]+)/routing/apply/?$")
_APP_ROUTING_MODELS_RE = re.compile(r"^/api/apps/([a-z0-9-]+)/routing/models/?$")
_APP_CODEX_RESTART_RE = re.compile(r"^/api/apps/codex/routing/restart/?$")
_APP_FAILOVER_RE = re.compile(r"^/api/apps/([a-z0-9-]+)/failover-settings/?$")

_STATE_KEYS = {"mode", "active_card_id", "direct_card_id", "failover_enabled"}


def _cards(daemon: Any) -> AppProviderStore:
    cards = getattr(daemon, "_app_providers", None)
    if cards is None:
        cards = AppProviderStore(daemon.store, vault=getattr(daemon, "vault", None))
        try:
            daemon._app_providers = cards
        except Exception:  # noqa: BLE001
            pass
    return cards


def _switcher(daemon: Any) -> AppSwitchService:
    service = getattr(daemon, "_app_switch_service", None)
    if service is None:
        db_dir = Path(daemon.store.db_path).parent
        backup_root = getattr(daemon, "backup_root", None) or (db_dir / "backups")
        service = AppSwitchService(
            daemon.store,
            vault=getattr(daemon, "vault", None),
            cards=_cards(daemon),
            backup_root=Path(backup_root),
            journal=IntentJournal(db_dir),
            home=getattr(daemon, "home", None),
            platform=getattr(daemon, "platform", None),
            env=getattr(daemon, "env", None),
        )
        try:
            daemon._app_switch_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def _routing_service(daemon: Any) -> RoutingService:
    service = getattr(daemon, "_routing_service", None)
    if service is None:
        service = RoutingService(
            _cards(daemon),
            vault=getattr(daemon, "vault", None),
            store=daemon.store,
        )
        try:
            daemon._routing_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def _routing_clients(daemon: Any) -> RoutingClientService:
    service = getattr(daemon, "_routing_clients_service", None)
    if service is None:
        service = RoutingClientService(
            daemon.store,
            _cards(daemon),
            getattr(daemon, "vault", None),
            switcher=_switcher(daemon),
        )
        try:
            daemon._routing_clients_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def _lifecycle(daemon: Any) -> Any:
    from .routing_lifecycle import RoutingLifecycle

    lifecycle = getattr(daemon, "_routing_lifecycle", None)
    if lifecycle is None:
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


def _summary(daemon: Any, app_id: str, service: Any = None) -> dict:
    routing = service or _routing_service(daemon)
    cards = _cards(daemon)
    state = cards.get_state(app_id)
    settings = routing.routes.get_settings(app_id)
    queue = routing.routes.get_failover_queue(app_id)
    candidates = routing.routes.resolve_candidates(app_id)
    prefix = app_id + ":"
    breaker = {
        key: value
        for key, value in routing.breaker.snapshot().items()
        if key.startswith(prefix)
    }
    return {
        "app_id": app_id,
        "state": state,
        "settings": settings,
        "failover_queue": queue,
        "candidates": candidates,
        "breaker": breaker,
    }


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]

    from .m3_routes import handle as handle_m3

    if handle_m3(daemon, handler, method, path):
        return True

    if method == "GET":
        if clean_path == "/api/routing/status":
            if handler._auth() is None:
                return True
            service = _routing_service(daemon)
            payload = service.status()
            payload["config"] = service.get_config()
            apps = {}
            for app_id in ROUTING_APPS:
                try:
                    apps[app_id] = _summary(daemon, app_id, service=service)
                except KeyError:
                    continue
            payload["apps"] = apps
            payload["routed_apps"] = _routing_clients(daemon).routed_apps()
            handler._send(200, payload)
            return True
        if clean_path == "/api/routing/service":
            if handler._auth() is None:
                return True
            handler._send(200, _routing_service(daemon).get_config())
            return True
        if clean_path == "/api/routing/lifecycle":
            if handler._auth() is None:
                return True
            service = _routing_service(daemon)
            handler._send(
                200,
                {
                    "last_startup": getattr(daemon, "_routing_lifecycle_result", None),
                    "service": service.status(),
                    "routed_apps": _routing_clients(daemon).routed_apps(),
                },
            )
            return True
        if clean_path == "/api/routing/failovers":
            if handler._auth() is None:
                return True
            query = parse_qs(urlsplit(path).query)
            app_id = (query.get("app") or [""])[0] or None
            if app_id is not None and app_id not in APP_IDS:
                handler._send(404, {"error": "app_not_found"})
                return True
            try:
                limit = int((query.get("limit") or ["50"])[0])
            except (TypeError, ValueError):
                limit = 50
            service = _routing_service(daemon)
            handler._send(
                200,
                {
                    "failovers": service.usage.list_failovers(app_id, limit=limit),
                    "apps": list(ROUTING_APPS),
                },
            )
            return True
        match = _APP_ROUTING_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            app_id = match.group(1)
            try:
                handler._send(200, _summary(daemon, app_id))
            except KeyError:
                handler._send(404, {"error": "app_not_found"})
            return True
        match = _APP_FAILOVER_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            app_id = match.group(1)
            try:
                settings = _routing_service(daemon).routes.get_settings(app_id)
                handler._send(200, {"app_id": app_id, "settings": settings})
            except KeyError:
                handler._send(404, {"error": "app_not_found"})
            return True
        match = _APP_ROUTING_MODELS_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            app_id = match.group(1)
            try:
                service = _routing_service(daemon)
                aggregation = AggregationService(
                    _cards(daemon), routes=service.routes
                )
                handler._send(200, aggregation.payload(app_id))
            except KeyError:
                handler._send(404, {"error": "app_not_found"})
            return True
        return False

    if method == "PUT":
        if clean_path == "/api/routing/service":
            try:
                updated = _routing_service(daemon).update_config(handler._body())
                handler._send(200, updated)
            except (TypeError, ValueError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _APP_ROUTING_RE.match(clean_path)
        if match:
            app_id = match.group(1)
            try:
                data = handler._body()
                if not isinstance(data, dict):
                    raise ValueError("request body must be an object")
                allowed = _STATE_KEYS | set(DEFAULT_ROUTE_SETTINGS) | {"settings"}
                unknown = set(data) - allowed
                if unknown:
                    raise ValueError(
                        f"unknown routing fields: {', '.join(sorted(unknown))}"
                    )
                state_updates = {
                    key: data[key] for key in _STATE_KEYS if key in data
                }
                settings_updates: dict = {}
                if "settings" in data:
                    if not isinstance(data["settings"], dict):
                        raise ValueError("settings must be an object")
                    settings_updates.update(data["settings"])
                for key in DEFAULT_ROUTE_SETTINGS:
                    if key in data:
                        settings_updates[key] = data[key]
                service = _routing_service(daemon)
                if settings_updates:
                    service.routes.update_settings(app_id, settings_updates)
                if state_updates:
                    service.routes.update_state(app_id, state_updates)
                handler._send(200, _summary(daemon, app_id, service=service))
            except KeyError:
                handler._send(404, {"error": "app_not_found"})
            except (TypeError, ValueError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _APP_ROUTING_QUEUE_RE.match(clean_path)
        if match:
            app_id = match.group(1)
            try:
                data = handler._body()
                if not isinstance(data, dict):
                    raise ValueError("request body must be an object")
                queue = data.get("queue") if "queue" in data else data.get("card_ids")
                if queue is None:
                    raise ValueError("queue is required")
                service = _routing_service(daemon)
                service.routes.set_failover_queue(app_id, queue)
                handler._send(200, _summary(daemon, app_id, service=service))
            except KeyError:
                handler._send(404, {"error": "app_not_found"})
            except (TypeError, ValueError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _APP_FAILOVER_RE.match(clean_path)
        if match:
            app_id = match.group(1)
            try:
                data = handler._body()
                service = _routing_service(daemon)
                updated = service.routes.update_settings(app_id, data)
                handler._send(200, {"app_id": app_id, "settings": updated})
            except KeyError:
                handler._send(404, {"error": "app_not_found"})
            except (TypeError, ValueError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "POST":
        if clean_path == "/api/routing/start":
            service = _routing_service(daemon)
            try:
                service.start()
                handler._send(
                    200,
                    {
                        "ok": True,
                        "status": service.status(),
                        "config": service.get_config(),
                    },
                )
            except ValueError as exc:
                handler._send(409, {"error": str(exc)})
            return True
        if clean_path == "/api/routing/stop":
            service = _routing_service(daemon)
            service.stop()
            handler._send(
                200,
                {
                    "ok": True,
                    "status": service.status(),
                    "config": service.get_config(),
                },
            )
            return True
        if clean_path == "/api/routing/rotate-key":
            service = _routing_service(daemon)
            try:
                masked = service.rotate_access_key()
                handler._send(
                    200,
                    {
                        "ok": True,
                        "access_key_masked": masked,
                        "config": service.get_config(),
                    },
                )
            except RuntimeError as exc:
                handler._send(503, {"error": str(exc)})
            return True
        if clean_path == "/api/routing/switch-all-direct":
            handler._send(200, _routing_clients(daemon).switch_all_direct())
            return True
        if clean_path == "/api/routing/reconcile":
            try:
                result = _lifecycle(daemon).startup()
                try:
                    daemon._routing_lifecycle_result = result
                except Exception:  # noqa: BLE001
                    pass
                handler._send(200, result)
            except Exception as exc:  # noqa: BLE001
                handler._send(500, {"error": "reconcile_failed", "detail": str(exc)})
            return True
        if _APP_CODEX_RESTART_RE.match(clean_path):
            handler._send(200, AggregationService.codex_restart_payload())
            return True
        match = _APP_ROUTING_APPLY_RE.match(clean_path)
        if match:
            app_id = match.group(1)
            try:
                body = handler._body()
                if body is None:
                    body = {}
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                service = _routing_service(daemon)
                if app_id not in APP_IDS:
                    raise KeyError("app_not_found")
                if not service.is_running() and service.get_config()["port"] == 0:
                    raise ValueError("routing_service_not_started")
                address = service.address()
                access_key = service.access_key()
                result = _routing_clients(daemon).apply(
                    app_id,
                    address,
                    access_key,
                    model=body.get("model"),
                    dry_run=bool(body.get("dry_run", False)),
                )
                handler._send(200, result)
            except KeyError:
                handler._send(404, {"error": "app_not_found"})
            except ExternalChangeError as exc:
                handler._send(409, {"error": "external_change", "detail": str(exc)})
            except NeedsRoutingError as exc:
                handler._send(409, {"error": "needs_routing", "detail": str(exc)})
            except (RuntimeError,) as exc:
                handler._send(503, {"error": str(exc)})
            except (TypeError, ValueError, WriterError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    return False


__all__ = ["handle"]
