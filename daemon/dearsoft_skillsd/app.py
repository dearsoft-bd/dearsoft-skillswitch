"""dearsoft-skillsd daemon lifecycle: authenticated REST + SSE control API.

Control API and local provider gateway on 127.0.0.1 (8765 by default;
the packaged desktop app uses 8768 to coexist with an existing daemon):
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
        self._settings_service = None
        self._backup_service = None
        self.index = index or IndexCache()
        self._stop = threading.Event()
        self._subscribers: list = []
        self._sub_lock = threading.Lock()
        self._enforce: Optional[Callable[[str], Tuple[bool, str]]] = None
        self._rollback: Optional[Callable[[str], Tuple[bool, str]]] = None
        self._watcher = None
        self._registry = {}
        self._providers = None
        self._gateway = None
        self._connect_adapters()
        try:
            from .providers.registry import ProviderRegistry

            self._providers = ProviderRegistry(self.store, self.vault)
            from .providers.gateway import ProviderGateway

            self._gateway = ProviderGateway(self.store, self.vault)
        except Exception:
            self._providers = None
            self._gateway = None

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

    # -- M0 settings / backups services ----------------------------------
    def settings_service(self):
        if self._settings_service is None:
            from .settings import SettingsService

            self._settings_service = SettingsService(self.store)
        return self._settings_service

    def backup_service(self) -> Any:
        if self._backup_service is None:
            from .backup_service import BackupService

            self._backup_service = BackupService(self.store)
        return self._backup_service

    def _m0_handle(self, handler: Any, method: str, path: str) -> bool:
        from .m0_routes import handle

        return handle(self, handler, method, path)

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
        try:
            from .routing_lifecycle import startup_routing_lifecycle

            self._routing_lifecycle_result = startup_routing_lifecycle(self)
        except Exception:
            self._routing_lifecycle_result = {
                "ok": False,
                "error": "lifecycle_startup_failed",
            }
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

            @staticmethod
            def _public_provider(provider: Dict[str, Any], include_key_ref: bool = True) -> Dict[str, Any]:
                public = dict(provider)
                if not include_key_ref:
                    public.pop("api_key_keyring_ref", None)
                public["has_api_key"] = bool(provider.get("api_key_keyring_ref"))
                return public

            def do_POST(self):
                if self.path in ("/v1/chat/completions", "/v1/messages"):
                    if daemon._gateway is None or not daemon._gateway.authorized(
                        self.headers.get("Authorization", ""),
                        self.headers.get("x-api-key", "") or self.headers.get("api-key", ""),
                    ):
                        self._send(401, {"error": "gateway_auth_required"})
                        return
                    try:
                        length = int(self.headers.get("Content-Length", "0"))
                        if length < 1 or length > 10 * 1024 * 1024:
                            self._send(413, {"error": "request_body_too_large"})
                            return
                        data = json.loads(self.rfile.read(length))
                        if not isinstance(data, dict):
                            raise ValueError("request body must be an object")
                        status, headers, body, _provider_id = daemon._gateway.forward(
                            self.path, data, {key.lower(): value for key, value in self.headers.items()}
                        )
                        self.send_response(status)
                        for key, value in headers.items():
                            if key.lower() in ("content-type", "retry-after", "x-request-id", "cache-control"):
                                self.send_header(key, value)
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
                        self._send(400, {"error": "invalid_request_body"})
                    return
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
                if daemon._m0_handle(self, "POST", self.path):
                    return
                if self.path == "/api/guard/enforce":
                    self._send(200, daemon.enforce(self._body().get("app")))
                elif self.path == "/api/guard/rollback":
                    self._send(200, daemon.rollback(self._body().get("app", "")))
                elif self.path == "/api/providers":
                    p = self._body()
                    try:
                        if daemon._providers:
                            saved = daemon._providers.add(p, api_key=p.get("api_key"))
                            self._send(200, {"ok": True, "id": saved["id"]})
                        else:
                            self._send(503, {"error": "provider_store_unavailable"})
                    except (KeyError, TypeError, ValueError) as exc:
                        self._send(400, {"error": str(exc)})
                elif self.path == "/api/providers/import":
                    data = self._body()
                    profiles = data.get("providers") if isinstance(data, dict) else None
                    if not isinstance(data, dict) or data.get("schema_version") != 1 or data.get("secrets_included") is not False:
                        self._send(400, {"error": "unsupported provider export format"})
                    elif not isinstance(profiles, list) or not profiles or len(profiles) > 100:
                        self._send(400, {"error": "providers must be a list of 1-100 profiles"})
                    elif daemon._providers is None:
                        self._send(503, {"error": "provider_store_unavailable"})
                    else:
                        try:
                            normalized = [daemon._providers.normalize(profile) for profile in profiles]
                            ids = [profile["id"] for profile in normalized]
                            if len(set(ids)) != len(ids):
                                raise ValueError("import contains duplicate provider ids")
                            for profile in profiles:
                                if any(key in profile for key in ("api_key", "api_key_keyring_ref", "keyring_ref", "clear_api_key")):
                                    raise ValueError("provider imports cannot contain credentials or key references")
                            for profile in profiles:
                                daemon._providers.add(profile)
                            self._send(200, {"ok": True, "imported": len(profiles)})
                        except (KeyError, TypeError, ValueError) as exc:
                            self._send(400, {"error": str(exc)})
                elif self.path == "/api/config/profiles":
                    data = self._body()
                    try:
                        if not isinstance(data, dict):
                            raise ValueError("request body must be an object")
                        profile = daemon.store.create_configuration_profile(data.get("display_name"))
                        self._send(200, {"ok": True, "profile": profile})
                    except (TypeError, ValueError) as exc:
                        self._send(400, {"error": str(exc)})
                elif self.path == "/api/config/profiles/import":
                    data = self._body()
                    profiles = data.get("profiles") if isinstance(data, dict) else None
                    if not isinstance(data, dict) or data.get("schema_version") != 1 or data.get("secrets_included") is not False:
                        self._send(400, {"error": "unsupported configuration export format"})
                    elif not isinstance(profiles, list) or len(profiles) > 100:
                        self._send(400, {"error": "profiles must be a list of up to 100 entries"})
                    elif daemon._providers is None:
                        self._send(503, {"error": "provider_store_unavailable"})
                    else:
                        try:
                            normalized_profiles = []
                            for profile in profiles:
                                if not isinstance(profile, dict):
                                    raise ValueError("configuration profile must be an object")
                                name = str(profile.get("display_name") or "").strip()
                                providers = profile.get("providers")
                                if not name or len(name) > 100:
                                    raise ValueError("profile name must be 1-100 characters")
                                if not isinstance(providers, list) or len(providers) > 100:
                                    raise ValueError("profile providers must be a list of up to 100 entries")
                                normalized = []
                                for provider in providers:
                                    if any(key in provider for key in ("api_key", "api_key_keyring_ref", "keyring_ref")):
                                        raise ValueError("configuration exports cannot contain credentials or key references")
                                    normalized.append(daemon._providers.normalize(provider))
                                if len({provider["id"] for provider in normalized}) != len(normalized):
                                    raise ValueError("configuration profile contains duplicate provider ids")
                                entry = {"display_name": name, "providers": normalized}
                                if "routing" in profile:
                                    entry["routing"] = profile["routing"]
                                normalized_profiles.append(entry)
                            count = daemon.store.import_configuration_profiles(normalized_profiles)
                            self._send(200, {"ok": True, "imported": count})
                        except (KeyError, TypeError, ValueError) as exc:
                            self._send(400, {"error": str(exc)})
                elif self.path.startswith("/api/providers/") and self.path.endswith("/test"):
                    pid = self.path[len("/api/providers/"):-len("/test")].rstrip("/")
                    if not pid or "/" in pid or daemon._providers is None:
                        self._send(404, {"error": "not_found"})
                    else:
                        self._send(200, daemon._providers.test(pid))
                else:
                    self._send(404, {"error": "not_found"})

            def do_GET(self):
                if self.path == "/v1/models":
                    if daemon._gateway is None or not daemon._gateway.authorized(
                        self.headers.get("Authorization", ""),
                        self.headers.get("x-api-key", "") or self.headers.get("api-key", ""),
                    ):
                        self._send(401, {"error": "gateway_auth_required"})
                    else:
                        self._send(200, daemon._gateway.models())
                    return
                if self.path == "/api/guard/status":
                    self._send(200, daemon.guard_status())
                    return
                if self.path == "/api/version":
                    self._send(200, {"service": "dearsoft-skillsd", "api_version": 2})
                    return
                if self.path == "/api/metrics/savings":
                    self._send(200, daemon.store.savings_summary())
                    return
                if self.path == "/api/providers":
                    if self._auth() is None:
                        return
                    self._send(200, [self._public_provider(p) for p in daemon.store.list_providers()])
                    return
                if self.path == "/api/providers/active":
                    if self._auth() is None:
                        return
                    provider = daemon.store.active_provider()
                    self._send(200, self._public_provider(provider) if provider else None)
                    return
                if self.path == "/api/routing/config":
                    if self._auth() is None:
                        return
                    if daemon._gateway is None:
                        self._send(503, {"error": "provider_gateway_unavailable"})
                        return
                    config = daemon.store.routing_config()
                    config["providers"] = [self._public_provider(p, include_key_ref=False) for p in config["providers"]]
                    config["gateway_token"] = daemon._gateway.token()
                    self._send(200, config)
                    return
                if self.path == "/api/providers/export":
                    if self._auth() is None:
                        return
                    self._send(200, {
                        "schema_version": 1,
                        "providers": [self._public_provider(p, include_key_ref=False) for p in daemon.store.list_providers()],
                        "secrets_included": False,
                    })
                    return
                if self.path == "/api/config/profiles":
                    if self._auth() is None:
                        return
                    self._send(200, daemon.store.list_configuration_profiles())
                    return
                if self.path == "/api/config/profiles/export":
                    if self._auth() is None:
                        return
                    self._send(200, {
                        "schema_version": 1,
                        "secrets_included": False,
                        "profiles": daemon.store.export_configuration_profiles(),
                    })
                    return
                if self.path.startswith("/api/providers/") and self.path.endswith("/test"):
                    if self._auth() is None:
                        return
                    pid = self.path[len("/api/providers/"):-len("/test")].rstrip("/")
                    if not pid or "/" in pid or daemon._providers is None:
                        self._send(404, {"error": "not_found"})
                    else:
                        result = daemon._providers.test(pid)
                        if result.get("status") == "ready" and result.get("models"):
                            current = next((p for p in daemon.store.list_providers() if p["id"] == pid), None)
                            if current:
                                merged = list(dict.fromkeys((current.get("models") or []) + result["models"] + ([current["default_model"]] if current.get("default_model") else [])))[:100]
                                if merged != current.get("models"):
                                    saved = daemon._providers.add({**current, "models": merged})
                                    result["models_saved"] = len(saved["models"])
                        self._send(200, result)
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
                if daemon._m0_handle(self, "GET", self.path):
                    return
                self._send(404, {"error": "not_found"})

            def do_DELETE(self):
                if self._auth() is None:
                    return
                if daemon._m0_handle(self, "DELETE", self.path):
                    return
                config_prefix = "/api/config/profiles/"
                if self.path.startswith(config_prefix):
                    profile_id = self.path[len(config_prefix):]
                    if not profile_id.startswith("config-") or len(profile_id) != 23 or not profile_id[7:].isalnum():
                        self._send(404, {"error": "not_found"})
                        return
                    if not any(p["id"] == profile_id for p in daemon.store.list_configuration_profiles()):
                        self._send(404, {"error": "configuration_profile_not_found"})
                        return
                    daemon.store.delete_configuration_profile(profile_id)
                    self._send(200, {"ok": True, "id": profile_id})
                    return
                prefix = "/api/providers/"
                if not self.path.startswith(prefix):
                    self._send(404, {"error": "not_found"})
                    return
                pid = self.path[len(prefix):]
                if not pid or "/" in pid or daemon._providers is None:
                    self._send(404, {"error": "not_found"})
                    return
                if not any(provider["id"] == pid for provider in daemon.store.list_providers()):
                    self._send(404, {"error": "provider_not_found"})
                    return
                daemon._providers.delete(pid)
                self._send(200, {"ok": True, "id": pid})

            def do_PUT(self):
                if self._auth() is None:
                    return
                if daemon._m0_handle(self, "PUT", self.path):
                    return
                if self.path == "/api/routing/config":
                    if daemon._gateway is None:
                        self._send(503, {"error": "provider_gateway_unavailable"})
                        return
                    try:
                        config = daemon.store.set_routing_config(self._body())
                        config["providers"] = [self._public_provider(p, include_key_ref=False) for p in config["providers"]]
                        config["gateway_token"] = daemon._gateway.token()
                        self._send(200, config)
                    except (TypeError, ValueError) as exc:
                        self._send(400, {"error": str(exc)})
                    return
                if self.path == "/api/providers/active":
                    data = self._body()
                    try:
                        if not isinstance(data, dict):
                            raise ValueError("request body must be an object")
                        result = daemon.store.activate_provider(data.get("id"), data.get("model"))
                        self._send(200, result)
                    except KeyError as exc:
                        self._send(404, {"error": str(exc)})
                    except (TypeError, ValueError) as exc:
                        self._send(400, {"error": str(exc)})
                    return
                prefix = "/api/config/profiles/"
                suffix = "/activate"
                if not self.path.startswith(prefix) or not self.path.endswith(suffix):
                    self._send(404, {"error": "not_found"})
                    return
                profile_id = self.path[len(prefix):-len(suffix)]
                if not profile_id.startswith("config-") or len(profile_id) != 23 or not profile_id[7:].isalnum():
                    self._send(404, {"error": "not_found"})
                    return
                try:
                    self._send(200, daemon.store.activate_configuration_profile(profile_id))
                except KeyError:
                    self._send(404, {"error": "configuration_profile_not_found"})
                except (TypeError, ValueError) as exc:
                    self._send(400, {"error": str(exc)})


        httpd = ThreadingHTTPServer((HOST, PORT), Handler)
        self._httpd = httpd

        def _shutdown(signum, frame):
            daemon._stop.set()
            try:
                from .routing_lifecycle import shutdown_routing_lifecycle

                shutdown_routing_lifecycle(daemon)
            except Exception:
                pass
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
