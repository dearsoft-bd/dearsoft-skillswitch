"""HTTP dispatch for M5b data tools (SQL export/import, DB backups)."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .data_tools import DataToolsError, DataToolsService

_BACKUP_ACTION_RE = re.compile(r"^/api/data/db-backups/([^/]+)/(restore|rename)/?$")
_BACKUP_ITEM_RE = re.compile(r"^/api/data/db-backups/([^/]+)/?$")


def _data(daemon: Any) -> DataToolsService:
    service = getattr(daemon, "_data_tools_service", None)
    if service is None:
        service = DataToolsService(
            daemon.store,
            backup_dir=getattr(daemon, "_data_backup_dir", None),
            clock=getattr(daemon, "_data_clock", None),
        )
        try:
            daemon._data_tools_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]
    query = parse_qs(urlsplit(path).query)

    if method == "GET":
        if clean_path == "/api/data/info":
            if handler._auth() is None:
                return True
            handler._send(200, _data(daemon).info())
            return True
        if clean_path == "/api/data/sql/export":
            if handler._auth() is None:
                return True
            include_usage = (query.get("include_usage") or ["0"])[0].lower() in (
                "1", "true", "yes", "on",
            )
            handler._send(200, _data(daemon).export_sql(include_usage=include_usage))
            return True
        if clean_path == "/api/data/db-backups":
            if handler._auth() is None:
                return True
            service = _data(daemon)
            handler._send(
                200,
                {
                    "backups": service.list_backups(),
                    "settings": service.get_backup_settings(),
                    "backup_dir": "db-backups",
                },
            )
            return True
        return False

    if method == "POST":
        if clean_path == "/api/data/sql/export":
            if handler._auth() is None:
                return True
            body = handler._body()
            if body is not None and not isinstance(body, dict):
                handler._send(400, {"error": "request body must be an object"})
                return True
            include_usage = bool((body or {}).get("include_usage", False))
            handler._send(200, _data(daemon).export_sql(include_usage=include_usage))
            return True
        if clean_path == "/api/data/sql/import":
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise DataToolsError("request body must be an object")
                dry_run = bool(body.get("dry_run", False))
                handler._send(
                    200,
                    _data(daemon).import_sql(body.get("sql"), dry_run=dry_run),
                )
            except DataToolsError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if clean_path == "/api/data/db-backups":
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                if body is not None and not isinstance(body, dict):
                    raise DataToolsError("request body must be an object")
                label = (body or {}).get("label", "manual")
                handler._send(200, _data(daemon).create_backup(label))
            except DataToolsError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _BACKUP_ACTION_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            backup_id, action = match.group(1), match.group(2)
            try:
                if action == "restore":
                    handler._send(200, _data(daemon).restore_backup(backup_id))
                else:
                    body = handler._body()
                    if not isinstance(body, dict):
                        raise DataToolsError("request body must be an object")
                    handler._send(
                        200,
                        _data(daemon).rename_backup(backup_id, body.get("label")),
                    )
            except KeyError:
                handler._send(404, {"error": "backup_not_found"})
            except DataToolsError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "PUT":
        if clean_path == "/api/data/db-backups/settings":
            if handler._auth() is None:
                return True
            try:
                handler._send(
                    200,
                    _data(daemon).update_backup_settings(handler._body()),
                )
            except DataToolsError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "DELETE":
        match = _BACKUP_ITEM_RE.match(clean_path)
        if match and match.group(1) != "settings":
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _data(daemon).delete_backup(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "backup_not_found"})
            except DataToolsError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    return False


__all__ = ["handle"]
