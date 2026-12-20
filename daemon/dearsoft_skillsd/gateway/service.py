"""Local routing gateway service for Gateway v2 (M2d).

Runs the M2c pipeline behind a loopback-only HTTP server with bearer/API-key
authentication, configurable loopback host/port, start/stop control, access key
rotation (vault-only storage), request statistics and streaming SSE flushing.
"""

from __future__ import annotations

import hmac
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Optional
from urllib.parse import parse_qs, urlsplit

from .convert import classify_path, normalize_error
from .pipeline import (
    CircuitBreaker,
    GatewayPipeline,
    RoutingConfigStore,
    UsageEventStore,
)

CONFIG_KEY = "gateway.routing_config"
ACCESS_KEY_REF = "gateway/routing-access-key"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8790
ALLOWED_HOSTS = ("127.0.0.1", "localhost", "::1")
MAX_BODY_BYTES = 10 * 1024 * 1024

DEFAULT_CONFIG: Dict[str, Any] = {
    "host": DEFAULT_HOST,
    "port": DEFAULT_PORT,
    "auto_start": False,
    "restore_direct_on_quit": False,
}


def _mask_key(key: Optional[str]) -> str:
    if not key:
        return ""
    if len(key) <= 10:
        return "…" + key[-2:]
    return key[:6] + "…" + key[-4:]


def _format_address(host: str, port: int) -> str:
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{port}"


class RoutingService:
    def __init__(
        self,
        cards: Any,
        *,
        vault: Any = None,
        store: Any = None,
        transport: Any = None,
        pipeline: Optional[GatewayPipeline] = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.cards = cards
        self.store = store if store is not None else cards.store
        self.vault = vault
        self.routes = RoutingConfigStore(self.store, cards=cards)
        self.breaker = CircuitBreaker(clock=clock)
        self.usage = UsageEventStore(self.store)
        self.pipeline = pipeline or GatewayPipeline(
            cards,
            transport=transport,
            routes=self.routes,
            breaker=self.breaker,
            usage=self.usage,
            clock=clock,
        )
        self.clock = clock
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._host: str = DEFAULT_HOST
        self._started_at: Optional[float] = None
        self._stats_lock = threading.Lock()
        self._stats = self._new_stats()

    @staticmethod
    def _new_stats() -> Dict[str, Any]:
        return {
            "requests": 0,
            "streamed": 0,
            "errors": 0,
            "by_app": {},
            "last_request_at": None,
        }

    # -- config ----------------------------------------------------------

    def _read_config(self) -> Dict[str, Any]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT value FROM daemon_settings WHERE key=?", (CONFIG_KEY,)
            ).fetchone()
        config = dict(DEFAULT_CONFIG)
        if row is not None:
            try:
                stored = json.loads(row["value"] or "{}")
            except (TypeError, ValueError):
                stored = {}
            if isinstance(stored, dict):
                if stored.get("host") in ALLOWED_HOSTS:
                    config["host"] = stored["host"]
                port = stored.get("port")
                if isinstance(port, int) and not isinstance(port, bool):
                    if port == 0 or 1024 <= port <= 65535:
                        config["port"] = port
                if isinstance(stored.get("auto_start"), bool):
                    config["auto_start"] = stored["auto_start"]
                if isinstance(stored.get("restore_direct_on_quit"), bool):
                    config["restore_direct_on_quit"] = stored[
                        "restore_direct_on_quit"
                    ]
        return config

    def _write_config(self, config: Dict[str, Any]) -> None:
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO daemon_settings (key, value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (CONFIG_KEY, json.dumps(config, ensure_ascii=False)),
            )
            self.store._conn.commit()

    def _validate_config_updates(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(updates, dict):
            raise ValueError("routing config must be an object")
        unknown = set(updates) - set(DEFAULT_CONFIG)
        if unknown:
            raise ValueError(
                f"unknown routing config fields: {', '.join(sorted(unknown))}"
            )
        cleaned: Dict[str, Any] = {}
        if "host" in updates:
            host = updates["host"]
            if not isinstance(host, str) or host.strip() not in ALLOWED_HOSTS:
                raise ValueError("host must be a loopback address (127.0.0.1, localhost, ::1)")
            cleaned["host"] = host.strip()
        if "port" in updates:
            port = updates["port"]
            if isinstance(port, bool) or not isinstance(port, int):
                raise ValueError("port must be an integer")
            if port != 0 and not 1024 <= port <= 65535:
                raise ValueError("port must be 0 or between 1024 and 65535")
            cleaned["port"] = port
        for key in ("auto_start", "restore_direct_on_quit"):
            if key in updates:
                if not isinstance(updates[key], bool):
                    raise ValueError(f"{key} must be a boolean")
                cleaned[key] = updates[key]
        return cleaned

    def get_config(self) -> Dict[str, Any]:
        config = self._read_config()
        key = self._peek_key()
        running = self._httpd is not None
        port = self._httpd.server_address[1] if running else config["port"]
        host = self._host if running else config["host"]
        restart_required = running and (
            config["host"] != self._host
            or (config["port"] not in (0, port))
        )
        return {
            **config,
            "running": running,
            "address": _format_address(host, port),
            "access_key_configured": bool(key),
            "access_key_masked": _mask_key(key),
            "restart_required": bool(restart_required),
        }

    def update_config(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        cleaned = self._validate_config_updates(updates)
        config = self._read_config()
        config.update(cleaned)
        self._write_config(config)
        return self.get_config()

    # -- access key ------------------------------------------------------

    def _peek_key(self) -> Optional[str]:
        if self.vault is None:
            return None
        try:
            return self.vault.get_secret(ACCESS_KEY_REF)
        except Exception:
            return None

    def _ensure_key(self) -> str:
        if self.vault is None:
            raise RuntimeError("vault_unavailable")
        key = self._peek_key()
        if not key:
            key = "sk-ds-" + secrets.token_urlsafe(32)
            self.vault.set_secret(ACCESS_KEY_REF, key)
        return key

    def access_key(self) -> str:
        return self._ensure_key()

    def rotate_access_key(self) -> str:
        if self.vault is None:
            raise RuntimeError("vault_unavailable")
        key = "sk-ds-" + secrets.token_urlsafe(32)
        self.vault.set_secret(ACCESS_KEY_REF, key)
        return _mask_key(key)

    def authorized(
        self,
        headers: Dict[str, str],
        query_key: Optional[str] = None,
    ) -> bool:
        key = self._ensure_key()
        normalized = {
            str(name).lower(): str(value) for name, value in (headers or {}).items()
        }
        candidates = []
        auth = normalized.get("authorization") or ""
        if auth:
            parts = auth.split(None, 1)
            if len(parts) == 2 and parts[0].lower() in ("bearer", "apikey"):
                candidates.append(parts[1].strip())
            else:
                candidates.append(auth.strip())
        for header_name in ("x-api-key", "api-key", "x-goog-api-key"):
            value = normalized.get(header_name)
            if value:
                candidates.append(value.strip())
        if query_key:
            candidates.append(str(query_key).strip())
        return any(
            candidate and hmac.compare_digest(candidate, key)
            for candidate in candidates
        )

    # -- runtime ---------------------------------------------------------

    def is_running(self) -> bool:
        return self._httpd is not None

    def address(self) -> str:
        if self._httpd is not None:
            return _format_address(self._host, self._httpd.server_address[1])
        config = self._read_config()
        return _format_address(config["host"], config["port"])

    def status(self) -> Dict[str, Any]:
        config = self.get_config()
        with self._stats_lock:
            stats = {
                **self._stats,
                "by_app": dict(self._stats.get("by_app") or {}),
            }
        now = self.clock()
        uptime = (
            max(0.0, now - self._started_at)
            if self._httpd is not None and self._started_at is not None
            else 0.0
        )
        return {
            "running": self._httpd is not None,
            "host": config["host"] if self._httpd is None else self._host,
            "port": self._httpd.server_address[1]
            if self._httpd is not None
            else config["port"],
            "configured_host": config["host"],
            "configured_port": config["port"],
            "address": config["address"],
            "auto_start": config["auto_start"],
            "restore_direct_on_quit": config["restore_direct_on_quit"],
            "access_key_configured": config["access_key_configured"],
            "access_key_masked": config["access_key_masked"],
            "restart_required": config["restart_required"],
            "stats": {
                **stats,
                "started_at": self._started_at,
                "uptime_seconds": round(uptime, 3),
            },
        }

    def _record_unauthorized(self, app_id: str = "unknown") -> None:
        with self._stats_lock:
            self._stats["requests"] += 1
            self._stats["errors"] += 1
            by_app = self._stats.setdefault("by_app", {})
            by_app[app_id] = int(by_app.get(app_id, 0)) + 1
            self._stats["last_request_at"] = self.clock()

    def _record_result(self, result: Any) -> None:
        with self._stats_lock:
            self._stats["requests"] += 1
            app_id = getattr(result, "app_id", "") or "unknown"
            by_app = self._stats.setdefault("by_app", {})
            by_app[app_id] = int(by_app.get(app_id, 0)) + 1
            if getattr(result, "is_stream", False):
                self._stats["streamed"] += 1
            if int(getattr(result, "status", 500)) >= 400:
                self._stats["errors"] += 1
            self._stats["last_request_at"] = self.clock()

    def _make_handler(self):
        service = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:
                pass

            def _headers_lower(self) -> Dict[str, str]:
                return {
                    str(key).lower(): str(value)
                    for key, value in self.headers.items()
                }

            def _query_key(self) -> Optional[str]:
                query = urlsplit(self.path).query
                if not query:
                    return None
                params = parse_qs(query)
                values = params.get("key") or []
                return values[0] if values else None

            def _send_json(self, status: int, payload: Dict[str, Any]) -> None:
                body = json.dumps(
                    payload, ensure_ascii=False, separators=(",", ":")
                ).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass

            def _handle(self, method: str) -> None:
                headers = self._headers_lower()
                route = classify_path(self.path)
                client_format = (
                    (route or {}).get("client_format") or "openai_chat"
                )
                if not service.authorized(headers, self._query_key()):
                    payload = normalize_error(
                        client_format,
                        401,
                        "gateway authorization required",
                        "gateway_auth_required",
                    )
                    service._record_unauthorized()
                    self._send_json(401, payload)
                    return
                body: Any = None
                if method == "POST":
                    try:
                        length = int(self.headers.get("Content-Length", "0") or 0)
                    except (TypeError, ValueError):
                        length = 0
                    if length > MAX_BODY_BYTES:
                        payload = normalize_error(
                            client_format,
                            413,
                            "request body too large",
                            "request_body_too_large",
                        )
                        self._send_json(413, payload)
                        return
                    if length > 0:
                        raw = self.rfile.read(length)
                        try:
                            body = json.loads(raw.decode("utf-8"))
                        except (UnicodeDecodeError, ValueError):
                            payload = normalize_error(
                                client_format,
                                400,
                                "invalid request body",
                                "invalid_request_body",
                            )
                            self._send_json(400, payload)
                            return
                    else:
                        body = {}
                result = service.pipeline.handle(
                    self.path, body, headers, method=method
                )
                service._record_result(result)
                if result.is_stream:
                    self.send_response(result.status)
                    for name, value in result.headers.items():
                        self.send_header(name, value)
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.close_connection = True
                    chunks = result.chunks
                    try:
                        for chunk in chunks or ():
                            data = (
                                chunk
                                if isinstance(chunk, bytes)
                                else str(chunk).encode("utf-8")
                            )
                            if not data:
                                continue
                            self.wfile.write(data)
                            self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass
                    finally:
                        close = getattr(chunks, "close", None)
                        if callable(close):
                            try:
                                close()
                            except Exception:
                                pass
                    return
                body_bytes = result.body or b""
                self.send_response(result.status)
                for name, value in result.headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body_bytes)))
                self.end_headers()
                try:
                    self.wfile.write(body_bytes)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass

            def do_GET(self) -> None:
                self._handle("GET")

            def do_POST(self) -> None:
                self._handle("POST")

            def do_PUT(self) -> None:
                self._handle("PUT")

            def do_DELETE(self) -> None:
                self._handle("DELETE")

        return Handler

    def start(self) -> Dict[str, Any]:
        if self._httpd is not None:
            return self.status()
        self._ensure_key()
        config = self._read_config()
        host = config["host"]
        port = config["port"]
        handler_cls = self._make_handler()
        try:
            httpd = ThreadingHTTPServer((host, port), handler_cls)
        except OSError as exc:
            raise ValueError(f"routing_bind_failed: {exc}") from exc
        self._httpd = httpd
        self._host = host
        self._started_at = self.clock()
        with self._stats_lock:
            self._stats = self._new_stats()
        thread = threading.Thread(
            target=httpd.serve_forever,
            kwargs={"poll_interval": 0.2},
            daemon=True,
            name="dearsoft-routing-gateway",
        )
        self._thread = thread
        thread.start()
        return self.status()

    def stop(self) -> Dict[str, Any]:
        httpd = self._httpd
        if httpd is None:
            return self.status()
        try:
            httpd.shutdown()
        except Exception:
            pass
        try:
            httpd.server_close()
        except Exception:
            pass
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)
        self._httpd = None
        self._thread = None
        self._started_at = None
        return self.status()

    def wait_until_ready(self, timeout: float = 1.0) -> bool:
        deadline = time.time() + timeout
        while self._httpd is not None and time.time() < deadline:
            return True
        return self._httpd is not None


__all__ = [
    "ACCESS_KEY_REF",
    "ALLOWED_HOSTS",
    "CONFIG_KEY",
    "DEFAULT_CONFIG",
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "RoutingService",
]
