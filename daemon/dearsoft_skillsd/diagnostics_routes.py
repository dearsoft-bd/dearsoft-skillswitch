"""HTTP dispatch for M6e network / IP diagnostics endpoints."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .diagnostics import DiagnosticsService

_NETWORK_RE = re.compile(r"^/api/diagnostics/network/?$")


def _diagnostics(daemon: Any) -> DiagnosticsService:
    service = getattr(daemon, "_diagnostics_service", None)
    if service is None:
        service = DiagnosticsService(
            env=getattr(daemon, "env", None),
            platform=getattr(daemon, "platform", None),
            external_fetcher=getattr(daemon, "_diagnostics_external_fetcher", None),
            port_probe=getattr(daemon, "_diagnostics_port_probe", None),
            addresses_provider=getattr(daemon, "_diagnostics_addresses_provider", None),
            hostname_provider=getattr(daemon, "_diagnostics_hostname_provider", None),
            clock=getattr(daemon, "_diagnostics_clock", None),
        )
        try:
            daemon._diagnostics_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]
    if method != "GET" or not _NETWORK_RE.match(clean_path):
        return False
    if handler._auth() is None:
        return True
    query = parse_qs(urlsplit(path).query)
    external = str((query.get("external") or [""])[0]).lower() in ("1", "true", "yes")
    try:
        result = _diagnostics(daemon).network(external=external)
    except ValueError as exc:
        handler._send(400, {"error": str(exc)})
        return True
    handler._send(200, result)
    return True


__all__ = ["handle"]
