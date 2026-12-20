"""HTTP dispatch for M3a MCP matrix backend (server CRUD, bindings, sync)."""

from __future__ import annotations

import re
from typing import Any, Dict
from urllib.parse import parse_qs, urlsplit

from .mcp import MCP_APP_LABELS, MCP_SYNC_APPS, MCP_TEMPLATES, McpService
from .prompts import PROMPT_APPS, PROMPT_TARGETS, PromptService

_PROMPT_ITEM_RE = re.compile(r"^/api/prompts/([A-Za-z0-9._-]+)/?$")
_PROMPT_ENABLE_RE = re.compile(r"^/api/prompts/([A-Za-z0-9._-]+)/enable/?$")
_PROMPT_DISABLE_RE = re.compile(r"^/api/prompts/([A-Za-z0-9._-]+)/disable/?$")
_PROMPT_COPY_RE = re.compile(r"^/api/prompts/([A-Za-z0-9._-]+)/copy/?$")
_PROMPT_SPECIAL = ("current", "import-current")

_MCP_ITEM_RE = re.compile(r"^/api/mcp/([A-Za-z0-9._-]+)/?$")
_MCP_BINDINGS_RE = re.compile(r"^/api/mcp/([A-Za-z0-9._-]+)/bindings/?$")
_MCP_SYNC_ITEM_RE = re.compile(r"^/api/mcp/([A-Za-z0-9._-]+)/sync/?$")
_MCP_TEST_RE = re.compile(r"^/api/mcp/([A-Za-z0-9._-]+)/test/?$")


def _mcp(daemon: Any) -> McpService:
    service = getattr(daemon, "_mcp_service", None)
    if service is None:
        service = McpService(
            daemon.store,
            vault=getattr(daemon, "vault", None),
            home=getattr(daemon, "home", None),
            platform=getattr(daemon, "platform", None),
            env=getattr(daemon, "env", None),
            backup_root=getattr(daemon, "backup_root", None),
        )
        try:
            daemon._mcp_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def _apps_payload() -> list:
    return [
        {"id": app_id, "label": MCP_APP_LABELS.get(app_id, app_id)}
        for app_id in MCP_SYNC_APPS
    ]


def _template(template_id: Any) -> Dict[str, Any]:
    for template in MCP_TEMPLATES:
        if template["id"] == template_id:
            return dict(template)
    raise ValueError(f"unknown MCP template: {template_id}")


def _binding_updates(body: Any) -> Dict[str, bool]:
    if not isinstance(body, dict):
        raise ValueError("request body must be an object")
    if "app_id" in body or "enabled" in body:
        app_id = body.get("app_id")
        enabled = body.get("enabled")
        if not isinstance(app_id, str) or not app_id:
            raise ValueError("app_id is required")
        if not isinstance(enabled, bool):
            raise ValueError("enabled must be a boolean")
        return {app_id: enabled}
    if "bindings" in body:
        value = body.get("bindings")
        if not isinstance(value, dict):
            raise ValueError("bindings must be an object")
        return value
    return body


def _prompts(daemon: Any) -> PromptService:
    service = getattr(daemon, "_prompt_service", None)
    if service is None:
        service = PromptService(
            daemon.store,
            home=getattr(daemon, "home", None),
            platform=getattr(daemon, "platform", None),
            env=getattr(daemon, "env", None),
            backup_root=getattr(daemon, "backup_root", None),
        )
        try:
            daemon._prompt_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def _prompt_apps_payload() -> list:
    return [
        {"id": app_id, "label": PROMPT_TARGETS[app_id]["label"]}
        for app_id in PROMPT_APPS
    ]


def _handle_prompt_routes(
    daemon: Any, handler: Any, method: str, path: str
) -> bool:
    clean_path = path.split("?", 1)[0]

    if method == "GET":
        if clean_path == "/api/prompts":
            if handler._auth() is None:
                return True
            query = parse_qs(urlsplit(path).query)
            app_id = (query.get("app") or [""])[0] or None
            search = (query.get("query") or [""])[0] or None
            service = _prompts(daemon)
            try:
                prompts = service.list_prompts(app_id=app_id, query=search)
                targets = service.targets()
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
                return True
            handler._send(
                200,
                {
                    "prompts": prompts,
                    "targets": targets,
                    "apps": _prompt_apps_payload(),
                },
            )
            return True
        if clean_path == "/api/prompts/current":
            if handler._auth() is None:
                return True
            query = parse_qs(urlsplit(path).query)
            app_id = (query.get("app") or [""])[0]
            if not app_id:
                handler._send(400, {"error": "app is required"})
                return True
            try:
                handler._send(200, _prompts(daemon).current(app_id))
            except ValueError as exc:
                handler._send(404, {"error": str(exc)})
            return True
        match = _PROMPT_ITEM_RE.match(clean_path)
        if match and match.group(1) not in _PROMPT_SPECIAL:
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _prompts(daemon).get_prompt(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "prompt_not_found"})
            return True
        return False

    if method == "POST":
        if clean_path == "/api/prompts":
            try:
                body = handler._body()
                prompt = _prompts(daemon).create_prompt(body)
                handler._send(200, {"ok": True, "prompt": prompt})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if clean_path == "/api/prompts/import-current":
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                app_id = body.get("app_id")
                if not isinstance(app_id, str) or not app_id:
                    raise ValueError("app_id is required")
                result = _prompts(daemon).import_current(app_id, body.get("name"))
                handler._send(200, result)
            except ValueError as exc:
                if "prompt_file_not_found" in str(exc):
                    handler._send(404, {"error": "prompt_file_not_found"})
                else:
                    handler._send(400, {"error": str(exc)})
            return True
        match = _PROMPT_ENABLE_RE.match(clean_path)
        if match:
            try:
                handler._send(200, _prompts(daemon).enable_prompt(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "prompt_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _PROMPT_DISABLE_RE.match(clean_path)
        if match:
            try:
                handler._send(200, _prompts(daemon).disable_prompt(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "prompt_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _PROMPT_COPY_RE.match(clean_path)
        if match:
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                result = _prompts(daemon).copy_prompt(
                    match.group(1), body.get("apps")
                )
                handler._send(200, result)
            except KeyError:
                handler._send(404, {"error": "prompt_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "PUT":
        match = _PROMPT_ITEM_RE.match(clean_path)
        if match and match.group(1) not in _PROMPT_SPECIAL:
            try:
                body = handler._body()
                prompt = _prompts(daemon).update_prompt(match.group(1), body)
                handler._send(200, {"ok": True, "prompt": prompt})
            except KeyError:
                handler._send(404, {"error": "prompt_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "DELETE":
        match = _PROMPT_ITEM_RE.match(clean_path)
        if match and match.group(1) not in _PROMPT_SPECIAL:
            try:
                result = _prompts(daemon).delete_prompt(match.group(1))
                handler._send(200, {"ok": True, **result})
            except KeyError:
                handler._send(404, {"error": "prompt_not_found"})
            return True
        return False

    return False


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]

    from .accounts_routes import handle as handle_accounts
    from .cloud_sync_routes import handle as handle_cloud_sync
    from .data_tools_routes import handle as handle_data_tools
    from .deeplink_routes import handle as handle_deeplinks
    from .diagnostics_routes import handle as handle_diagnostics
    from .plugins_routes import handle as handle_plugins
    from .pricing_routes import handle as handle_pricing
    from .projects_routes import handle as handle_projects
    from .quota_routes import handle as handle_quota
    from .sessions_routes import handle as handle_sessions
    from .skills_routes import handle as handle_skills
    from .tools_routes import handle as handle_tools
    from .updates_routes import handle as handle_updates
    from .usage_routes import handle as handle_usage
    from .workspace_routes import handle as handle_workspace

    if handle_accounts(daemon, handler, method, path):
        return True
    if handle_cloud_sync(daemon, handler, method, path):
        return True
    if handle_data_tools(daemon, handler, method, path):
        return True
    if handle_deeplinks(daemon, handler, method, path):
        return True
    if handle_diagnostics(daemon, handler, method, path):
        return True
    if handle_plugins(daemon, handler, method, path):
        return True
    if handle_pricing(daemon, handler, method, path):
        return True
    if handle_projects(daemon, handler, method, path):
        return True
    if handle_quota(daemon, handler, method, path):
        return True
    if handle_sessions(daemon, handler, method, path):
        return True
    if handle_tools(daemon, handler, method, path):
        return True
    if handle_updates(daemon, handler, method, path):
        return True
    if handle_usage(daemon, handler, method, path):
        return True
    if handle_workspace(daemon, handler, method, path):
        return True
    if handle_skills(daemon, handler, method, path):
        return True

    if _handle_prompt_routes(daemon, handler, method, path):
        return True

    if method == "GET":
        if clean_path == "/api/mcp":
            if handler._auth() is None:
                return True
            service = _mcp(daemon)
            handler._send(
                200,
                {
                    "servers": service.list_servers(),
                    "apps": _apps_payload(),
                    "templates": MCP_TEMPLATES,
                },
            )
            return True
        if clean_path == "/api/mcp/templates":
            if handler._auth() is None:
                return True
            handler._send(200, {"templates": MCP_TEMPLATES})
            return True
        if clean_path in ("/api/mcp/scan", "/api/mcp/import-scan"):
            if handler._auth() is None:
                return True
            service = _mcp(daemon)
            query = parse_qs(urlsplit(path).query)
            app_id = (query.get("app") or [""])[0] or None
            try:
                if app_id:
                    handler._send(200, service.scan_app(app_id))
                else:
                    handler._send(200, service.scan_all())
            except ValueError as exc:
                handler._send(404, {"error": str(exc)})
            return True
        match = _MCP_BINDINGS_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                bindings = _mcp(daemon).get_bindings(match.group(1))
                handler._send(
                    200,
                    {
                        "server_id": match.group(1),
                        "bindings": bindings,
                    },
                )
            except KeyError:
                handler._send(404, {"error": "mcp_server_not_found"})
            return True
        match = _MCP_ITEM_RE.match(clean_path)
        if match and match.group(1) not in (
            "templates",
            "scan",
            "import-scan",
            "import",
            "sync",
            "parse",
        ):
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _mcp(daemon).get_server(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "mcp_server_not_found"})
            return True
        return False

    if method == "POST":
        if clean_path == "/api/mcp":
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                bindings = body.get("bindings")
                payload = dict(body)
                payload.pop("bindings", None)
                if payload.get("template_id"):
                    template = _template(payload.get("template_id"))
                    template.pop("id", None)
                    template.pop("title", None)
                    merged = dict(template)
                    merged.update(payload)
                    payload = merged
                payload.pop("template_id", None)
                service = _mcp(daemon)
                server = service.create_server(payload)
                sync = None
                if bindings is not None:
                    updates = _binding_updates({"bindings": bindings})
                    service.set_bindings(server["id"], updates)
                    sync = service.sync_server(server["id"])
                handler._send(
                    200,
                    {
                        "ok": True,
                        "server": service.get_server(server["id"]),
                        "sync": sync,
                    },
                )
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if clean_path == "/api/mcp/parse":
            try:
                body = handler._body()
                if not isinstance(body, dict) or "config" not in body:
                    raise ValueError("config is required")
                servers = McpService.parse_config(body.get("config"))
                handler._send(200, {"ok": True, "servers": servers})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if clean_path in ("/api/mcp/import-scan", "/api/mcp/scan"):
            try:
                body = handler._body()
                app_id = body.get("app_id") if isinstance(body, dict) else None
                service = _mcp(daemon)
                if app_id:
                    handler._send(200, service.scan_app(app_id))
                else:
                    handler._send(200, service.scan_all())
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if clean_path == "/api/mcp/import":
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                app_id = body.get("app_id")
                if not isinstance(app_id, str) or not app_id:
                    raise ValueError("app_id is required")
                names = body.get("names")
                if names is not None and (
                    not isinstance(names, list)
                    or not all(isinstance(item, str) for item in names)
                ):
                    raise ValueError("names must be a list of strings")
                handler._send(200, _mcp(daemon).import_from_app(app_id, names))
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if clean_path == "/api/mcp/sync":
            handler._send(200, _mcp(daemon).sync_all())
            return True
        match = _MCP_SYNC_ITEM_RE.match(clean_path)
        if match:
            try:
                result = _mcp(daemon).sync_server(match.group(1))
                handler._send(200, result)
            except KeyError:
                handler._send(404, {"error": "mcp_server_not_found"})
            return True
        match = _MCP_TEST_RE.match(clean_path)
        if match:
            body = handler._body()
            timeout = 3.0
            if isinstance(body, dict) and body.get("timeout_ms") is not None:
                try:
                    timeout = max(0.2, min(float(body["timeout_ms"]) / 1000.0, 30.0))
                except (TypeError, ValueError):
                    handler._send(400, {"error": "timeout_ms must be a number"})
                    return True
            try:
                handler._send(
                    200, _mcp(daemon).test_server(match.group(1), timeout=timeout)
                )
            except KeyError:
                handler._send(404, {"error": "mcp_server_not_found"})
            return True
        return False

    if method == "PUT":
        match = _MCP_BINDINGS_RE.match(clean_path)
        if match:
            server_id = match.group(1)
            try:
                updates = _binding_updates(handler._body())
                service = _mcp(daemon)
                bindings = service.set_bindings(server_id, updates)
                sync = service.sync_server(server_id)
                handler._send(
                    200,
                    {
                        "ok": True,
                        "server_id": server_id,
                        "bindings": bindings,
                        "sync": sync,
                        "server": service.get_server(server_id),
                    },
                )
            except KeyError:
                handler._send(404, {"error": "mcp_server_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _MCP_ITEM_RE.match(clean_path)
        if match and match.group(1) not in (
            "templates",
            "scan",
            "import-scan",
            "import",
            "sync",
            "parse",
        ):
            server_id = match.group(1)
            try:
                body = handler._body()
                service = _mcp(daemon)
                server = service.update_server(server_id, body)
                sync = service.sync_server(server_id)
                handler._send(
                    200,
                    {"ok": True, "server": server, "sync": sync},
                )
            except KeyError:
                handler._send(404, {"error": "mcp_server_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "DELETE":
        match = _MCP_ITEM_RE.match(clean_path)
        if match:
            server_id = match.group(1)
            try:
                result = _mcp(daemon).delete_server(server_id)
                handler._send(200, {"ok": True, **result})
            except KeyError:
                handler._send(404, {"error": "mcp_server_not_found"})
            return True
        return False

    return False


__all__ = ["handle"]
