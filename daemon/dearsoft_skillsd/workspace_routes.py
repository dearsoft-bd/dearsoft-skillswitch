"""HTTP dispatch for M3l Workspace + daily memory + Hermes memory endpoints."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .workspace import WorkspaceService

_WORK_FILE_RE = re.compile(r"^/api/workspace/files/([A-Za-z0-9._-]+)/?$")
_DAILY_ITEM_RE = re.compile(
    r"^/api/workspace/daily-memory/([A-Za-z0-9._-]+)/?$"
)
_HERMES_ITEM_RE = re.compile(r"^/api/workspace/hermes/memory/([a-z]+)/?$")


def _workspace(daemon: Any) -> WorkspaceService:
    service = getattr(daemon, "_workspace_service", None)
    if service is None:
        service = WorkspaceService(
            getattr(daemon, "store", None),
            home=getattr(daemon, "home", None),
            platform=getattr(daemon, "platform", None),
            env=getattr(daemon, "env", None),
        )
        try:
            daemon._workspace_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def _content_from_body(body: Any) -> Any:
    if not isinstance(body, dict):
        raise ValueError("request body must be an object")
    if "content" not in body:
        raise ValueError("content is required")
    return body.get("content")


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]
    parsed = urlsplit(path)
    query = parse_qs(parsed.query)

    if method == "GET":
        if clean_path == "/api/workspace":
            if handler._auth() is None:
                return True
            handler._send(200, _workspace(daemon).list_workspace())
            return True
        match = _WORK_FILE_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                handler._send(
                    200, _workspace(daemon).get_workspace_file(match.group(1))
                )
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if clean_path == "/api/workspace/daily-memory":
            if handler._auth() is None:
                return True
            handler._send(200, _workspace(daemon).list_daily_memory())
            return True
        if clean_path == "/api/workspace/daily-memory/search":
            if handler._auth() is None:
                return True
            q = (query.get("q") or [""])[0]
            handler._send(200, _workspace(daemon).search_daily_memory(q))
            return True
        match = _DAILY_ITEM_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                handler._send(
                    200, _workspace(daemon).get_daily_memory(match.group(1))
                )
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if clean_path in (
            "/api/workspace/hermes/memory",
            "/api/workspace/hermes",
        ):
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _workspace(daemon).get_hermes_memory())
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _HERMES_ITEM_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                handler._send(
                    200, _workspace(daemon).get_hermes_memory(match.group(1))
                )
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "PUT":
        match = _WORK_FILE_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                content = _content_from_body(body)
                handler._send(
                    200,
                    _workspace(daemon).write_workspace_file(
                        match.group(1), content
                    ),
                )
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _DAILY_ITEM_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                content = _content_from_body(body)
                handler._send(
                    200,
                    _workspace(daemon).write_daily_memory(
                        match.group(1), content
                    ),
                )
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _HERMES_ITEM_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                handler._send(
                    200,
                    _workspace(daemon).update_hermes_memory(
                        match.group(1), body
                    ),
                )
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "DELETE":
        match = _DAILY_ITEM_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                handler._send(
                    200,
                    _workspace(daemon).delete_daily_memory(match.group(1)),
                )
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    return False


__all__ = ["handle"]
