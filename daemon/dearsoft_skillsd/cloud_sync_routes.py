"""HTTP dispatch for M5c cloud sync (WebDAV/S3 + optional encryption)."""

from __future__ import annotations

from typing import Any

from .cloud_sync import CloudSyncError, CloudSyncService


def _cloud(daemon: Any) -> CloudSyncService:
    service = getattr(daemon, "_cloud_sync_service", None)
    if service is None:
        service = CloudSyncService(
            daemon.store,
            vault=getattr(daemon, "vault", None),
            transport=getattr(daemon, "_cloud_transport", None),
            clock=getattr(daemon, "_cloud_clock", None),
            key_path=getattr(daemon, "_cloud_key_path", None),
            data_tools=getattr(daemon, "_data_tools_service", None),
            timeout=getattr(daemon, "_cloud_timeout", 20.0),
        )
        try:
            daemon._cloud_sync_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]

    if method == "GET":
        if clean_path in ("/api/cloud/sync/config", "/api/cloud/sync/status"):
            if handler._auth() is None:
                return True
            service = _cloud(daemon)
            if clean_path.endswith("/config"):
                handler._send(200, service.get_config())
            else:
                handler._send(200, service.status())
            return True
        return False

    if method == "PUT":
        if clean_path == "/api/cloud/sync/config":
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _cloud(daemon).update_config(handler._body()))
            except CloudSyncError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "POST":
        if clean_path == "/api/cloud/sync/test":
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _cloud(daemon).test_connection())
            except CloudSyncError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if clean_path == "/api/cloud/sync/upload":
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _cloud(daemon).upload())
            except CloudSyncError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if clean_path == "/api/cloud/sync/download":
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _cloud(daemon).download())
            except KeyError:
                handler._send(404, {"error": "remote_not_found"})
            except CloudSyncError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if clean_path == "/api/cloud/sync/restore":
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                if body is not None and not isinstance(body, dict):
                    raise CloudSyncError("request body must be an object")
                dry_run = bool((body or {}).get("dry_run", False))
                handler._send(200, _cloud(daemon).restore(dry_run=dry_run))
            except KeyError:
                handler._send(404, {"error": "remote_not_found"})
            except CloudSyncError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    return False


__all__ = ["handle"]
