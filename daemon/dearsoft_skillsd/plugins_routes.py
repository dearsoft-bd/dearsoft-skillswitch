"""HTTP dispatch for M3h Plugins endpoints."""

from __future__ import annotations

import re
from typing import Any

from .plugins import PLUGIN_APP_IDS, PluginError, PluginService

_PLUGIN_APP_RE = re.compile(r"^/api/plugins/([a-z0-9-]+)/?$")
_PLUGIN_ACTION_RE = re.compile(r"^/api/plugins/([a-z0-9-]+)/action/?$")


def _plugins(daemon: Any) -> PluginService:
    service = getattr(daemon, "_plugin_service", None)
    if service is None:
        service = PluginService()
        try:
            daemon._plugin_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]

    if method == "GET":
        if clean_path == "/api/plugins":
            if handler._auth() is None:
                return True
            handler._send(200, _plugins(daemon).list_all())
            return True
        match = _PLUGIN_APP_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            app_id = match.group(1)
            if app_id not in PLUGIN_APP_IDS:
                handler._send(404, {"error": "plugin_app_not_found"})
                return True
            try:
                service = _plugins(daemon)
                result = service.list_plugins(app_id)
                result["cli_installed"] = service.app_info(app_id)["installed"]
                handler._send(200, result)
            except PluginError as exc:
                handler._send(404, {"error": str(exc)})
            return True
        return False

    if method == "POST":
        match = _PLUGIN_ACTION_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            app_id = match.group(1)
            if app_id not in PLUGIN_APP_IDS:
                handler._send(404, {"error": "plugin_app_not_found"})
                return True
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise PluginError("request body must be an object")
                action = body.get("action")
                target = body.get("target")
                result = _plugins(daemon).run_action(app_id, action, target)
                handler._send(200, result)
            except PluginError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    return False


__all__ = ["PLUGIN_APP_IDS", "handle"]
