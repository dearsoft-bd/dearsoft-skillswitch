"""HTTP dispatch for M0 settings, apps and backup endpoints.

Called from ``app.py`` handlers via ``daemon._m0_handle(self, method, path)``.
Returns True when the request was handled (response already sent).
GET requests authenticate internally; PUT/POST/DELETE callers in app.py have
already authenticated the request.
"""

from __future__ import annotations

import re
from typing import Any

_APP_SETTINGS_RE = re.compile(r"^/api/apps/([a-z0-9-]+)/settings$")
_BACKUP_RE = re.compile(r"^/api/backups/([A-Za-z0-9_-]+)$")
_BACKUP_RESTORE_RE = re.compile(r"^/api/backups/([A-Za-z0-9_-]+)/restore$")


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]

    from .m1_routes import handle as handle_m1

    if handle_m1(daemon, handler, method, path):
        return True

    if method == "GET":
        if clean_path == "/api/settings":
            if handler._auth() is None:
                return True
            handler._send(200, daemon.settings_service().payload())
            return True
        if clean_path == "/api/apps":
            if handler._auth() is None:
                return True
            handler._send(200, {"apps": daemon.settings_service().list_apps()})
            return True
        match = _APP_SETTINGS_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                payload = daemon.settings_service().app_settings_payload(match.group(1))
            except KeyError:
                handler._send(404, {"error": "app_not_found"})
                return True
            handler._send(200, payload)
            return True
        if clean_path == "/api/backups":
            if handler._auth() is None:
                return True
            handler._send(200, {"backups": daemon.backup_service().list_backups()})
            return True
        return False

    if method == "PUT":
        if clean_path == "/api/settings":
            try:
                handler._send(200, daemon.settings_service().update(handler._body()))
            except (TypeError, ValueError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _APP_SETTINGS_RE.match(clean_path)
        if match:
            try:
                result = daemon.settings_service().set_app_settings(
                    match.group(1), handler._body()
                )
                handler._send(200, result)
            except KeyError:
                handler._send(404, {"error": "app_not_found"})
            except (TypeError, ValueError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "POST":
        if clean_path == "/api/backups":
            try:
                body = handler._body()
                label = body.get("label", "manual") if isinstance(body, dict) else "manual"
                backup = daemon.backup_service().create_db_backup(label=str(label))
                handler._send(200, {"ok": True, "backup": backup})
            except (TypeError, ValueError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _BACKUP_RESTORE_RE.match(clean_path)
        if match:
            try:
                result = daemon.backup_service().restore_backup(match.group(1))
                handler._send(200, result)
            except KeyError:
                handler._send(404, {"error": "backup_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "DELETE":
        match = _BACKUP_RE.match(clean_path)
        if match:
            if daemon.backup_service().delete_backup(match.group(1)):
                handler._send(200, {"ok": True, "id": match.group(1)})
            else:
                handler._send(404, {"error": "backup_not_found"})
            return True
        return False

    return False
