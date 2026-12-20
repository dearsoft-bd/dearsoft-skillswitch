"""HTTP dispatch for M3e Skills center endpoints."""

from __future__ import annotations

import re
from typing import Any, Dict
from urllib.parse import parse_qs, urlsplit

from .skills_center import SKILL_APPS, SkillsCenterService

_SKILL_ITEM_RE = re.compile(r"^/api/skills/([A-Za-z0-9._-]+)/?$")
_SKILL_BINDINGS_RE = re.compile(r"^/api/skills/([A-Za-z0-9._-]+)/bindings/?$")
_SKILL_SYNC_RE = re.compile(r"^/api/skills/([A-Za-z0-9._-]+)/sync/?$")
_SKILL_UNINSTALL_RE = re.compile(r"^/api/skills/([A-Za-z0-9._-]+)/uninstall/?$")
_SKILL_BACKUP_RESTORE_RE = re.compile(
    r"^/api/skills/backups/([A-Za-z0-9._-]+)/restore/?$"
)
_SKILL_REPO_ITEM_RE = re.compile(r"^/api/skills/repos/([A-Za-z0-9._-]+)/?$")
_SKILL_REPO_DISCOVER_RE = re.compile(
    r"^/api/skills/repos/([A-Za-z0-9._-]+)/discover/?$"
)
_SKILL_REPO_INSTALL_RE = re.compile(
    r"^/api/skills/repos/([A-Za-z0-9._-]+)/install/?$"
)
_SKILL_UPDATE_RE = re.compile(r"^/api/skills/([A-Za-z0-9._-]+)/update/?$")
_SKILL_SPECIAL = {
    "local",
    "discover",
    "sync-settings",
    "import-local",
    "resync",
    "backups",
    "install",
    "repos",
    "check-updates",
    "update-all",
}


def _skills(daemon: Any) -> SkillsCenterService:
    service = getattr(daemon, "_skills_center_service", None)
    if service is None:
        service = SkillsCenterService(
            daemon.store,
            home=getattr(daemon, "home", None),
            platform=getattr(daemon, "platform", None),
            env=getattr(daemon, "env", None),
            backup_root=getattr(daemon, "backup_root", None),
            vault=getattr(daemon, "vault", None),
        )
        try:
            daemon._skills_center_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def _binding_updates(body: Any) -> Dict[str, Any]:
    if not isinstance(body, dict):
        raise ValueError("request body must be an object")
    if "app_id" in body or "enabled" in body:
        app_id = body.get("app_id")
        enabled = body.get("enabled")
        if not isinstance(app_id, str) or not app_id:
            raise ValueError("app_id is required")
        if not isinstance(enabled, bool):
            raise ValueError("enabled must be a boolean")
        value: Dict[str, Any] = {"enabled": enabled}
        if "sync_method" in body:
            value["sync_method"] = body["sync_method"]
        return {app_id: value}
    if "bindings" in body:
        value = body.get("bindings")
        if not isinstance(value, dict):
            raise ValueError("bindings must be an object")
        return value
    return body


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]

    if method == "GET":
        if clean_path == "/api/skills":
            if handler._auth() is None:
                return True
            query = parse_qs(urlsplit(path).query)
            app_id = (query.get("app") or [""])[0] or None
            search = (query.get("query") or [""])[0] or None
            service = _skills(daemon)
            try:
                skills = service.list_skills(query=search, app_id=app_id)
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
                return True
            handler._send(
                200,
                {
                    "skills": skills,
                    "apps": service.targets(),
                    "settings": service.get_settings(),
                    "backups": service.list_backups(),
                },
            )
            return True
        if clean_path == "/api/skills/local":
            if handler._auth() is None:
                return True
            query = parse_qs(urlsplit(path).query)
            app_id = (query.get("app") or [""])[0] or None
            try:
                handler._send(200, _skills(daemon).discover_local(app_id))
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if clean_path == "/api/skills/discover":
            if handler._auth() is None:
                return True
            service = _skills(daemon)
            params = parse_qs(urlsplit(path).query)
            tab = (params.get("tab") or ["local"])[0]
            query = (params.get("query") or [""])[0]
            repo_id = (params.get("repo") or [""])[0] or None
            if tab == "skills_sh":
                try:
                    handler._send(200, service.search_registry(query))
                except RuntimeError as exc:
                    handler._send(
                        502,
                        {"error": "registry_unavailable", "detail": str(exc)},
                    )
                return True
            if repo_id:
                try:
                    handler._send(200, service.discover_repo(repo_id))
                except KeyError:
                    handler._send(404, {"error": "skill_repo_not_found"})
                except ValueError as exc:
                    handler._send(400, {"error": str(exc)})
                except RuntimeError as exc:
                    handler._send(
                        502,
                        {"error": "repo_unavailable", "detail": str(exc)},
                    )
                return True
            if tab == "repos":
                handler._send(200, {"repos": service.list_repos()})
                return True
            handler._send(
                200,
                {
                    "repos": service.list_repos(),
                    "local": service.discover_local(),
                },
            )
            return True
        if clean_path == "/api/skills/repos":
            if handler._auth() is None:
                return True
            handler._send(200, {"repos": _skills(daemon).list_repos()})
            return True
        match = _SKILL_REPO_ITEM_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _skills(daemon).get_repo(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "skill_repo_not_found"})
            return True
        if clean_path == "/api/skills/sync-settings":
            if handler._auth() is None:
                return True
            handler._send(200, _skills(daemon).get_settings())
            return True
        if clean_path == "/api/skills/backups":
            if handler._auth() is None:
                return True
            handler._send(200, {"backups": _skills(daemon).list_backups()})
            return True
        match = _SKILL_ITEM_RE.match(clean_path)
        if match and match.group(1) not in _SKILL_SPECIAL:
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _skills(daemon).get_skill(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "skill_not_found"})
            return True
        return False

    if method == "POST":
        if clean_path == "/api/skills/repos":
            try:
                repo = _skills(daemon).add_repo(handler._body())
                handler._send(200, {"ok": True, "repo": repo})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _SKILL_REPO_DISCOVER_RE.match(clean_path)
        if match:
            try:
                handler._send(200, _skills(daemon).discover_repo(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "skill_repo_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            except RuntimeError as exc:
                handler._send(
                    502, {"error": "repo_unavailable", "detail": str(exc)}
                )
            return True
        match = _SKILL_REPO_INSTALL_RE.match(clean_path)
        if match:
            repo_id = match.group(1)
            try:
                body = handler._body()
                if body is None:
                    body = {}
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                service = _skills(daemon)
                paths = body.get("paths")
                if isinstance(paths, list):
                    results = []
                    errors = []
                    for item in paths:
                        if not isinstance(item, str):
                            continue
                        try:
                            results.append(
                                service.install_repo_skill(
                                    repo_id, item, name=None
                                )
                            )
                        except Exception as exc:  # noqa: BLE001
                            errors.append({"path": item, "error": str(exc)})
                    handler._send(
                        200,
                        {
                            "ok": not errors,
                            "repo_id": repo_id,
                            "results": results,
                            "errors": errors,
                        },
                    )
                elif "path" in body:
                    handler._send(
                        200,
                        service.install_repo_skill(
                            repo_id,
                            str(body.get("path") or ""),
                            name=body.get("name"),
                        ),
                    )
                else:
                    handler._send(200, service.install_all_repo(repo_id))
            except KeyError:
                handler._send(404, {"error": "skill_repo_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            except RuntimeError as exc:
                handler._send(
                    502, {"error": "repo_unavailable", "detail": str(exc)}
                )
            return True
        if clean_path == "/api/skills/install":
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                service = _skills(daemon)
                if "zip_base64" in body:
                    handler._send(
                        200,
                        service.install_zip_base64(
                            body.get("zip_base64"),
                            filename=body.get("filename"),
                        ),
                    )
                elif body.get("repo_id"):
                    handler._send(
                        200,
                        service.install_repo_skill(
                            str(body.get("repo_id")),
                            str(body.get("path") or ""),
                            name=body.get("name"),
                        ),
                    )
                elif body.get("app_id"):
                    names = body.get("names")
                    if names is not None and (
                        not isinstance(names, list)
                        or not all(isinstance(item, str) for item in names)
                    ):
                        raise ValueError("names must be a list of strings")
                    handler._send(
                        200, service.import_local(str(body["app_id"]), names)
                    )
                else:
                    raise ValueError(
                        "zip_base64, repo_id, or app_id is required"
                    )
            except KeyError:
                handler._send(404, {"error": "skill_repo_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            except RuntimeError as exc:
                handler._send(
                    502, {"error": "repo_unavailable", "detail": str(exc)}
                )
            return True
        if clean_path == "/api/skills/check-updates":
            handler._send(200, _skills(daemon).check_updates())
            return True
        if clean_path == "/api/skills/update-all":
            handler._send(200, _skills(daemon).update_all())
            return True
        if clean_path == "/api/skills/import-local":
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
                handler._send(200, _skills(daemon).import_local(app_id, names))
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if clean_path == "/api/skills/resync":
            handler._send(200, _skills(daemon).resync_all())
            return True
        match = _SKILL_BACKUP_RESTORE_RE.match(clean_path)
        if match:
            try:
                handler._send(200, _skills(daemon).restore_backup(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "skill_backup_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _SKILL_UPDATE_RE.match(clean_path)
        if match:
            try:
                handler._send(200, _skills(daemon).update_skill(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "skill_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            except RuntimeError as exc:
                handler._send(
                    502, {"error": "repo_unavailable", "detail": str(exc)}
                )
            return True
        match = _SKILL_SYNC_RE.match(clean_path)
        if match:
            try:
                handler._send(200, _skills(daemon).sync_skill(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "skill_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _SKILL_UNINSTALL_RE.match(clean_path)
        if match:
            try:
                handler._send(200, _skills(daemon).uninstall_skill(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "skill_not_found"})
            return True
        return False

    if method == "PUT":
        if clean_path == "/api/skills/sync-settings":
            try:
                handler._send(200, _skills(daemon).update_settings(handler._body()))
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _SKILL_REPO_ITEM_RE.match(clean_path)
        if match:
            try:
                handler._send(
                    200,
                    {
                        "ok": True,
                        "repo": _skills(daemon).update_repo(
                            match.group(1), handler._body()
                        ),
                    },
                )
            except KeyError:
                handler._send(404, {"error": "skill_repo_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _SKILL_BINDINGS_RE.match(clean_path)
        if match:
            skill_id = match.group(1)
            try:
                updates = _binding_updates(handler._body())
                service = _skills(daemon)
                bindings = service.set_bindings(skill_id, updates)
                sync = service.sync_skill(skill_id)
                handler._send(
                    200,
                    {
                        "ok": True,
                        "skill_id": skill_id,
                        "bindings": bindings,
                        "sync": sync,
                        "skill": service.get_skill(skill_id),
                    },
                )
            except KeyError:
                handler._send(404, {"error": "skill_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "DELETE":
        match = _SKILL_REPO_ITEM_RE.match(clean_path)
        if match:
            try:
                handler._send(200, _skills(daemon).delete_repo(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "skill_repo_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _SKILL_ITEM_RE.match(clean_path)
        if match and match.group(1) not in _SKILL_SPECIAL:
            try:
                handler._send(200, _skills(daemon).uninstall_skill(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "skill_not_found"})
            return True
        return False

    return False


__all__ = ["SKILL_APPS", "handle"]
