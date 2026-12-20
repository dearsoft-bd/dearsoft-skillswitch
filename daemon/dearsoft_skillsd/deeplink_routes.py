"""HTTP dispatch for M5a deep-link preview endpoints."""

from __future__ import annotations

from typing import Any

from .deeplink import DeepLinkError, DeepLinkService


def _service(daemon: Any) -> DeepLinkService:
    service = getattr(daemon, "_deeplink_service", None)
    if service is None:
        service = DeepLinkService()
        try:
            daemon._deeplink_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]

    if method == "GET":
        if clean_path == "/api/deeplinks/info":
            if handler._auth() is None:
                return True
            handler._send(200, _service(daemon).info())
            return True
        return False

    if method == "POST":
        if clean_path == "/api/deeplinks/preview":
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise DeepLinkError("request body must be an object")
                url = body.get("url")
                handler._send(200, _service(daemon).parse(url))
            except DeepLinkError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    return False


__all__ = ["handle"]
