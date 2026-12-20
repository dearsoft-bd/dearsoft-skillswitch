"""HTTP dispatch for M3j Session Manager endpoints."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .sessions import SessionService

_SESSION_ITEM_RE = re.compile(r"^/api/sessions/([A-Za-z0-9_-]+)/?$")
_SESSION_EXPORT_RE = re.compile(r"^/api/sessions/([A-Za-z0-9_-]+)/export/?$")
_SESSION_RESUME_RE = re.compile(r"^/api/sessions/([A-Za-z0-9_-]+)/resume/?$")
_SESSION_SPECIAL = {
    "search",
    "locations",
    "rescan",
    "batch-delete",
    "index",
}


def _sessions(daemon: Any) -> SessionService:
    service = getattr(daemon, "_session_service", None)
    if service is None:
        service = SessionService(
            getattr(daemon, "store", None),
            home=getattr(daemon, "home", None),
            platform=getattr(daemon, "platform", None),
            env=getattr(daemon, "env", None),
        )
        try:
            daemon._session_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def _query_value(query: dict, key: str, default: str = "") -> str:
    values = query.get(key)
    if not values:
        return default
    return str(values[0])


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]
    parsed = urlsplit(path)
    query = parse_qs(parsed.query)

    if method == "GET":
        if clean_path == "/api/sessions":
            if handler._auth() is None:
                return True
            app_id = _query_value(query, "app") or None
            text = _query_value(query, "query")
            group = _query_value(query, "group", "time") or "time"
            archive = _query_value(query, "archive", "all") or "all"
            try:
                result = _sessions(daemon).list_sessions(
                    app_id=app_id, query=text, group=group, archive=archive
                )
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
                return True
            handler._send(200, result)
            return True
        if clean_path == "/api/sessions/search":
            if handler._auth() is None:
                return True
            q = _query_value(query, "q")
            app_id = _query_value(query, "app") or None
            try:
                result = _sessions(daemon).search_text(q, app_id=app_id)
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
                return True
            handler._send(200, result)
            return True
        if clean_path == "/api/sessions/locations":
            if handler._auth() is None:
                return True
            handler._send(200, {"locations": _sessions(daemon).locations()})
            return True
        if clean_path == "/api/sessions/index":
            if handler._auth() is None:
                return True
            handler._send(200, _sessions(daemon).index_status())
            return True
        match = _SESSION_EXPORT_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _sessions(daemon).export_markdown(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "session_not_found"})
            return True
        match = _SESSION_ITEM_RE.match(clean_path)
        if match and match.group(1) not in _SESSION_SPECIAL:
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _sessions(daemon).get_session(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "session_not_found"})
            return True
        return False

    if method == "POST":
        if clean_path == "/api/sessions/rescan":
            if handler._auth() is None:
                return True
            body = handler._body()
            if body is None:
                body = {}
            if not isinstance(body, dict):
                handler._send(400, {"error": "request body must be an object"})
                return True
            app_id = body.get("app_id")
            try:
                handler._send(200, _sessions(daemon).rescan(app_id))
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if clean_path == "/api/sessions/batch-delete":
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                result = _sessions(daemon).batch_delete(body.get("ids"))
                handler._send(200, result)
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _SESSION_RESUME_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _sessions(daemon).resume_info(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "session_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "PUT":
        if clean_path == "/api/sessions/index":
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                result = _sessions(daemon).set_index_enabled(body.get("enabled"))
                handler._send(200, result)
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "DELETE":
        match = _SESSION_ITEM_RE.match(clean_path)
        if match and match.group(1) not in _SESSION_SPECIAL:
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _sessions(daemon).delete_session(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "session_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    return False


__all__ = ["handle"]
