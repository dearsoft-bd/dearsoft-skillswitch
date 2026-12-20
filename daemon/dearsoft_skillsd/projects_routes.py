"""HTTP dispatch for M5e projects / project switcher."""

from __future__ import annotations

import re
from typing import Any

from .projects import ProjectError, ProjectService

_ITEM_RE = re.compile(r"^/api/projects/([^/]+)/?$")
_ACTION_RE = re.compile(r"^/api/projects/([^/]+)/(capture|switch)/?$")


def _projects(daemon: Any) -> ProjectService:
    service = getattr(daemon, "_project_service", None)
    if service is None:
        service = ProjectService(
            daemon.store,
            clock=getattr(daemon, "_projects_clock", None),
        )
        try:
            daemon._project_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]

    if method == "GET":
        if clean_path == "/api/projects":
            if handler._auth() is None:
                return True
            handler._send(200, _projects(daemon).list_projects())
            return True
        if clean_path == "/api/projects/active":
            if handler._auth() is None:
                return True
            handler._send(200, _projects(daemon).active_project())
            return True
        match = _ITEM_RE.match(clean_path)
        if match and match.group(1) != "active":
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _projects(daemon).get_project(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "project_not_found"})
            except ProjectError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "POST":
        if clean_path == "/api/projects":
            if handler._auth() is None:
                return True
            try:
                project = _projects(daemon).create_project(handler._body())
                handler._send(200, {"ok": True, "project": project})
            except ProjectError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _ACTION_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            project_id, action = match.group(1), match.group(2)
            try:
                service = _projects(daemon)
                if action == "capture":
                    handler._send(200, service.capture_project(project_id))
                else:
                    handler._send(200, service.switch_project(project_id))
            except KeyError:
                handler._send(404, {"error": "project_not_found"})
            except ProjectError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "PUT":
        match = _ITEM_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                project = _projects(daemon).update_project(match.group(1), handler._body())
                handler._send(200, {"ok": True, "project": project})
            except KeyError:
                handler._send(404, {"error": "project_not_found"})
            except ProjectError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "DELETE":
        match = _ITEM_RE.match(clean_path)
        if match and match.group(1) != "active":
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _projects(daemon).delete_project(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "project_not_found"})
            except ProjectError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    return False


__all__ = ["handle"]
