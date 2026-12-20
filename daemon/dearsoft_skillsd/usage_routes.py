"""HTTP dispatch for M4a usage analytics endpoints."""

from __future__ import annotations

from typing import Any, Dict
from urllib.parse import parse_qs, urlsplit

from .usage import UsageService

_FILTER_KEYS = ("app", "card", "model", "provider", "source", "status")


def _usage(daemon: Any) -> UsageService:
    service = getattr(daemon, "_usage_service", None)
    if service is None:
        service = UsageService(
            daemon.store,
            clock=getattr(daemon, "_usage_clock", None),
            home=getattr(daemon, "home", None),
        )
        try:
            daemon._usage_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def _first(query: Dict[str, Any], key: str) -> str:
    values = query.get(key)
    if not values:
        return ""
    return str(values[0])


def _filters(query: Dict[str, Any]) -> Dict[str, str]:
    filters: Dict[str, str] = {}
    for key in _FILTER_KEYS:
        value = _first(query, key)
        if value:
            filters[key] = value
    return filters


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]
    parsed = urlsplit(path)
    query = parse_qs(parsed.query)

    if method == "GET":
        if not clean_path.startswith("/api/usage"):
            return False
        if handler._auth() is None:
            return True
        range_name = _first(query, "range") or None
        start = _first(query, "start") or None
        end = _first(query, "end") or None
        filters = _filters(query)
        service = _usage(daemon)
        try:
            if clean_path == "/api/usage/summary":
                result = service.summary(
                    range_name=range_name, start=start, end=end, filters=filters
                )
            elif clean_path == "/api/usage/trends":
                result = service.trends(
                    range_name=range_name, start=start, end=end, filters=filters
                )
            elif clean_path == "/api/usage/heatmap":
                result = service.heatmap(
                    range_name=range_name, start=start, end=end, filters=filters
                )
            elif clean_path == "/api/usage/logs":
                result = service.logs(
                    range_name=range_name,
                    start=start,
                    end=end,
                    filters=filters,
                    limit=_first(query, "limit") or 100,
                    offset=_first(query, "offset") or 0,
                )
            elif clean_path == "/api/usage/providers":
                result = service.providers(
                    range_name=range_name, start=start, end=end, filters=filters
                )
            elif clean_path == "/api/usage/models":
                result = service.models(
                    range_name=range_name, start=start, end=end, filters=filters
                )
            elif clean_path == "/api/usage/filters":
                result = service.filters()
            else:
                return False
        except ValueError as exc:
            handler._send(400, {"error": str(exc)})
            return True
        handler._send(200, result)
        return True

    if method == "POST":
        if clean_path == "/api/usage/sync":
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                if body is None:
                    body = {}
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                result = _usage(daemon).sync(body.get("app_id"))
                handler._send(200, result)
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    return False


__all__ = ["handle"]
