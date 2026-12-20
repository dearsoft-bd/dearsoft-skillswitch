"""HTTP dispatch for M4c quota query endpoints."""

from __future__ import annotations

import re
from typing import Any

from .quota import QuotaService, template_catalog

_QUOTA_CONFIG_RE = re.compile(r"^/api/quota/([^/]+)/config/?$")
_QUOTA_TEST_RE = re.compile(r"^/api/quota/([^/]+)/test/?$")
_QUOTA_REFRESH_RE = re.compile(r"^/api/quota/([^/]+)/refresh/?$")


def _quota(daemon: Any) -> QuotaService:
    service = getattr(daemon, "_quota_service", None)
    if service is None:
        service = QuotaService(
            daemon.store,
            vault=getattr(daemon, "vault", None),
            clock=getattr(daemon, "_quota_clock", None),
            runner=getattr(daemon, "_quota_runner", None),
            requester=getattr(daemon, "_quota_requester", None),
        )
        try:
            daemon._quota_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]

    if method == "GET":
        if clean_path == "/api/quota/templates":
            if handler._auth() is None:
                return True
            handler._send(200, {"templates": template_catalog()})
            return True
        if clean_path == "/api/quota/configs":
            if handler._auth() is None:
                return True
            handler._send(200, {"configs": _quota(daemon).list_configs()})
            return True
        match = _QUOTA_CONFIG_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _quota(daemon).get_config(match.group(1)))
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "PUT":
        match = _QUOTA_CONFIG_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                config = _quota(daemon).update_config(match.group(1), body)
                handler._send(200, {"ok": True, "config": config})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "DELETE":
        match = _QUOTA_CONFIG_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                result = _quota(daemon).delete_config(match.group(1))
                handler._send(200, result)
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "POST":
        match = _QUOTA_TEST_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                if body is None:
                    body = {}
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                result = _quota(daemon).test_config(
                    match.group(1), body if body else None
                )
                handler._send(200, result)
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _QUOTA_REFRESH_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                result = _quota(daemon).refresh_config(match.group(1))
                handler._send(200, result)
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    return False


__all__ = ["handle"]
