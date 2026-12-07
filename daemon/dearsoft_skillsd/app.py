"""dearsoft-skillsd daemon lifecycle: authenticated REST + SSE control API.

Endpoints (all under 127.0.0.1:8765):
  POST /api/auth/login        -> {token, profile, expires_at}
  POST /api/auth/logout
  GET  /api/guard/status      -> engine + per-app guard status
  POST /api/guard/enforce     -> run enforce across configured apps
  POST /api/guard/rollback    -> restore last backup for an app
  GET  /api/metrics/savings   -> 0-token savings summary
  GET  /api/providers         -> list providers
  POST /api/providers         -> upsert provider
  GET  /api/events/stream     -> SSE stream of guard events

Zero third-party dependencies: uses ``http.server`` + ``socketserver.ThreadingMixIn``.
"""

from __future__ import annotations

import json
import os
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from .auth_vault import AuthVault
from .index_cache import IndexCache, serve as serve_index
from .store import Store

HOST = os.environ.get("DEARSOFT_SKILLSWITCH_HOST", "127.0.0.1")
PORT = int(os.environ.get("DEARSOFT_SKILLSWITCH_PORT", "8765"))

# apps the guard knows how to enforce (adapters are added in Phase 2)
GUARD_APPS = ["vscode", "claude", "codex", "gemini", "copilot", "opencode", "hermes", "cc-switch", "dearsoft-ai"]


class Daemon:
    def __init__(self, vault: Optional[AuthVault] = None, store: Optional[Store] = None,
                 index: Optional[IndexCache] = None) -> None:
        self.vault = vault or AuthVault()
        self.store = store or Store()
        self.index = index or IndexCache()
        self._stop = threading.Event()
        self._subscribers: list = []
        self._sub_lock = threading.Lock()
        self._enforce: Optional[Callable[[str], Tuple[bool, str]]] = None
        self._rollback: Optional[Callable[[str], Tuple[bool, str]]] = None
        self._watcher = None
        self._registry = {}
        self._providers = None
        self._connect_adapters()
        try:
            from .providers.registry import ProviderRegistry

            self._providers = ProviderRegistry(self.store, self.vault)
        except Exception:
            self._providers = None

    def _connect_adapters(self) -> None:
        """Wire the adapter registry + watcher so enforce/rollback work."""
        try:
            from .adapters.registry import build_registry, GUARD_ORDER

            reg = build_registry()
            self._registry = reg

            def _enforce(app: str) -> Tuple[bool, str]:
                ad = reg.get(app)
                if ad is None:
                    return False, "unknown_app"
                res = ad.run()
                return bool(res.get("ok")), res.get("backup") or "enforced"

            def _rollback(app: str) -> Tuple[bool, str]:
                ad = reg.get(app)
                if ad is None:
                    return False, "unknown_app"
                snap = ad.backup()
                ok = ad.rollback(snap)
                return ok, "rolled_back" if ok else "no_snapshot"

            self.set_enforcer(_enforce)
            self.set_rollback(_rollback)

            from .watcher import Watcher

            def _on_repair(app: str, ok: bool) -> None:
                self.store.log_guard_event(app, "auto_heal", "ok" if ok else "failed")
                self._publish({"type": "auto_heal", "app": app, "ok": ok})

            self._watcher = Watcher(reg, on_repair=_on_repair)
            self._watcher.start()
        except Exception:
            # adapters are optional in early phases
            self._registry = {}

    # -- guard hooks (wired to adapters in Phase 2) ----------------------
    def _warm(self) -> None:
        """Build the warm index, then open the Unix-socket RPC server."""
        try:
            self.index.stats()  # forces index build
            serve_index(self.index)
        except Exception:
            pass

    def set_enforcer(self, fn: Callable[[str], Tuple[bool, str]]) -> None:
        self._enforce = fn

    def set_rollback(self, fn: Callable[[str], Tuple[bool, str]]) -> None:
        self._rollback = fn

    def guard_status(self) -> Dict[str, Any]:
        return {
            "engine": self.index.stats(),
            "apps": {app: {"guarded": False} for app in GUARD_APPS},
            "backend": self.vault.backend,
        }

    def enforce(self, app: Optional[str] = None) -> Dict[str, Any]:
        targets = [app] if app else GUARD_APPS
        results = {}
        for t in targets:
            if self._enforce:
                ok, detail = self._enforce(t)
            else:
                ok, detail = False, "adapter_not_loaded"
            results[t] = {"ok": ok, "detail": detail}
            self.store.log_guard_event(t, "enforce", detail)
        self._publish({"type": "enforce", "results": results})
        return results

    def rollback(self, app: str) -> Dict[str, Any]:
        ok, detail = self._rollback(app) if self._rollback else (False, "adapter_not_loaded")
        self.store.log_guard_event(app, "rollback", detail)
        self._publish({"type": "rollback", "app": app, "ok": ok})
        return {"ok": ok, "detail": detail}

    # -- SSE -------------------------------------------------------------
    def _publish(self, event: Dict[str, Any]) -> None:
        with self._sub_lock:
            subs = list(self._subscribers)
        for q in subs:
            try:
                q.put_nowait(event)
            except Exception:
                pass

    def _subscribe(self) -> "queue.Queue":
        import queue

        q: "queue.Queue" = queue.Queue(maxsize=100)
        with self._sub_lock:
            self._subscribers.append(q)
        return q

    def _unsubscribe(self, q: "queue.Queue") -> None:
        with self._sub_lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    # -- lifecycle -------------------------------------------------------
    def start(self, block: bool = True) -> None:
        # Warm the index in the background so the control API binds immediately;
        # the first resolve_task blocks only until warmup finishes (~15s cold).
        threading.Thread(target=self._warm, daemon=True).start()

        daemon = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):  # silence default logging
                pass

            def _send(self, code: int, payload: Any) -> None:
                body = json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _auth(self) -> Optional[str]:
                auth = self.headers.get("Authorization", "")
                if not auth.startswith("Bearer "):
                    self._send(401, {"error": "missing_bearer"})
                    return None
                try:
                    daemon.vault.authorize(auth[7:].strip())
                    return auth[7:].strip()
                except PermissionError as exc:
                    self._send(401, {"error": str(exc)})
                    return None

            def _body(self) -> Dict[str, Any]:
                n = int(self.headers.get("Content-Length", 0) or 0)
                if not n:
                    return {}
                return json.loads(self.rfile.read(n) or b"{}")

            def do_POST(self):
                if self.path == "/api/auth/login":
                    data = self._body()
                    try:
                        sess = daemon.vault.login(data.get("profile", "default"), data.get("secret", ""))
                        self._send(200, sess.to_dict())
                    except PermissionError as exc:
                        self._send(403, {"error": str(exc)})
                    return
                if self.path == "/api/auth/logout":
                    daemon.vault.logout(self.headers.get("Authorization", "")[7:].strip())
                    self._send(200, {"ok": True})
                    return
                if self._auth() is None:
                    return
                if self.path == "/api/guard/enforce":
                    self._send(200, daemon.enforce(self._body().get("app")))
                elif self.path == "/api/guard/rollback":
                    self._send(200, daemon.rollback(self._body().get("app", "")))
                elif self.path == "/api/providers":
                    p = self._body()
                    if daemon._providers:
                        daemon._providers.add(p, api_key=p.get("api_key"))
                    else:
                        daemon.store.upsert_provider(p)
                    self._send(200, {"ok": True, "id": p.get("id")})
                elif self.path.startswith("/api/providers/") and self.path.endswith("/test"):
                    pid = self.path.split("/")[3]
                    result = daemon._providers.test(pid) if daemon._providers else {"status": "no_registry"}
                    self._send(200, result)
                else:
                    self._send(404, {"error": "not_found"})

            def do_GET(self):
                if self.path == "/api/guard/status":
                    self._send(200, daemon.guard_status())
                    return
                if self.path == "/api/metrics/savings":
                    self._send(200, daemon.store.savings_summary())
                    return
                if self.path == "/api/providers":
                    if self._auth() is None:
                        return
                    self._send(200, daemon.store.list_providers())
                    return
                if self.path == "/api/health":
                    self._send(200, {"ok": True, "skills": daemon.index.skill_count})
                    return
                if self.path == "/api/events/stream":
                    q = daemon._subscribe()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    try:
                        while not daemon._stop.is_set():
                            try:
                                ev = q.get(timeout=15)
                                self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode())
                            except Exception:
                                self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                    finally:
                        daemon._unsubscribe(q)
                    return
                self._send(404, {"error": "not_found"})

        httpd = ThreadingHTTPServer((HOST, PORT), Handler)
        self._httpd = httpd

        def _shutdown(signum, frame):
            daemon._stop.set()
            threading.Thread(target=httpd.shutdown, daemon=True).start()

        try:
            signal.signal(signal.SIGTERM, _shutdown)
            signal.signal(signal.SIGINT, _shutdown)
        except ValueError:
            # signal handlers can only be installed from the main thread
            pass
        if block:
            httpd.serve_forever()


def main() -> None:
    Daemon().start(block=True)


if __name__ == "__main__":
    main()