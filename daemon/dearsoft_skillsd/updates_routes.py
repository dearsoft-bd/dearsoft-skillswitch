"""HTTP dispatch for M6j application update check endpoint."""

from __future__ import annotations

import re
from typing import Any

from .updates import DEFAULT_REPO, CURRENT_VERSION, UpdateService

_CHECK_RE = re.compile(r"^/api/updates/check/?$")


def _updates(daemon: Any) -> UpdateService:
    service = getattr(daemon, "_update_service", None)
    if service is None:
        service = UpdateService(
            current_version=getattr(daemon, "app_version", CURRENT_VERSION),
            repo=getattr(daemon, "update_repo", DEFAULT_REPO),
            fetcher=getattr(daemon, "_update_fetcher", None),
            clock=getattr(daemon, "_update_clock", None),
        )
        try:
            daemon._update_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]
    if method != "GET" or not _CHECK_RE.match(clean_path):
        return False
    if handler._auth() is None:
        return True
    try:
        result = _updates(daemon).check()
    except ValueError as exc:
        handler._send(400, {"error": str(exc)})
        return True
    handler._send(200, result)
    return True


__all__ = ["handle"]
