"""HTTP dispatch for M5d CLI tool manager + env conflict diagnostics."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import unquote

from .tools_manager import ToolsError, ToolsService
from .wsl_tools import WSLError, WSLService

_TOOL_ACTION_RE = re.compile(r"^/api/tools/([^/]+)/action/?$")
_WSL_DISTRO_RE = re.compile(r"^/api/tools/wsl/([^/]+)/?$")
_WSL_ACTION_RE = re.compile(r"^/api/tools/wsl/([^/]+)/action/?$")


def _wsl(daemon: Any) -> WSLService:
    service = getattr(daemon, "_wsl_service", None)
    if service is None:
        service = WSLService(
            runner=getattr(daemon, "_tools_runner", None),
            platform=getattr(daemon, "platform", None),
            env=getattr(daemon, "env", None),
        )
        try:
            daemon._wsl_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def _tools(daemon: Any) -> ToolsService:
    service = getattr(daemon, "_tools_service", None)
    if service is None:
        service = ToolsService(
            runner=getattr(daemon, "_tools_runner", None),
            which=getattr(daemon, "_tools_which", None),
            path_scan=getattr(daemon, "_tools_path_scan", None),
            env=getattr(daemon, "_tools_env", None),
        )
        try:
            daemon._tools_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]

    if method == "GET":
        if clean_path == "/api/tools/wsl":
            if handler._auth() is None:
                return True
            handler._send(200, _wsl(daemon).list_distros())
            return True
        match = _WSL_DISTRO_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            distro = unquote(match.group(1))
            try:
                handler._send(200, _wsl(daemon).distro_tools(distro))
            except WSLError as exc:
                code = 404 if str(exc) == "unknown_distro" else 400
                handler._send(code, {"error": str(exc)})
            return True
        if clean_path == "/api/tools":
            if handler._auth() is None:
                return True
            service = _tools(daemon)
            payload = service.list_tools()
            payload["env"] = service.env_report()
            handler._send(200, payload)
            return True
        if clean_path == "/api/tools/env":
            if handler._auth() is None:
                return True
            handler._send(200, _tools(daemon).env_report())
            return True
        return False

    if method == "POST":
        match = _WSL_ACTION_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                handler._send(
                    200,
                    _wsl(daemon).run_action(unquote(match.group(1)), body),
                )
            except WSLError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _TOOL_ACTION_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                handler._send(
                    200, _tools(daemon).run_action(match.group(1), body)
                )
            except ToolsError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    return False


__all__ = ["handle"]
