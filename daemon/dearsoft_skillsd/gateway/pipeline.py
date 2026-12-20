"""Gateway v2 routing pipeline (M2c).

Ties together per-app routing modes (direct / failover routing / aggregation),
per-app route settings (timeouts, retries, circuit breaker), request/response
conversion, upstream streaming over ``http.client``, usage event recording and
failover logging.

The pipeline is transport-injectable so tests and future callers can swap in
fake upstreams without touching HTTP.
"""

from __future__ import annotations

import http.client
import json
import socket
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional
from urllib.parse import quote, urlsplit

from ..app_registry import APP_IDS
from . import rectifiers, stream
from .convert import (
    ADAPTERS,
    classify_path,
    convert_request,
    normalize_error,
    parse_request,
    parse_response,
    render_request,
    render_response,
)

APP_FOR_MOUNT = {
    "/grokbuild": "grokbuild",
    "/claude-desktop": "claude-desktop",
    "/claude": "claude",
    "/codex": "codex",
    "/gemini": "gemini",
    "/agy": "agy",
}
DEFAULT_APP_ID = "claude"

DEFAULT_ROUTE_SETTINGS: Dict[str, Any] = {
    "breaker_enabled": True,
    "failure_threshold": 3,
    "cooldown_seconds": 30,
    "half_open_max_calls": 1,
    "max_retries": 1,
    "retry_backoff_ms": 250,
    "timeout_ms": 60000,
    "first_byte_timeout_ms": 15000,
    "idle_timeout_ms": 30000,
    "max_failover_attempts": 10,
    "retry_statuses": [401, 403, 408, 429, 500, 502, 503, 504, 529],
    "failure_statuses": [408, 429, 500, 502, 503, 504, 529],
    "aggregation_roster": [],
    "default_card_id": None,
    "model_mapping": {},
}

_INT_SETTINGS = {
    "failure_threshold": (1, 20),
    "half_open_max_calls": (1, 5),
    "max_retries": (0, 5),
    "retry_backoff_ms": (0, 10000),
    "timeout_ms": (1000, 600000),
    "first_byte_timeout_ms": (100, 600000),
    "idle_timeout_ms": (100, 600000),
    "max_failover_attempts": (1, 20),
}
_STATUS_LIST_KEYS = ("retry_statuses", "failure_statuses")


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _json_bytes(payload: Any) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )


# ---------------------------------------------------------------------------
# Upstream transport abstraction
# ---------------------------------------------------------------------------


class TransportError(Exception):
    def __init__(
        self,
        message: str,
        *,
        kind: str = "connection",
        status: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.status = status


@dataclass
class UpstreamResponse:
    status: int
    headers: Dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    stream: Optional[Iterable[Any]] = None
    closer: Optional[Callable[[], None]] = None


class HttpTransport:
    """Real loopback/remote transport backed by ``http.client``."""

    def open(
        self,
        method: str,
        url: str,
        headers: Dict[str, str],
        body: bytes,
        *,
        timeout: float = 60.0,
        first_byte_timeout: Optional[float] = None,
        idle_timeout: Optional[float] = None,
        stream: bool = False,
    ) -> UpstreamResponse:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise TransportError("invalid upstream url", kind="invalid_url")
        timeout_s = max(0.1, float(timeout))
        conn_cls = (
            http.client.HTTPSConnection
            if parsed.scheme == "https"
            else http.client.HTTPConnection
        )
        conn = conn_cls(parsed.hostname, parsed.port, timeout=timeout_s)
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        try:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            response_headers = {key.lower(): value for key, value in response.getheaders()}
            if stream and 200 <= response.status < 300:
                def gen() -> Iterator[bytes]:
                    try:
                        while True:
                            chunk = response.read(8192)
                            if not chunk:
                                break
                            yield chunk
                    finally:
                        try:
                            response.close()
                        finally:
                            conn.close()

                def closer() -> None:
                    try:
                        response.close()
                    finally:
                        conn.close()

                return UpstreamResponse(
                    response.status,
                    response_headers,
                    stream=gen(),
                    closer=closer,
                )
            data = response.read()
            response.close()
            conn.close()
            return UpstreamResponse(response.status, response_headers, body=data)
        except socket.timeout as exc:
            conn.close()
            raise TransportError("upstream timeout", kind="timeout") from exc
        except (OSError, http.client.HTTPException) as exc:
            conn.close()
            raise TransportError(
                str(exc) or "upstream connection failed", kind="connection"
            ) from exc


# ---------------------------------------------------------------------------
# Circuit breaker
# ---------------------------------------------------------------------------


class CircuitBreaker:
    """Per app+card circuit breaker with closed/open/half-open states."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._entries: Dict[str, Dict[str, Any]] = {}

    def _now(self) -> float:
        return float(self._clock())

    def _entry(self, key: str) -> Dict[str, Any]:
        entry = self._entries.get(key)
        if entry is None:
            entry = {
                "state": "closed",
                "failures": 0,
                "opened_until": None,
                "half_open_calls": 0,
                "last_error": "",
                "updated_at": self._now(),
            }
            self._entries[key] = entry
        return entry

    def allow(self, key: str, settings: Optional[Dict[str, Any]] = None) -> bool:
        settings = settings or {}
        half_open_max = int(settings.get("half_open_max_calls", 1))
        entry = self._entry(key)
        now = self._now()
        if entry["state"] == "open":
            until = entry.get("opened_until")
            if until is not None and now < float(until):
                return False
            entry["state"] = "half_open"
            entry["half_open_calls"] = 0
            entry["updated_at"] = now
        if entry["state"] == "half_open":
            if entry["half_open_calls"] >= max(1, half_open_max):
                return False
            entry["half_open_calls"] += 1
            return True
        return True

    def record_success(self, key: str) -> None:
        entry = self._entry(key)
        entry["state"] = "closed"
        entry["failures"] = 0
        entry["opened_until"] = None
        entry["half_open_calls"] = 0
        entry["last_error"] = ""
        entry["updated_at"] = self._now()

    def record_failure(
        self,
        key: str,
        settings: Optional[Dict[str, Any]] = None,
        error: str = "",
    ) -> None:
        settings = settings or {}
        threshold = max(1, int(settings.get("failure_threshold", 3)))
        cooldown = max(0.0, float(settings.get("cooldown_seconds", 30)))
        entry = self._entry(key)
        now = self._now()
        entry["failures"] = int(entry.get("failures") or 0) + 1
        entry["last_error"] = str(error)[:500]
        entry["updated_at"] = now
        if entry["state"] == "half_open":
            entry["state"] = "open"
            entry["failures"] = max(entry["failures"], threshold)
            entry["opened_until"] = now + cooldown
            entry["half_open_calls"] = 0
        elif entry["failures"] >= threshold:
            entry["state"] = "open"
            entry["opened_until"] = now + cooldown
            entry["half_open_calls"] = 0

    def state(self, key: str) -> Dict[str, Any]:
        entry = self._entry(key)
        now = self._now()
        remaining = 0.0
        if entry["state"] == "open" and entry.get("opened_until") is not None:
            remaining = max(0.0, float(entry["opened_until"]) - now)
        return {
            "key": key,
            "state": entry["state"],
            "failures": entry["failures"],
            "opened_until": entry.get("opened_until"),
            "cooldown_remaining": remaining,
            "last_error": entry.get("last_error", ""),
            "updated_at": entry.get("updated_at"),
        }

    def snapshot(self) -> Dict[str, Dict[str, Any]]:
        return {key: dict(value) for key, value in self._entries.items()}

    def restore(self, snapshot: Dict[str, Any]) -> None:
        restored: Dict[str, Dict[str, Any]] = {}
        if not isinstance(snapshot, dict):
            return
        for key, value in snapshot.items():
            if not isinstance(key, str) or not isinstance(value, dict):
                continue
            state = value.get("state")
            if state not in ("closed", "open", "half_open"):
                continue
            restored[key] = {
                "state": state,
                "failures": int(value.get("failures") or 0),
                "opened_until": value.get("opened_until"),
                "half_open_calls": int(value.get("half_open_calls") or 0),
                "last_error": str(value.get("last_error") or ""),
                "updated_at": value.get("updated_at"),
            }
        self._entries = restored


# ---------------------------------------------------------------------------
# Per-app route configuration storage
# ---------------------------------------------------------------------------


class RoutingConfigStore:
    """Per-app routing mode, failover queue and route settings."""

    def __init__(self, store: Any, cards: Any = None) -> None:
        self.store = store
        self.cards = cards

    def _validate_app(self, app_id: str) -> None:
        if app_id not in APP_IDS:
            raise KeyError("app_not_found")

    def _card_belongs(self, app_id: str, card_id: Any) -> bool:
        if not isinstance(card_id, str) or not card_id:
            return False
        if self.cards is not None:
            card = self.cards.get_card(card_id)
            return bool(card and card.get("app_id") == app_id)
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT 1 FROM app_providers WHERE id=? AND app_id=?",
                (card_id, app_id),
            ).fetchone()
        return row is not None

    def _validate_value(self, app_id: str, key: str, value: Any) -> Any:
        if key in ("breaker_enabled",):
            if not isinstance(value, bool):
                raise ValueError(f"{key} must be a boolean")
            return value
        if key in _INT_SETTINGS:
            low, high = _INT_SETTINGS[key]
            if not _is_int(value) or not low <= value <= high:
                raise ValueError(
                    f"{key} must be an integer between {low} and {high}"
                )
            return value
        if key == "cooldown_seconds":
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not 1 <= float(value) <= 3600
            ):
                raise ValueError("cooldown_seconds must be between 1 and 3600")
            return value
        if key in _STATUS_LIST_KEYS:
            if not isinstance(value, list) or len(value) > 50:
                raise ValueError(f"{key} must be a list of up to 50 status codes")
            cleaned: List[int] = []
            for item in value:
                if not _is_int(item) or not 400 <= item <= 599:
                    raise ValueError(
                        f"{key} entries must be integer status codes between 400 and 599"
                    )
                if item not in cleaned:
                    cleaned.append(item)
            return cleaned
        if key == "aggregation_roster":
            if not isinstance(value, list) or len(value) > 100:
                raise ValueError("aggregation_roster must be a list of up to 100 card ids")
            cleaned_ids: List[str] = []
            for item in value:
                if not isinstance(item, str) or not item:
                    raise ValueError("aggregation_roster entries must be card id strings")
                if item in cleaned_ids:
                    raise ValueError("aggregation_roster contains duplicate card ids")
                if self.cards is not None and not self._card_belongs(app_id, item):
                    raise ValueError(f"aggregation_roster contains unknown card: {item}")
                cleaned_ids.append(item)
            return cleaned_ids
        if key == "default_card_id":
            if value in (None, ""):
                return None
            if not isinstance(value, str):
                raise ValueError("default_card_id must be a string or null")
            if self.cards is not None and not self._card_belongs(app_id, value):
                raise ValueError(f"default_card_id is not a card of {app_id}")
            return value
        if key == "model_mapping":
            if not isinstance(value, dict) or len(value) > 200:
                raise ValueError("model_mapping must be an object of up to 200 entries")
            cleaned_mapping: Dict[str, str] = {}
            for source, target in value.items():
                if (
                    not isinstance(source, str)
                    or not source.strip()
                    or len(source) > 200
                    or not isinstance(target, str)
                    or not target.strip()
                    or len(target) > 300
                ):
                    raise ValueError(
                        "model_mapping keys and values must be non-empty strings"
                    )
                cleaned_mapping[source.strip()] = target.strip()
            return cleaned_mapping
        raise ValueError(f"unknown routing setting: {key}")

    def _stored(self, app_id: str) -> Dict[str, Any]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT settings_json FROM app_route_config WHERE app_id=?",
                (app_id,),
            ).fetchone()
        if row is None:
            return {}
        try:
            value = json.loads(row["settings_json"] or "{}")
        except (TypeError, ValueError):
            value = {}
        return value if isinstance(value, dict) else {}

    def get_settings(self, app_id: str) -> Dict[str, Any]:
        self._validate_app(app_id)
        stored = self._stored(app_id)
        settings = {
            key: (
                list(value)
                if isinstance(value, list)
                else dict(value)
                if isinstance(value, dict)
                else value
            )
            for key, value in DEFAULT_ROUTE_SETTINGS.items()
        }
        for key in DEFAULT_ROUTE_SETTINGS:
            if key not in stored:
                continue
            try:
                settings[key] = self._validate_value(app_id, key, stored[key])
            except ValueError:
                continue
        return settings

    def update_settings(self, app_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        self._validate_app(app_id)
        if not isinstance(updates, dict):
            raise ValueError("routing settings must be an object")
        unknown = set(updates) - set(DEFAULT_ROUTE_SETTINGS)
        if unknown:
            raise ValueError(f"unknown routing settings: {', '.join(sorted(unknown))}")
        current_raw = self._stored(app_id)
        cleaned: Dict[str, Any] = {}
        for key in DEFAULT_ROUTE_SETTINGS:
            if key in current_raw:
                try:
                    cleaned[key] = self._validate_value(app_id, key, current_raw[key])
                except ValueError:
                    continue
        for key, value in updates.items():
            cleaned[key] = self._validate_value(app_id, key, value)
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO app_route_config (app_id, settings_json) VALUES (?,?) "
                "ON CONFLICT(app_id) DO UPDATE SET settings_json=excluded.settings_json",
                (app_id, json.dumps(cleaned, ensure_ascii=False)),
            )
            self.store._conn.commit()
        return self.get_settings(app_id)

    def get_failover_queue(self, app_id: str) -> List[str]:
        self._validate_app(app_id)
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT card_id FROM failover_queue WHERE app_id=? "
                "ORDER BY position, card_id",
                (app_id,),
            ).fetchall()
        queue: List[str] = []
        for row in rows:
            card_id = row["card_id"]
            if card_id not in queue and self._card_belongs(app_id, card_id):
                queue.append(card_id)
        return queue

    def set_failover_queue(self, app_id: str, card_ids: Any) -> List[str]:
        self._validate_app(app_id)
        if not isinstance(card_ids, list) or len(card_ids) > 100:
            raise ValueError("queue must be a list of up to 100 card ids")
        if len(set(card_ids)) != len(card_ids):
            raise ValueError("queue contains duplicate card ids")
        cleaned: List[str] = []
        for card_id in card_ids:
            if not isinstance(card_id, str) or not self._card_belongs(app_id, card_id):
                raise ValueError(f"queue contains unknown card: {card_id}")
            cleaned.append(card_id)
        with self.store._lock:
            self.store._conn.execute("BEGIN IMMEDIATE")
            try:
                self.store._conn.execute(
                    "DELETE FROM failover_queue WHERE app_id=?", (app_id,)
                )
                for position, card_id in enumerate(cleaned):
                    self.store._conn.execute(
                        "INSERT INTO failover_queue (app_id, card_id, position) "
                        "VALUES (?,?,?)",
                        (app_id, card_id, position),
                    )
                self.store._conn.commit()
            except Exception:
                self.store._conn.rollback()
                raise
        return cleaned

    def update_state(self, app_id: str, updates: Dict[str, Any]) -> Dict[str, Any]:
        self._validate_app(app_id)
        if not isinstance(updates, dict):
            raise ValueError("state must be an object")
        allowed = {"mode", "active_card_id", "direct_card_id", "failover_enabled"}
        unknown = set(updates) - allowed
        if unknown:
            raise ValueError(f"unknown state fields: {', '.join(sorted(unknown))}")
        if self.cards is None:
            raise ValueError("card store is required")
        state = self.cards.get_state(app_id)
        mode = updates.get("mode", state["mode"])
        if mode not in ("direct", "routing", "aggregation"):
            raise ValueError("mode must be direct, routing, or aggregation")
        failover_enabled = updates.get(
            "failover_enabled", bool(state.get("failover_enabled"))
        )
        if not isinstance(failover_enabled, bool):
            raise ValueError("failover_enabled must be a boolean")
        active_card_id = (
            updates["active_card_id"]
            if "active_card_id" in updates
            else state.get("active_card_id")
        )
        direct_card_id = (
            updates["direct_card_id"]
            if "direct_card_id" in updates
            else state.get("direct_card_id")
        )
        for field_name, value in (
            ("active_card_id", active_card_id),
            ("direct_card_id", direct_card_id),
        ):
            if value in (None, ""):
                continue
            if not isinstance(value, str) or not self._card_belongs(app_id, value):
                raise ValueError(f"{field_name} does not belong to {app_id}")
        with self.store._lock:
            self.store._conn.execute(
                """INSERT INTO app_provider_state
                   (app_id, mode, active_card_id, direct_card_id, failover_enabled, updated_at)
                   VALUES (?,?,?,?,?,?)
                   ON CONFLICT(app_id) DO UPDATE SET
                       mode=excluded.mode,
                       active_card_id=excluded.active_card_id,
                       direct_card_id=excluded.direct_card_id,
                       failover_enabled=excluded.failover_enabled,
                       updated_at=excluded.updated_at""",
                (
                    app_id,
                    mode,
                    active_card_id or None,
                    direct_card_id or None,
                    1 if failover_enabled else 0,
                    time.time(),
                ),
            )
            self.store._conn.commit()
        return self.cards.get_state(app_id)

    def resolve_candidates(self, app_id: str) -> List[str]:
        self._validate_app(app_id)
        if self.cards is None:
            raise ValueError("card store is required")
        state = self.cards.get_state(app_id)
        enabled_cards = self.cards.list_cards(app_id, enabled=True)
        enabled = {card["id"]: card for card in enabled_cards}
        mode = state.get("mode") or "direct"
        primary = state.get("active_card_id")
        if mode == "direct":
            return [primary] if primary in enabled else []
        if mode == "routing":
            if not state.get("failover_enabled"):
                return [primary] if primary in enabled else []
            queue = self.get_failover_queue(app_id)
            if not queue:
                queue = [card["id"] for card in enabled_cards]
            result: List[str] = []
            if primary in enabled:
                result.append(primary)
            for card_id in queue:
                if card_id in enabled and card_id not in result:
                    result.append(card_id)
            return result
        settings = self.get_settings(app_id)
        roster = [
            card_id
            for card_id in settings.get("aggregation_roster") or []
            if card_id in enabled
        ]
        if roster:
            return roster
        default_card = settings.get("default_card_id")
        if default_card in enabled:
            return [default_card]
        if primary in enabled:
            return [primary]
        return [card_id for card_id in enabled][:1]


# ---------------------------------------------------------------------------
# Usage events + failover log
# ---------------------------------------------------------------------------


class UsageEventStore:
    def __init__(self, store: Any) -> None:
        self.store = store

    def record(self, event: Dict[str, Any]) -> int:
        details = event.get("details")
        details_json = None
        if details is not None:
            try:
                details_json = json.dumps(details, ensure_ascii=False, separators=(",", ":"))
            except (TypeError, ValueError):
                details_json = "{}"
        values = {
            "ts": float(event.get("ts") or time.time()),
            "app_id": event.get("app_id"),
            "card_id": event.get("card_id"),
            "provider_label": event.get("provider_label"),
            "model": str(event.get("model") or ""),
            "requested_model": str(event.get("requested_model") or ""),
            "input_tokens": int(event.get("input_tokens") or 0),
            "output_tokens": int(event.get("output_tokens") or 0),
            "cache_read_tokens": int(event.get("cache_read_tokens") or 0),
            "cache_write_tokens": int(event.get("cache_write_tokens") or 0),
            "cost_usd": float(event.get("cost_usd") or 0),
            "latency_ms": event.get("latency_ms"),
            "ttft_ms": event.get("ttft_ms"),
            "speed_tps": event.get("speed_tps"),
            "status_code": event.get("status_code"),
            "source": str(event.get("source") or "gateway"),
            "request_id": event.get("request_id"),
            "details_json": details_json,
        }
        with self.store._lock:
            cursor = self.store._conn.execute(
                """INSERT INTO usage_events
                   (ts, app_id, card_id, provider_label, model, requested_model,
                    input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
                    cost_usd, latency_ms, ttft_ms, speed_tps, status_code, source,
                    request_id, details_json)
                   VALUES (:ts,:app_id,:card_id,:provider_label,:model,:requested_model,
                        :input_tokens,:output_tokens,:cache_read_tokens,:cache_write_tokens,
                        :cost_usd,:latency_ms,:ttft_ms,:speed_tps,:status_code,:source,
                        :request_id,:details_json)""",
                values,
            )
            self.store._conn.commit()
            return int(cursor.lastrowid)

    def list_recent(
        self,
        *,
        app_id: Optional[str] = None,
        card_id: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if app_id:
            clauses.append("app_id=?")
            params.append(app_id)
        if card_id:
            clauses.append("card_id=?")
            params.append(card_id)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        limit = max(1, min(int(limit), 1000))
        with self.store._lock:
            rows = self.store._conn.execute(
                f"SELECT * FROM usage_events{where} ORDER BY id DESC LIMIT ?",
                (*params, limit),
            ).fetchall()
        result: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["details"] = json.loads(item.get("details_json") or "null")
            except (TypeError, ValueError):
                item["details"] = None
            item.pop("details_json", None)
            result.append(item)
        return result

    def record_failover(self, app_id: str, detail: Dict[str, Any]) -> int:
        with self.store._lock:
            cursor = self.store._conn.execute(
                "INSERT INTO guard_events (ts, app, action, detail) VALUES (?,?,?,?)",
                (
                    time.time(),
                    app_id,
                    "gateway_failover",
                    json.dumps(detail, ensure_ascii=False, separators=(",", ":")),
                ),
            )
            self.store._conn.commit()
            return int(cursor.lastrowid)

    def list_failovers(
        self, app_id: Optional[str] = None, limit: int = 50
    ) -> List[Dict[str, Any]]:
        limit = max(1, min(int(limit), 500))
        if app_id:
            query = (
                "SELECT id, ts, app, detail FROM guard_events "
                "WHERE action='gateway_failover' AND app=? ORDER BY id DESC LIMIT ?"
            )
            params = (app_id, limit)
        else:
            query = (
                "SELECT id, ts, app, detail FROM guard_events "
                "WHERE action='gateway_failover' ORDER BY id DESC LIMIT ?"
            )
            params = (limit,)
        with self.store._lock:
            rows = self.store._conn.execute(query, params).fetchall()
        result: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["detail"] = json.loads(item.get("detail") or "{}")
            except (TypeError, ValueError):
                item["detail"] = {}
            result.append(item)
        return result


# ---------------------------------------------------------------------------
# Pipeline result
# ---------------------------------------------------------------------------


@dataclass
class PipelineResult:
    status: int
    headers: Dict[str, str] = field(default_factory=dict)
    body: Optional[bytes] = None
    chunks: Optional[Iterator[str]] = None
    app_id: str = ""
    card_id: Optional[str] = None
    provider_label: str = ""
    request_id: str = ""
    error: Optional[str] = None
    attempts: List[Dict[str, Any]] = field(default_factory=list)
    usage: Dict[str, Any] = field(default_factory=dict)

    @property
    def is_stream(self) -> bool:
        return self.chunks is not None

    def body_json(self) -> Any:
        if self.body is None:
            return None
        return json.loads(self.body.decode("utf-8"))

    def read_stream(self) -> str:
        if self.chunks is None:
            return ""
        return "".join(self.chunks)


def _extract_error(body: Any, fallback: str) -> tuple[str, Optional[str]]:
    data: Any = None
    if isinstance(body, (bytes, bytearray)):
        try:
            data = json.loads(bytes(body).decode("utf-8"))
        except (UnicodeDecodeError, TypeError, ValueError):
            data = None
    elif isinstance(body, str):
        try:
            data = json.loads(body)
        except (TypeError, ValueError):
            data = None
    elif isinstance(body, dict):
        data = body
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            message = error.get("message") or error.get("code") or error.get("type")
            code = error.get("code") or error.get("type")
            if message:
                return str(message), (str(code) if code else None)
        elif isinstance(error, str) and error:
            return error, None
        for key in ("message", "detail"):
            if data.get(key):
                code = data.get("code")
                return str(data[key]), (str(code) if code else None)
    return fallback, None


class GatewayPipeline:
    """Convert + route + failover + usage recording for gateway requests."""

    def __init__(
        self,
        cards: Any,
        *,
        transport: Optional[Any] = None,
        routes: Optional[RoutingConfigStore] = None,
        breaker: Optional[CircuitBreaker] = None,
        usage: Optional[UsageEventStore] = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
        default_app: str = DEFAULT_APP_ID,
    ) -> None:
        self.cards = cards
        self.store = cards.store
        self.transport = transport or HttpTransport()
        self.routes = routes or RoutingConfigStore(self.store, cards=cards)
        self.breaker = breaker or CircuitBreaker(clock=clock)
        self.usage = usage or UsageEventStore(self.store)
        self.clock = clock
        self._sleep = sleep
        self.default_app = default_app

    # -- helpers ---------------------------------------------------------

    def _resolve_app(
        self,
        route: Dict[str, Any],
        app_id: Optional[str],
        headers: Dict[str, str],
    ) -> Optional[str]:
        if app_id:
            return app_id if app_id in APP_IDS else None
        header_app = (
            headers.get("x-dearsoft-app") or headers.get("x-ds-app") or ""
        ).strip()
        if header_app:
            return header_app if header_app in APP_IDS else None
        mount = route.get("mount")
        if mount in APP_FOR_MOUNT:
            return APP_FOR_MOUNT[mount]
        return self.default_app

    def _error_result(
        self,
        client_format: str,
        status: int,
        message: str,
        code: Optional[str] = None,
        *,
        app_id: str = "",
        card_id: Optional[str] = None,
        request_id: str = "",
        attempts: Optional[List[Dict[str, Any]]] = None,
    ) -> PipelineResult:
        payload = normalize_error(client_format, status, message, code)
        return PipelineResult(
            status=status,
            headers={"Content-Type": "application/json"},
            body=_json_bytes(payload),
            app_id=app_id,
            card_id=card_id,
            request_id=request_id,
            error=code,
            attempts=list(attempts or []),
        )

    @staticmethod
    def _upstream_headers(
        upstream_format: str,
        api_key: Optional[str],
        incoming: Dict[str, str],
        stream: bool,
    ) -> Dict[str, str]:
        headers: Dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if stream else "application/json",
        }
        for name in (
            "anthropic-version",
            "anthropic-beta",
            "openai-organization",
            "openai-project",
            "user-agent",
        ):
            if incoming.get(name):
                headers[name] = incoming[name]
        if upstream_format == "anthropic_messages":
            headers.setdefault("anthropic-version", "2023-06-01")
            if api_key:
                headers["x-api-key"] = api_key
        elif upstream_format == "gemini_native":
            if api_key:
                headers["x-goog-api-key"] = api_key
        else:
            if api_key:
                headers["Authorization"] = "Bearer " + api_key
        return headers

    @staticmethod
    def _upstream_url(
        base_url: str,
        full_url: bool,
        upstream_format: str,
        upstream_model: str,
        stream: bool,
    ) -> str:
        base = (base_url or "").rstrip("/")
        if full_url and base:
            return base
        if upstream_format == "gemini_native":
            model_id = (upstream_model or "").removeprefix("models/")
            action = (
                "streamGenerateContent?alt=sse" if stream else "generateContent"
            )
            if base.endswith("/v1beta") or base.endswith("/v1"):
                return f"{base}/models/{quote(model_id, safe='-._')}:{action}"
            return f"{base}/v1beta/models/{quote(model_id, safe='-._')}:{action}"
        if upstream_format == "anthropic_messages":
            path = "/v1/messages"
        elif upstream_format == "openai_chat":
            path = "/v1/chat/completions"
        elif upstream_format == "openai_responses":
            path = "/v1/responses"
        else:
            path = "/v1/chat/completions"
        if base.endswith("/v1") and path.startswith("/v1/"):
            return base + path[3:]
        return base + path

    @staticmethod
    def _select_upstream_model(
        card: Dict[str, Any],
        target: Any,
        mode: str,
        requested_model: str,
        forced_model: Optional[str],
    ) -> str:
        default_model = getattr(target, "default_model", None) or ""
        if forced_model is not None:
            return forced_model or default_model or ""
        if mode == "aggregation":
            return default_model or requested_model or ""
        if not requested_model:
            return default_model or ""
        settings = card.get("settings") if isinstance(card.get("settings"), dict) else {}
        mapping = settings.get("model_mapping")
        if isinstance(mapping, dict):
            mapped = mapping.get(requested_model)
            if isinstance(mapped, str) and mapped.strip():
                return mapped.strip()
        known: List[str] = []
        models = settings.get("models")
        if isinstance(models, list):
            for item in models:
                if isinstance(item, str) and item and item not in known:
                    known.append(item)
        if default_model and default_model not in known:
            known.append(default_model)
        if isinstance(mapping, dict):
            for value in mapping.values():
                if isinstance(value, str) and value and value not in known:
                    known.append(value)
        if known and requested_model not in known and default_model:
            return default_model
        return requested_model

    def _record_usage(
        self,
        *,
        app_id: str,
        card_id: Optional[str],
        provider_label: str,
        model: str,
        requested_model: str,
        usage: Optional[Dict[str, Any]],
        status_code: int,
        latency_ms: int,
        ttft_ms: Optional[int],
        attempts: List[Dict[str, Any]],
        client_format: str,
        upstream_format: str = "",
        stream_mode: bool = False,
        stop_reason: Optional[str] = None,
        request_id: str = "",
        source: str = "gateway",
    ) -> int:
        usage = usage if isinstance(usage, dict) else {}
        input_tokens = int(usage.get("input_tokens") or 0)
        output_tokens = int(usage.get("output_tokens") or 0)
        cache_read = int(
            usage.get("cache_read_input_tokens")
            or usage.get("cache_read_tokens")
            or 0
        )
        cache_write = int(
            usage.get("cache_creation_input_tokens")
            or usage.get("cache_write_tokens")
            or 0
        )
        speed_tps = None
        if output_tokens and latency_ms and latency_ms > 0:
            speed_tps = round(output_tokens / (latency_ms / 1000.0), 2)
        details = {
            "attempts": [dict(item) for item in attempts],
            "client_format": client_format,
            "upstream_format": upstream_format,
            "stream": bool(stream_mode),
            "stop_reason": stop_reason,
        }
        return self.usage.record(
            {
                "ts": self.clock(),
                "app_id": app_id,
                "card_id": card_id,
                "provider_label": provider_label,
                "model": model,
                "requested_model": requested_model,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cache_read_tokens": cache_read,
                "cache_write_tokens": cache_write,
                "latency_ms": int(max(0, latency_ms)),
                "ttft_ms": ttft_ms,
                "speed_tps": speed_tps,
                "status_code": status_code,
                "source": source,
                "request_id": request_id,
                "details": details,
            }
        )

    def _close_response(self, response: UpstreamResponse) -> None:
        closer = response.closer
        if closer is not None:
            try:
                closer()
            except Exception:
                pass

    def _consume_stream_to_canonical(
        self,
        response: UpstreamResponse,
        upstream_format: str,
        requested_model: str,
    ) -> Dict[str, Any]:
        parser_cls = stream.PARSERS.get(upstream_format)
        if parser_cls is None:
            raise TransportError("unknown upstream format", kind="invalid_format")
        parser = parser_cls()
        events: List[Dict[str, Any]] = []
        chunks = response.stream if response.stream is not None else iter([response.body])
        try:
            for chunk in chunks:
                text = (
                    chunk.decode("utf-8", errors="replace")
                    if isinstance(chunk, (bytes, bytearray))
                    else str(chunk)
                )
                events.extend(parser.feed(text))
            events.extend(parser.finish())
        finally:
            self._close_response(response)
        for event in events:
            if event.get("type") == "error":
                raise TransportError(
                    str(event.get("message") or "upstream stream error"),
                    kind="upstream_stream",
                    status=event.get("status"),
                )
        return stream.events_to_response(events, model=requested_model)

    def _render_synthetic_sse(
        self, client_format: str, canonical: Dict[str, Any], client_model: str
    ) -> str:
        renderer_cls = stream.RENDERERS.get(client_format)
        if renderer_cls is None:
            return ""
        renderer = renderer_cls(client_model=client_model)
        pieces: List[str] = []
        for event in stream.response_to_events(canonical):
            pieces.append(renderer.render(event))
        pieces.append(renderer.finish())
        return "".join(pieces)

    def _models_result(self, app_id: str) -> PipelineResult:
        state = self.cards.get_state(app_id)
        mode = state.get("mode") or "direct"
        settings = self.routes.get_settings(app_id)
        enabled_cards = self.cards.list_cards(app_id, enabled=True)
        by_id = {card["id"]: card for card in enabled_cards}
        prefix = False
        if mode == "aggregation":
            roster = [
                card_id
                for card_id in settings.get("aggregation_roster") or []
                if card_id in by_id
            ]
            if not roster:
                default_card = settings.get("default_card_id")
                if default_card in by_id:
                    roster = [default_card]
                elif state.get("active_card_id") in by_id:
                    roster = [state["active_card_id"]]
                else:
                    roster = [card["id"] for card in enabled_cards]
            candidate_ids = roster
            prefix = True
        else:
            candidate_ids = self.routes.resolve_candidates(app_id)
            if not candidate_ids and state.get("active_card_id") in by_id:
                candidate_ids = [state["active_card_id"]]
        data: List[Dict[str, Any]] = []
        for card_id in candidate_ids:
            card = by_id.get(card_id)
            if card is None:
                continue
            card_settings = card.get("settings") if isinstance(card.get("settings"), dict) else {}
            models: List[str] = []
            default_model = card_settings.get("default_model")
            if isinstance(default_model, str) and default_model:
                models.append(default_model)
            for item in card_settings.get("models") or []:
                if isinstance(item, str) and item and item not in models:
                    models.append(item)
            for model in models:
                model_id = (
                    "dearsoft/" + card_id + "/" + model if prefix else model
                )
                data.append(
                    {
                        "id": model_id,
                        "object": "model",
                        "owned_by": card_id,
                        "display_name": card["name"],
                    }
                )
        payload = {"object": "list", "data": data}
        return PipelineResult(
            status=200,
            headers={"Content-Type": "application/json"},
            body=_json_bytes(payload),
            app_id=app_id,
        )

    # -- main entrypoint -------------------------------------------------

    def handle(
        self,
        path: str,
        body: Any = None,
        headers: Optional[Dict[str, str]] = None,
        *,
        method: str = "POST",
        app_id: Optional[str] = None,
    ) -> PipelineResult:
        incoming = {
            str(key).lower(): str(value)
            for key, value in (headers or {}).items()
        }
        request_id = "gw-" + uuid.uuid4().hex[:16]
        route = classify_path(path)
        if route is None:
            return self._error_result(
                "openai_chat",
                404,
                "unsupported gateway path",
                "unsupported_gateway_path",
                request_id=request_id,
            )
        target_app = self._resolve_app(route, app_id, incoming)
        if target_app is None:
            return self._error_result(
                "openai_chat",
                400,
                "unknown app",
                "unknown_app",
                request_id=request_id,
            )
        if route.get("operation") == "models":
            return self._models_result(target_app)

        client_format = route.get("client_format") or "openai_chat"
        if method != "POST":
            return self._error_result(
                client_format,
                405,
                "method not allowed",
                "method_not_allowed",
                app_id=target_app,
                request_id=request_id,
            )
        if isinstance(body, (bytes, bytearray, str)):
            try:
                body = json.loads(
                    body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body
                )
            except (UnicodeDecodeError, TypeError, ValueError):
                return self._error_result(
                    client_format,
                    400,
                    "invalid request body",
                    "invalid_request_body",
                    app_id=target_app,
                    request_id=request_id,
                )
        if not isinstance(body, dict):
            return self._error_result(
                client_format,
                400,
                "request body must be an object",
                "invalid_request_body",
                app_id=target_app,
                request_id=request_id,
            )

        if route.get("operation") == "gemini_generate" and "alt=sse" in path.lower():
            client_stream = True
        else:
            client_stream = bool(body.get("stream")) or bool(route.get("stream"))
        requested_model = str(body.get("model") or route.get("model") or "").strip()
        state = self.cards.get_state(target_app)
        mode = state.get("mode") or "direct"
        settings = self.routes.get_settings(target_app)
        effective_model = requested_model
        route_mapping = settings.get("model_mapping")
        if isinstance(route_mapping, dict) and requested_model in route_mapping:
            mapped = route_mapping.get(requested_model)
            if isinstance(mapped, str) and mapped.strip():
                effective_model = mapped.strip()
        attempts: List[Dict[str, Any]] = []
        forced_upstream_model: Optional[str] = None

        candidate_ids: List[str]
        if mode == "direct":
            active = state.get("active_card_id") or state.get("direct_card_id")
            if not active:
                return self._error_result(
                    client_format,
                    503,
                    "no active provider card selected",
                    "no_active_card",
                    app_id=target_app,
                    request_id=request_id,
                )
            candidate_ids = [active]
        elif mode == "routing":
            candidate_ids = self.routes.resolve_candidates(target_app)
            if not candidate_ids:
                return self._error_result(
                    client_format,
                    503,
                    "no failover candidates configured",
                    "no_failover_candidates",
                    app_id=target_app,
                    request_id=request_id,
                )
        else:
            settings = self.routes.get_settings(target_app)
            enabled_ids = {
                card["id"] for card in self.cards.list_cards(target_app, enabled=True)
            }
            if effective_model.startswith("dearsoft/"):
                parts = effective_model.split("/", 2)
                card_id = parts[1] if len(parts) > 1 else ""
                remainder = parts[2] if len(parts) > 2 else ""
                roster = [
                    cid
                    for cid in settings.get("aggregation_roster") or []
                    if cid in enabled_ids
                ]
                if (
                    not card_id
                    or card_id not in enabled_ids
                    or (roster and card_id not in roster)
                ):
                    return self._error_result(
                        client_format,
                        400,
                        "model is not in the aggregation roster",
                        "model_not_in_aggregation_roster",
                        app_id=target_app,
                        request_id=request_id,
                    )
                candidate_ids = [card_id]
                forced_upstream_model = remainder or None
            else:
                roster = [
                    cid
                    for cid in settings.get("aggregation_roster") or []
                    if cid in enabled_ids
                ]
                default_card = settings.get("default_card_id")
                if default_card not in enabled_ids:
                    default_card = None
                if default_card is None and state.get("active_card_id") in enabled_ids:
                    default_card = state["active_card_id"]
                if default_card is None and roster:
                    default_card = roster[0]
                if default_card is None:
                    return self._error_result(
                        client_format,
                        503,
                        "aggregation roster is empty",
                        "aggregation_roster_empty",
                        app_id=target_app,
                        request_id=request_id,
                    )
                candidate_ids = [default_card]

        entries: List[Dict[str, Any]] = []
        for card_id in candidate_ids:
            card = self.cards.get_card(card_id)
            if card is None or card.get("app_id") != target_app or not card.get("enabled"):
                continue
            entries.append(card)
        entries = entries[: int(settings.get("max_failover_attempts", 10))]
        if not entries:
            code = "no_active_card" if mode == "direct" else "no_available_cards"
            return self._error_result(
                client_format,
                503,
                "no enabled provider card available",
                code,
                app_id=target_app,
                request_id=request_id,
            )

        started_at = self.clock()
        last_status = 502
        last_message = "all providers unavailable"
        last_code: Optional[str] = "upstream_unavailable"
        last_card_id: Optional[str] = None
        last_provider_label = ""
        last_format = ""
        last_model = ""
        retry_statuses = set(int(item) for item in settings.get("retry_statuses") or [])
        failure_statuses = set(
            int(item) for item in settings.get("failure_statuses") or []
        )
        breaker_enabled = bool(settings.get("breaker_enabled", True))
        max_retries = int(settings.get("max_retries", 1))
        backoff_ms = int(settings.get("retry_backoff_ms", 0))

        for entry_index, card in enumerate(entries):
            card_id = card["id"]
            last_card_id = card_id
            last_provider_label = card.get("name") or ""
            upstream_format = str(card.get("upstream_format") or "openai_chat")
            if upstream_format not in ADAPTERS:
                attempts.append(
                    {"card_id": card_id, "error": "unknown_upstream_format"}
                )
                last_status = 400
                last_message = "unknown upstream format"
                last_code = "unknown_upstream_format"
                break
            try:
                target = self.cards.resolve_target(card_id)
            except Exception as exc:  # noqa: BLE001
                attempts.append({"card_id": card_id, "error": str(exc)})
                last_status = 503
                last_message = "provider card is not configured"
                last_code = "card_not_configured"
                continue
            if target is None or not target.base_url:
                attempts.append(
                    {"card_id": card_id, "error": "card_not_configured"}
                )
                last_status = 503
                last_message = "provider card is not configured"
                last_code = "card_not_configured"
                continue
            upstream_model = self._select_upstream_model(
                card,
                target,
                mode,
                effective_model,
                forced_upstream_model,
            )
            stream_mode = card.get("upstream_stream_mode") or "inherit"
            if stream_mode == "force_stream":
                upstream_stream = True
            elif stream_mode == "force_non_stream":
                upstream_stream = False
            else:
                upstream_stream = client_stream
            rectifier_chain: Optional[rectifiers.RectifierChain] = None
            canonical_request: Optional[Dict[str, Any]] = None
            rectifier_context = {
                "client_format": client_format,
                "upstream_format": upstream_format,
                "upstream_model": upstream_model,
                "card_id": card_id,
                "app_id": target_app,
            }
            try:
                canonical_request = parse_request(
                    client_format,
                    body,
                    model=requested_model,
                    stream=upstream_stream,
                )
                card_settings = (
                    card.get("settings")
                    if isinstance(card.get("settings"), dict)
                    else {}
                )
                rectifier_chain = rectifiers.RectifierChain(card_settings)
                canonical_request = rectifier_chain.apply_request(
                    canonical_request, rectifier_context
                )
                upstream_body = render_request(
                    upstream_format,
                    canonical_request,
                    upstream_model=upstream_model,
                )
            except Exception as exc:  # noqa: BLE001
                attempts.append(
                    {"card_id": card_id, "error": "request_conversion_failed"}
                )
                last_status = 400
                last_message = f"request conversion failed: {exc}"
                last_code = "request_conversion_failed"
                break
            if not upstream_stream and isinstance(upstream_body, dict):
                upstream_body.pop("stream", None)
            url = self._upstream_url(
                target.base_url,
                bool(card.get("full_url")),
                upstream_format,
                upstream_model,
                upstream_stream,
            )
            headers_up = self._upstream_headers(
                upstream_format,
                target.api_key,
                incoming,
                upstream_stream,
            )
            encoded_body = _json_bytes(upstream_body)
            breaker_key = f"{target_app}:{card_id}"
            if breaker_enabled and not self.breaker.allow(breaker_key, settings):
                attempts.append({"card_id": card_id, "skipped": "circuit_open"})
                last_status = 503
                last_message = "provider circuit breaker is open"
                last_code = "circuit_open"
                continue
            last_format = upstream_format
            last_model = upstream_model
            failed_candidate = False
            non_retryable = False
            adaptive_used = False
            adaptive_pending = False
            for attempt_index in range(max_retries + 2):
                if attempt_index == max_retries + 1 and not adaptive_pending:
                    break
                if adaptive_pending:
                    adaptive_pending = False
                attempt_start = self.clock()
                try:
                    response = self.transport.open(
                        "POST",
                        url,
                        headers_up,
                        encoded_body,
                        timeout=settings["timeout_ms"] / 1000.0,
                        first_byte_timeout=settings["first_byte_timeout_ms"]
                        / 1000.0,
                        idle_timeout=settings["idle_timeout_ms"] / 1000.0,
                        stream=upstream_stream,
                    )
                except Exception as exc:  # noqa: BLE001
                    if isinstance(exc, TimeoutError) or isinstance(
                        exc, (socket.timeout,)
                    ):
                        kind = "timeout"
                    elif isinstance(exc, TransportError):
                        kind = exc.kind
                    else:
                        kind = "connection"
                    attempts.append(
                        {
                            "card_id": card_id,
                            "attempt": attempt_index + 1,
                            "error": str(exc) or kind,
                            "error_kind": kind,
                        }
                    )
                    if attempt_index < max_retries:
                        if backoff_ms > 0:
                            self._sleep(
                                backoff_ms * (attempt_index + 1) / 1000.0
                            )
                        continue
                    if breaker_enabled:
                        self.breaker.record_failure(
                            breaker_key, settings, str(exc) or kind
                        )
                    timeout_error = kind == "timeout"
                    last_status = 504 if timeout_error else 502
                    last_message = (
                        "upstream request timed out"
                        if timeout_error
                        else "upstream unavailable"
                    )
                    last_code = (
                        "upstream_timeout" if timeout_error else "upstream_unavailable"
                    )
                    failed_candidate = True
                    break
                status = int(response.status)
                duration_ms = int(max(0.0, self.clock() - attempt_start) * 1000)
                if 200 <= status < 300:
                    if upstream_stream and not client_stream:
                        try:
                            canonical = self._consume_stream_to_canonical(
                                response, upstream_format, upstream_model
                            )
                        except Exception as exc:  # noqa: BLE001
                            attempts.append(
                                {
                                    "card_id": card_id,
                                    "attempt": attempt_index + 1,
                                    "error": str(exc),
                                    "error_kind": "upstream_stream",
                                }
                            )
                            if breaker_enabled:
                                self.breaker.record_failure(
                                    breaker_key, settings, str(exc)
                                )
                            last_status = 502
                            last_message = "upstream stream failed"
                            last_code = "upstream_stream_error"
                            failed_candidate = True
                            break
                        rendered = render_response(
                            client_format, canonical, client_model=requested_model
                        )
                        latency_ms = int(max(0.0, self.clock() - started_at) * 1000)
                        if breaker_enabled:
                            self.breaker.record_success(breaker_key)
                        self._record_usage(
                            app_id=target_app,
                            card_id=card_id,
                            provider_label=last_provider_label,
                            model=upstream_model or str(canonical.get("model") or ""),
                            requested_model=requested_model,
                            usage=canonical.get("usage"),
                            status_code=200,
                            latency_ms=latency_ms,
                            ttft_ms=None,
                            attempts=attempts,
                            client_format=client_format,
                            upstream_format=upstream_format,
                            stream_mode=True,
                            stop_reason=canonical.get("stop_reason"),
                            request_id=request_id,
                        )
                        return PipelineResult(
                            status=200,
                            headers={"Content-Type": "application/json"},
                            body=_json_bytes(rendered),
                            app_id=target_app,
                            card_id=card_id,
                            provider_label=last_provider_label,
                            request_id=request_id,
                            attempts=list(attempts),
                            usage=dict(canonical.get("usage") or {}),
                        )
                    if upstream_stream:
                        converter = stream.StreamConverter(
                            client_format,
                            upstream_format,
                            client_model=requested_model,
                        )
                        stream_iter = (
                            response.stream
                            if response.stream is not None
                            else iter([response.body])
                        )
                        attempts_snapshot = [dict(item) for item in attempts]
                        provider_label = last_provider_label

                        def chunk_generator() -> Iterator[str]:
                            first_byte: Optional[float] = None
                            stream_start = self.clock()
                            try:
                                for raw_chunk in stream_iter:
                                    if first_byte is None:
                                        first_byte = self.clock()
                                    text = (
                                        raw_chunk.decode("utf-8", errors="replace")
                                        if isinstance(raw_chunk, (bytes, bytearray))
                                        else str(raw_chunk)
                                    )
                                    out = converter.feed(text)
                                    if out:
                                        yield out
                                tail = converter.finish()
                                if tail:
                                    yield tail
                                finished = self.clock()
                                latency_ms = int(
                                    max(0.0, finished - stream_start) * 1000
                                )
                                ttft_ms = (
                                    int(max(0.0, first_byte - stream_start) * 1000)
                                    if first_byte is not None
                                    else latency_ms
                                )
                                if breaker_enabled:
                                    self.breaker.record_success(breaker_key)
                                self._record_usage(
                                    app_id=target_app,
                                    card_id=card_id,
                                    provider_label=provider_label,
                                    model=converter.response_model
                                    or upstream_model,
                                    requested_model=requested_model,
                                    usage=converter.usage,
                                    status_code=200,
                                    latency_ms=latency_ms,
                                    ttft_ms=ttft_ms,
                                    attempts=attempts_snapshot,
                                    client_format=client_format,
                                    upstream_format=upstream_format,
                                    stream_mode=True,
                                    stop_reason=converter.stop_reason,
                                    request_id=request_id,
                                )
                            except Exception as exc:  # noqa: BLE001
                                if breaker_enabled:
                                    self.breaker.record_failure(
                                        breaker_key, settings, str(exc)
                                    )
                                self._record_usage(
                                    app_id=target_app,
                                    card_id=card_id,
                                    provider_label=provider_label,
                                    model=upstream_model,
                                    requested_model=requested_model,
                                    usage=converter.usage,
                                    status_code=502,
                                    latency_ms=int(
                                        max(0.0, self.clock() - stream_start) * 1000
                                    ),
                                    ttft_ms=None,
                                    attempts=attempts_snapshot,
                                    client_format=client_format,
                                    upstream_format=upstream_format,
                                    stream_mode=True,
                                    stop_reason=converter.stop_reason,
                                    request_id=request_id,
                                )
                                try:
                                    error_frame = converter.renderer.render(
                                        stream.error_event(
                                            502,
                                            "upstream stream interrupted",
                                            "upstream_stream_error",
                                        )
                                    )
                                    if error_frame:
                                        yield error_frame
                                    closing = converter.renderer.finish()
                                    if closing:
                                        yield closing
                                except Exception:
                                    pass
                            finally:
                                self._close_response(response)

                        return PipelineResult(
                            status=200,
                            headers={
                                "Content-Type": "text/event-stream",
                                "Cache-Control": "no-cache",
                            },
                            chunks=chunk_generator(),
                            app_id=target_app,
                            card_id=card_id,
                            provider_label=provider_label,
                            request_id=request_id,
                            attempts=list(attempts),
                        )
                    # Non-streaming upstream response
                    try:
                        upstream_json = json.loads(
                            response.body.decode("utf-8")
                            if isinstance(response.body, (bytes, bytearray))
                            else str(response.body)
                        )
                        if not isinstance(upstream_json, dict):
                            raise ValueError("upstream response must be an object")
                    except (UnicodeDecodeError, TypeError, ValueError):
                        attempts.append(
                            {
                                "card_id": card_id,
                                "attempt": attempt_index + 1,
                                "error": "invalid_upstream_response",
                            }
                        )
                        if breaker_enabled:
                            self.breaker.record_failure(
                                breaker_key, settings, "invalid_upstream_response"
                            )
                        last_status = 502
                        last_message = "invalid upstream response"
                        last_code = "invalid_upstream_response"
                        failed_candidate = True
                        break
                    canonical = parse_response(
                        upstream_format,
                        upstream_json,
                        requested_model=upstream_model,
                    )
                    rendered = render_response(
                        client_format, canonical, client_model=requested_model
                    )
                    latency_ms = int(max(0.0, self.clock() - started_at) * 1000)
                    if breaker_enabled:
                        self.breaker.record_success(breaker_key)
                    self._record_usage(
                        app_id=target_app,
                        card_id=card_id,
                        provider_label=last_provider_label,
                        model=upstream_model or str(canonical.get("model") or ""),
                        requested_model=requested_model,
                        usage=canonical.get("usage"),
                        status_code=200,
                        latency_ms=latency_ms,
                        ttft_ms=None,
                        attempts=attempts,
                        client_format=client_format,
                        upstream_format=upstream_format,
                        stream_mode=False,
                        stop_reason=canonical.get("stop_reason"),
                        request_id=request_id,
                    )
                    if client_stream:
                        sse_text = self._render_synthetic_sse(
                            client_format, canonical, requested_model
                        )
                        return PipelineResult(
                            status=200,
                            headers={
                                "Content-Type": "text/event-stream",
                                "Cache-Control": "no-cache",
                            },
                            chunks=iter([sse_text]),
                            app_id=target_app,
                            card_id=card_id,
                            provider_label=last_provider_label,
                            request_id=request_id,
                            attempts=list(attempts),
                            usage=dict(canonical.get("usage") or {}),
                        )
                    return PipelineResult(
                        status=200,
                        headers={"Content-Type": "application/json"},
                        body=_json_bytes(rendered),
                        app_id=target_app,
                        card_id=card_id,
                        provider_label=last_provider_label,
                        request_id=request_id,
                        attempts=list(attempts),
                        usage=dict(canonical.get("usage") or {}),
                    )

                # Non-2xx upstream response
                message, error_code = _extract_error(
                    response.body, f"upstream returned {status}"
                )
                attempts.append(
                    {
                        "card_id": card_id,
                        "attempt": attempt_index + 1,
                        "status": status,
                        "error": message,
                        "error_code": error_code,
                    }
                )
                if (
                    not adaptive_used
                    and rectifier_chain is not None
                    and canonical_request is not None
                    and rectifier_chain.adaptive_thinking_enabled
                    and rectifiers.is_thinking_error(status, message)
                ):
                    adjusted = rectifier_chain.retry_request(
                        canonical_request, message
                    )
                    if adjusted is not None:
                        try:
                            upstream_body = render_request(
                                upstream_format,
                                adjusted,
                                upstream_model=upstream_model,
                            )
                            if not upstream_stream and isinstance(
                                upstream_body, dict
                            ):
                                upstream_body.pop("stream", None)
                            encoded_body = _json_bytes(upstream_body)
                        except Exception:  # noqa: BLE001
                            adjusted = None
                        if adjusted is not None:
                            canonical_request = adjusted
                            adaptive_used = True
                            adaptive_pending = True
                            attempts[-1]["adaptive_retry"] = "thinking"
                            continue
                if status in retry_statuses and attempt_index < max_retries:
                    if backoff_ms > 0:
                        self._sleep(backoff_ms * (attempt_index + 1) / 1000.0)
                    continue
                if status not in retry_statuses:
                    non_retryable = True
                if status in failure_statuses and breaker_enabled:
                    self.breaker.record_failure(
                        breaker_key, settings, f"{status}: {message}"
                    )
                last_status = status
                last_message = message
                last_code = error_code
                failed_candidate = True
                break
            if non_retryable:
                break
            if failed_candidate and entry_index < len(entries) - 1:
                next_card_id = entries[entry_index + 1]["id"]
                self.usage.record_failover(
                    target_app,
                    {
                        "from_card_id": card_id,
                        "to_card_id": next_card_id,
                        "status": last_status,
                        "error": last_message,
                        "error_code": last_code,
                        "request_id": request_id,
                    },
                )

        latency_ms = int(max(0.0, self.clock() - started_at) * 1000)
        self._record_usage(
            app_id=target_app,
            card_id=last_card_id,
            provider_label=last_provider_label,
            model=last_model,
            requested_model=requested_model,
            usage={},
            status_code=last_status,
            latency_ms=latency_ms,
            ttft_ms=None,
            attempts=attempts,
            client_format=client_format,
            upstream_format=last_format,
            stream_mode=client_stream,
            stop_reason=None,
            request_id=request_id,
        )
        return self._error_result(
            client_format,
            last_status,
            last_message,
            last_code,
            app_id=target_app,
            card_id=last_card_id,
            request_id=request_id,
            attempts=attempts,
        )


def create_pipeline(cards: Any, **kwargs: Any) -> GatewayPipeline:
    return GatewayPipeline(cards, **kwargs)


__all__ = [
    "APP_FOR_MOUNT",
    "CircuitBreaker",
    "DEFAULT_APP_ID",
    "DEFAULT_ROUTE_SETTINGS",
    "GatewayPipeline",
    "HttpTransport",
    "PipelineResult",
    "RoutingConfigStore",
    "TransportError",
    "UpstreamResponse",
    "UsageEventStore",
    "create_pipeline",
]
