"""Cloud sync backend (M5c): WebDAV and S3-compatible upload/download.

Metadata lives in daemon_settings; remote credentials live only in the vault
(``cloud-sync/webdav_password``, ``cloud-sync/s3_access_key_id``,
``cloud-sync/s3_secret_access_key``). Optional on-device AES-256-GCM (or the
stdlib authenticated fallback) encrypts the sync payload with a local key file
that is never uploaded. Plaintext uploads refuse to overwrite an encrypted
remote object. Sync payloads carry configuration SQL with secrets redacted via
DataToolsService.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from .auth_vault import Crypto
from .data_tools import DataToolsError, DataToolsService

SETTING_CONFIG = "cloud.sync.config"
VAULT_WEBDAV_PASSWORD = "cloud-sync/webdav_password"
VAULT_S3_ACCESS_KEY = "cloud-sync/s3_access_key_id"
VAULT_S3_SECRET_KEY = "cloud-sync/s3_secret_access_key"
REMOTE_FILENAME = "dearsoft-skillswitch-sync.json"
FORMAT_PLAIN = "dearsoft-sync-plain-v1"
FORMAT_ENCRYPTED = "dearsoft-sync-enc-v1"
MAX_REMOTE_BYTES = 20 * 1024 * 1024
PREFIX_RE = re.compile(r"^[A-Za-z0-9._/-]{0,300}$")
BUCKET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,62}$")


class CloudSyncError(ValueError):
    pass


def _parse_envelope(raw: bytes) -> Dict[str, Any]:
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise CloudSyncError("remote_payload_invalid") from exc
    if not isinstance(parsed, dict) or parsed.get("format") not in (
        FORMAT_PLAIN,
        FORMAT_ENCRYPTED,
    ):
        raise CloudSyncError("remote_payload_invalid")
    return parsed


class CloudSyncService:
    def __init__(
        self,
        store: Any,
        vault: Any = None,
        *,
        transport: Optional[Callable[..., Tuple[int, Dict[str, str], bytes]]] = None,
        clock: Any = None,
        key_path: Optional[Path] = None,
        data_tools: Optional[DataToolsService] = None,
        timeout: float = 20.0,
    ) -> None:
        self.store = store
        self.vault = vault
        self.transport = transport or self._default_transport
        self.clock = clock or time.time
        self.timeout = float(timeout)
        db_path = getattr(store, "db_path", None)
        if key_path is None and db_path is not None:
            key_path = Path(db_path).parent / "cloud-sync.key"
        self.key_path = Path(key_path) if key_path is not None else None
        self.data_tools = data_tools or DataToolsService(store, clock=clock)

    def _now(self) -> float:
        try:
            return float(self.clock())
        except Exception:  # noqa: BLE001
            return time.time()

    # -- settings / vault ------------------------------------------------

    def _get_raw_config(self) -> Dict[str, Any]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT value FROM daemon_settings WHERE key=?", (SETTING_CONFIG,)
            ).fetchone()
        if row is None:
            return {}
        try:
            value = json.loads(row["value"] or "{}")
        except (TypeError, ValueError):
            value = {}
        return value if isinstance(value, dict) else {}

    def _set_raw_config(self, config: Dict[str, Any]) -> None:
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO daemon_settings (key, value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (SETTING_CONFIG, json.dumps(config, ensure_ascii=False, separators=(",", ":"))),
            )
            self.store._conn.commit()

    def _has_secret(self, ref: str) -> bool:
        if self.vault is None:
            return False
        try:
            return bool(self.vault.get_secret(ref))
        except Exception:  # noqa: BLE001
            return False

    def _set_secret(self, ref: str, value: str) -> None:
        if self.vault is None:
            raise CloudSyncError("vault_unavailable")
        self.vault.set_secret(ref, value)

    def _get_secret(self, ref: str) -> str:
        if self.vault is None:
            return ""
        try:
            return self.vault.get_secret(ref) or ""
        except Exception:  # noqa: BLE001
            return ""

    def get_config(self) -> Dict[str, Any]:
        raw = self._get_raw_config()
        return {
            "provider": raw.get("provider") or "webdav",
            "enabled": bool(raw.get("enabled", False)),
            "encryption": bool(raw.get("encryption", True)),
            "auto_sync": bool(raw.get("auto_sync", False)),
            "url": raw.get("url") or "",
            "username": raw.get("username") or "",
            "endpoint": raw.get("endpoint") or "",
            "bucket": raw.get("bucket") or "",
            "prefix": raw.get("prefix") or "",
            "region": raw.get("region") or "us-east-1",
            "has_password": self._has_secret(VAULT_WEBDAV_PASSWORD),
            "has_access_key_id": self._has_secret(VAULT_S3_ACCESS_KEY),
            "has_secret_access_key": self._has_secret(VAULT_S3_SECRET_KEY),
            "remote_file": REMOTE_FILENAME,
            "last_sync_at": raw.get("last_sync_at"),
            "last_result": raw.get("last_result"),
        }

    def update_config(self, payload: Any) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise CloudSyncError("config payload must be an object")
        allowed = {
            "provider", "enabled", "encryption", "auto_sync", "url", "username",
            "password", "endpoint", "bucket", "prefix", "region",
            "access_key_id", "secret_access_key", "clear_password",
            "clear_s3_keys",
        }
        unknown = set(payload) - allowed
        if unknown:
            raise CloudSyncError(f"unknown cloud sync fields: {', '.join(sorted(unknown))}")
        raw = self._get_raw_config()
        provider = payload.get("provider", raw.get("provider") or "webdav")
        if provider not in ("webdav", "s3"):
            raise CloudSyncError("provider must be webdav or s3")
        merged = {
            "provider": provider,
            "enabled": bool(raw.get("enabled", False)),
            "encryption": bool(raw.get("encryption", True)),
            "auto_sync": bool(raw.get("auto_sync", False)),
            "url": raw.get("url") or "",
            "username": raw.get("username") or "",
            "endpoint": raw.get("endpoint") or "",
            "bucket": raw.get("bucket") or "",
            "prefix": raw.get("prefix") or "",
            "region": raw.get("region") or "us-east-1",
            "last_sync_at": raw.get("last_sync_at"),
            "last_result": raw.get("last_result"),
        }
        for field in ("enabled", "encryption", "auto_sync"):
            if field in payload:
                if not isinstance(payload[field], bool):
                    raise CloudSyncError(f"{field} must be a boolean")
                merged[field] = payload[field]
        url = payload.get("url", merged["url"])
        if not isinstance(url, str) or len(url) > 2000:
            raise CloudSyncError("url must be a string up to 2000 characters")
        url = url.strip().rstrip("/")
        if url:
            parsed = urllib.parse.urlsplit(url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                raise CloudSyncError("url must be an http(s) URL")
            if parsed.username or parsed.password:
                raise CloudSyncError("url must not include credentials")
        merged["url"] = url
        endpoint = payload.get("endpoint", merged["endpoint"])
        if not isinstance(endpoint, str) or len(endpoint) > 2000:
            raise CloudSyncError("endpoint must be a string up to 2000 characters")
        endpoint = endpoint.strip().rstrip("/")
        if endpoint:
            parsed = urllib.parse.urlsplit(endpoint)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                raise CloudSyncError("endpoint must be an http(s) URL")
            if parsed.username or parsed.password:
                raise CloudSyncError("endpoint must not include credentials")
        merged["endpoint"] = endpoint
        username = payload.get("username", merged["username"])
        if not isinstance(username, str) or len(username) > 200:
            raise CloudSyncError("username must be a string up to 200 characters")
        merged["username"] = username.strip()
        bucket = payload.get("bucket", merged["bucket"])
        if bucket is None:
            bucket = ""
        if not isinstance(bucket, str):
            raise CloudSyncError("bucket must be a string")
        bucket = bucket.strip()
        if bucket and not BUCKET_RE.match(bucket):
            raise CloudSyncError("bucket is invalid")
        merged["bucket"] = bucket
        prefix = payload.get("prefix", merged["prefix"])
        if prefix is None:
            prefix = ""
        if not isinstance(prefix, str) or not PREFIX_RE.match(prefix.strip()) or ".." in prefix:
            raise CloudSyncError("prefix is invalid")
        prefix = prefix.strip().strip("/")
        merged["prefix"] = prefix
        region = payload.get("region", merged["region"])
        if not isinstance(region, str) or not re.match(r"^[A-Za-z0-9-]{1,40}$", region.strip() or "x"):
            raise CloudSyncError("region is invalid")
        merged["region"] = region.strip() or "us-east-1"
        for field, ref in (
            ("password", VAULT_WEBDAV_PASSWORD),
        ):
            if field in payload and payload[field] is not None and payload[field] != "":
                if not isinstance(payload[field], str) or len(payload[field]) > 4096:
                    raise CloudSyncError(f"{field} must be a string")
                self._set_secret(ref, payload[field])
        if "clear_password" in payload and payload["clear_password"]:
            if self.vault is not None:
                try:
                    self.vault.delete_secret(VAULT_WEBDAV_PASSWORD)
                except Exception:  # noqa: BLE001
                    pass
        if "access_key_id" in payload and payload["access_key_id"] not in (None, ""):
            if not isinstance(payload["access_key_id"], str) or len(payload["access_key_id"]) > 512:
                raise CloudSyncError("access_key_id must be a string")
            self._set_secret(VAULT_S3_ACCESS_KEY, payload["access_key_id"])
        if "secret_access_key" in payload and payload["secret_access_key"] not in (None, ""):
            if not isinstance(payload["secret_access_key"], str) or len(payload["secret_access_key"]) > 1024:
                raise CloudSyncError("secret_access_key must be a string")
            self._set_secret(VAULT_S3_SECRET_KEY, payload["secret_access_key"])
        if payload.get("clear_s3_keys"):
            if self.vault is not None:
                for ref in (VAULT_S3_ACCESS_KEY, VAULT_S3_SECRET_KEY):
                    try:
                        self.vault.delete_secret(ref)
                    except Exception:  # noqa: BLE001
                        pass
        self._set_raw_config(merged)
        return {"ok": True, **self.get_config()}

    def status(self) -> Dict[str, Any]:
        return {"ok": True, **self.get_config()}

    # -- remote request building ----------------------------------------

    def _object_key(self, config: Dict[str, Any]) -> str:
        prefix = (config.get("prefix") or "").strip("/")
        return f"{prefix}/{REMOTE_FILENAME}" if prefix else REMOTE_FILENAME

    def _webdav_url(self, config: Dict[str, Any]) -> str:
        base = config.get("url") or ""
        if not base:
            raise CloudSyncError("webdav_url_required")
        return base + "/" + urllib.parse.quote(REMOTE_FILENAME)

    def _s3_url(self, config: Dict[str, Any]) -> str:
        bucket = config.get("bucket") or ""
        if not bucket:
            raise CloudSyncError("bucket_required")
        key = self._object_key(config)
        endpoint = config.get("endpoint") or ""
        if endpoint:
            return endpoint + "/" + urllib.parse.quote(bucket) + "/" + urllib.parse.quote(key, safe="/")
        region = config.get("region") or "us-east-1"
        host = (
            f"{bucket}.s3.{region}.amazonaws.com"
            if region != "us-east-1"
            else f"{bucket}.s3.amazonaws.com"
        )
        return f"https://{host}/" + urllib.parse.quote(key, safe="/")

    def _sign_s3(
        self,
        method: str,
        url: str,
        headers: Dict[str, str],
        body: bytes,
        access_key: str,
        secret_key: str,
        region: str,
    ) -> Dict[str, str]:
        parsed = urllib.parse.urlsplit(url)
        now = time.gmtime(self._now())
        amz_date = time.strftime("%Y%m%dT%H%M%SZ", now)
        date_stamp = time.strftime("%Y%m%d", now)
        payload_hash = hashlib.sha256(body or b"").hexdigest()
        host = parsed.netloc
        canonical_uri = urllib.parse.quote(urllib.parse.unquote(parsed.path or "/"), safe="/~")
        signed = {
            "host": host,
            "x-amz-content-sha256": payload_hash,
            "x-amz-date": amz_date,
        }
        canonical_headers = "".join(
            f"{key}:{signed[key].strip()}\n" for key in sorted(signed)
        )
        signed_headers = ";".join(sorted(signed))
        canonical_request = "\n".join(
            [
                method.upper(),
                canonical_uri,
                parsed.query or "",
                canonical_headers,
                signed_headers,
                payload_hash,
            ]
        )
        scope = f"{date_stamp}/{region}/s3/aws4_request"
        string_to_sign = "\n".join(
            [
                "AWS4-HMAC-SHA256",
                amz_date,
                scope,
                hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
            ]
        )

        def _sign(key: bytes, msg: str) -> bytes:
            return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

        k_date = _sign(("AWS4" + secret_key).encode("utf-8"), date_stamp)
        k_region = _sign(k_date, region)
        k_service = _sign(k_region, "s3")
        k_signing = _sign(k_service, "aws4_request")
        signature = hmac.new(k_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
        result = dict(headers or {})
        result.update(signed)
        result["Authorization"] = (
            f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, "
            f"SignedHeaders={signed_headers}, Signature={signature}"
        )
        return result

    def _request_for(
        self, config: Dict[str, Any], method: str, body: bytes = b""
    ) -> Tuple[str, Dict[str, str], bytes]:
        provider = config.get("provider") or "webdav"
        if provider == "webdav":
            url = self._webdav_url(config)
            headers = {"User-Agent": "dearsoft-skillswitch/1.0"}
            if method == "PUT":
                headers["Content-Type"] = "application/json"
            password = self._get_secret(VAULT_WEBDAV_PASSWORD)
            if config.get("username"):
                token = base64.b64encode(
                    f"{config['username']}:{password}".encode("utf-8")
                ).decode("ascii")
                headers["Authorization"] = f"Basic {token}"
            return url, headers, body
        if provider == "s3":
            url = self._s3_url(config)
            headers = {"User-Agent": "dearsoft-skillswitch/1.0"}
            if method == "PUT":
                headers["Content-Type"] = "application/json"
            access_key = self._get_secret(VAULT_S3_ACCESS_KEY)
            secret_key = self._get_secret(VAULT_S3_SECRET_KEY)
            if access_key and secret_key:
                headers = self._sign_s3(
                    method,
                    url,
                    headers,
                    body,
                    access_key,
                    secret_key,
                    config.get("region") or "us-east-1",
                )
            return url, headers, body
        raise CloudSyncError("unsupported_provider")

    def _require_ready(self) -> Dict[str, Any]:
        config = self.get_config()
        if not config.get("enabled"):
            raise CloudSyncError("cloud_sync_disabled")
        if config.get("provider") == "webdav" and not config.get("url"):
            raise CloudSyncError("webdav_url_required")
        if config.get("provider") == "s3" and not config.get("bucket"):
            raise CloudSyncError("bucket_required")
        return config

    def _remote_call(
        self, config: Dict[str, Any], method: str, body: bytes = b""
    ) -> Tuple[int, Dict[str, str], bytes]:
        url, headers, payload = self._request_for(config, method, body)
        try:
            status, response_headers, response_body = self.transport(
                method, url, headers, payload if body else None, self.timeout
            )
        except CloudSyncError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise CloudSyncError(f"cloud_request_failed: {exc}") from exc
        return int(status), dict(response_headers or {}), response_body or b""

    # -- encryption key --------------------------------------------------

    def _local_key(self, create: bool) -> Optional[bytes]:
        if self.key_path is None:
            return None
        if self.key_path.exists():
            raw = self.key_path.read_bytes()
            if len(raw) == 32:
                return raw
            raise CloudSyncError("cloud_sync_key_invalid")
        if not create:
            return None
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(str(self.key_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(secrets.token_bytes(32))
        except FileExistsError:
            return self._local_key(False)
        try:
            os.chmod(self.key_path, 0o600)
        except OSError:
            pass
        return self._local_key(False)

    # -- upload / download ----------------------------------------------

    def _build_payload(self) -> bytes:
        exported = self.data_tools.export_sql()
        document = {
            "format": "dearsoft-sync-payload-v1",
            "created_at": self._now(),
            "secrets_redacted": True,
            "sql": exported["sql"],
        }
        return json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    def _record_result(self, result: Dict[str, Any]) -> None:
        raw = self._get_raw_config()
        raw["last_sync_at"] = self._now()
        raw["last_result"] = result
        self._set_raw_config(raw)

    def upload(self) -> Dict[str, Any]:
        config = self._require_ready()
        payload_bytes = self._build_payload()
        encrypted = bool(config.get("encryption", True))
        if encrypted:
            key = self._local_key(create=True)
            if key is None:
                raise CloudSyncError("cloud_sync_key_unavailable")
            blob = Crypto.encrypt(key, payload_bytes)
            envelope = {
                "format": FORMAT_ENCRYPTED,
                "alg": "AES-256-GCM",
                "ciphertext": base64.b64encode(blob).decode("ascii"),
                "created_at": self._now(),
            }
        else:
            # Never overwrite an encrypted remote object with plaintext.
            status, _headers, remote_body = self._remote_call(config, "GET")
            if 200 <= status < 300:
                try:
                    remote_env = _parse_envelope(remote_body)
                except CloudSyncError:
                    remote_env = None
                if remote_env and remote_env.get("format") == FORMAT_ENCRYPTED:
                    raise CloudSyncError("remote_is_encrypted")
            elif status not in (404, 403):
                if status >= 400 and status not in (404,):
                    raise CloudSyncError(f"cloud_http_{status}")
            envelope = {
                "format": FORMAT_PLAIN,
                "created_at": self._now(),
                "payload": json.loads(payload_bytes.decode("utf-8")),
            }
        body = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        status, _headers, _body = self._remote_call(config, "PUT", body)
        if status < 200 or status >= 300:
            raise CloudSyncError(f"cloud_http_{status}")
        result = {
            "ok": True,
            "encrypted": encrypted,
            "bytes": len(body),
            "remote_file": REMOTE_FILENAME,
            "format": envelope["format"],
            "uploaded_at": self._now(),
            "secrets_redacted": True,
        }
        self._record_result(
            {"action": "upload", "ok": True, "encrypted": encrypted, "bytes": len(body), "at": self._now()}
        )
        return result

    def download(self) -> Dict[str, Any]:
        config = self._require_ready()
        status, _headers, body = self._remote_call(config, "GET")
        if status == 404:
            raise KeyError("remote_not_found")
        if status < 200 or status >= 300:
            raise CloudSyncError(f"cloud_http_{status}")
        if len(body) > MAX_REMOTE_BYTES:
            raise CloudSyncError("remote_payload_too_large")
        envelope = _parse_envelope(body)
        encrypted = envelope["format"] == FORMAT_ENCRYPTED
        if encrypted:
            key = self._local_key(create=False)
            if key is None:
                raise CloudSyncError("cloud_sync_key_missing")
            try:
                blob = base64.b64decode(envelope.get("ciphertext") or "", validate=True)
                plain = Crypto.decrypt(key, blob)
                document = json.loads(plain.decode("utf-8"))
            except Exception as exc:  # noqa: BLE001
                raise CloudSyncError("cloud_sync_decrypt_failed") from exc
        else:
            document = envelope.get("payload")
        if (
            not isinstance(document, dict)
            or document.get("format") != "dearsoft-sync-payload-v1"
            or not isinstance(document.get("sql"), str)
        ):
            raise CloudSyncError("remote_payload_invalid")
        result = {
            "ok": True,
            "encrypted": encrypted,
            "created_at": document.get("created_at"),
            "secrets_redacted": bool(document.get("secrets_redacted", True)),
            "sql": document["sql"],
            "remote_file": REMOTE_FILENAME,
        }
        self._record_result(
            {"action": "download", "ok": True, "encrypted": encrypted, "at": self._now()}
        )
        return result

    def restore(self, *, dry_run: bool = False) -> Dict[str, Any]:
        downloaded = self.download()
        try:
            imported = self.data_tools.import_sql(downloaded["sql"], dry_run=dry_run)
        except DataToolsError as exc:
            raise CloudSyncError(f"cloud_restore_failed: {exc}") from exc
        return {
            "ok": True,
            "encrypted": downloaded["encrypted"],
            "remote_file": downloaded["remote_file"],
            "import": imported,
        }

    def test_connection(self) -> Dict[str, Any]:
        config = self.get_config()
        provider = config.get("provider") or "webdav"
        if provider == "webdav":
            if not config.get("url"):
                raise CloudSyncError("webdav_url_required")
            url = config["url"] + "/"
            headers = {"User-Agent": "dearsoft-skillswitch/1.0"}
            password = self._get_secret(VAULT_WEBDAV_PASSWORD)
            if config.get("username"):
                token = base64.b64encode(
                    f"{config['username']}:{password}".encode("utf-8")
                ).decode("ascii")
                headers["Authorization"] = f"Basic {token}"
            try:
                status, _h, _b = self.transport("OPTIONS", url, headers, None, self.timeout)
            except Exception as exc:  # noqa: BLE001
                raise CloudSyncError(f"cloud_request_failed: {exc}") from exc
        else:
            if not config.get("bucket"):
                raise CloudSyncError("bucket_required")
            # Perform a lightweight signed GET; 404/403 means endpoint reachable.
            try:
                status, _h, _b = self._remote_call(config, "GET")
            except CloudSyncError as exc:
                if str(exc).startswith("cloud_request_failed"):
                    raise
                raise
        reachable = 200 <= int(status) < 500
        return {
            "ok": reachable,
            "reachable": reachable,
            "http_status": int(status),
            "provider": provider,
            "message": "Connection reachable." if reachable else f"HTTP {int(status)}",
        }

    # -- default HTTP transport -----------------------------------------

    @staticmethod
    def _default_transport(
        method: str,
        url: str,
        headers: Dict[str, str],
        data: Optional[bytes],
        timeout: float,
    ) -> Tuple[int, Dict[str, str], bytes]:
        if not (url.startswith("http://") or url.startswith("https://")):
            raise CloudSyncError("invalid_remote_url")
        request = urllib.request.Request(
            url, data=data, headers=headers or {}, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return (
                    int(response.status),
                    dict(response.headers.items()),
                    response.read(MAX_REMOTE_BYTES),
                )
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read(MAX_REMOTE_BYTES)
            except Exception:  # noqa: BLE001
                body = b""
            return int(exc.code), dict(exc.headers.items() if exc.headers else {}), body
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise CloudSyncError(f"cloud_request_failed: {exc}") from exc


__all__ = [
    "CloudSyncError",
    "CloudSyncService",
    "FORMAT_PLAIN",
    "FORMAT_ENCRYPTED",
    "REMOTE_FILENAME",
]
