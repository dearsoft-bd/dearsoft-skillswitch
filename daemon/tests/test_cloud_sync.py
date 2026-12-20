from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.cloud_sync import (  # noqa: E402
    CloudSyncError,
    CloudSyncService,
    FORMAT_ENCRYPTED,
    FORMAT_PLAIN,
    REMOTE_FILENAME,
    VAULT_S3_ACCESS_KEY,
    VAULT_S3_SECRET_KEY,
    VAULT_WEBDAV_PASSWORD,
)
from dearsoft_skillsd.store import Store  # noqa: E402

import pytest  # noqa: E402


class MemoryVault:
    def __init__(self):
        self.values = {}

    def set_secret(self, ref, value):
        self.values[ref] = value

    def get_secret(self, ref):
        return self.values.get(ref)

    def delete_secret(self, ref):
        self.values.pop(ref, None)


class FakeTransport:
    def __init__(self):
        self.objects = {}
        self.requests = []
        self.options_status = 200
        self.fail_status = None

    def __call__(self, method, url, headers, data, timeout):
        self.requests.append(
            {"method": method, "url": url, "headers": dict(headers or {}), "data": data}
        )
        if method == "OPTIONS":
            return self.options_status, {}, b""
        if self.fail_status is not None and method != "OPTIONS":
            return self.fail_status, {}, b"error"
        if method == "PUT":
            self.objects[url] = bytes(data or b"")
            return 201, {}, b""
        if method == "GET":
            if url in self.objects:
                return 200, {}, self.objects[url]
            return 404, {}, b"not found"
        return 405, {}, b""


def make_store(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    store.upsert_provider(
        {
            "id": "p1",
            "display_name": "Relay Provider",
            "protocol": "openai",
            "tier": "standard",
            "base_url": "https://api.example.com",
        }
    )
    store._conn.execute("CREATE TABLE demo_secrets (id TEXT PRIMARY KEY, api_key TEXT)")
    store._conn.execute("INSERT INTO demo_secrets (id, api_key) VALUES ('d1', 'sk-raw-cloud-secret')")
    store._conn.commit()
    return store


def make_service(tmp_path, transport=None, vault=None, clock=None, key_path=None):
    store = make_store(tmp_path)
    vault = vault if vault is not None else MemoryVault()
    now = clock or [1700000000.0]
    service = CloudSyncService(
        store,
        vault=vault,
        transport=transport or FakeTransport(),
        clock=lambda: now[0],
        key_path=key_path,
    )
    return service, store, vault, now


def test_config_validation_vault_secrets_and_status(tmp_path):
    service, store, vault, _now = make_service(tmp_path)
    config = service.get_config()
    assert config["provider"] == "webdav"
    assert config["enabled"] is False
    assert config["encryption"] is True
    assert config["auto_sync"] is False
    assert config["has_password"] is False
    assert config["remote_file"] == REMOTE_FILENAME

    for bad in (
        {"provider": "ftp"},
        {"enabled": "yes"},
        {"encryption": 1},
        {"url": "ftp://example.com"},
        {"url": "https://user:pass@example.com/dav"},
        {"bucket": "!!!"},
        {"prefix": "../escape"},
        {"region": "bad region!"},
        {"unknown": True},
    ):
        with pytest.raises(CloudSyncError):
            service.update_config(bad)

    updated = service.update_config(
        {
            "provider": "webdav",
            "url": "https://dav.example.com/root/",
            "username": "alice",
            "password": "pw-super-secret",
            "enabled": True,
            "encryption": True,
            "auto_sync": True,
        }
    )
    assert updated["ok"] is True
    assert updated["url"] == "https://dav.example.com/root"
    assert updated["has_password"] is True
    assert updated["auto_sync"] is True
    assert vault.values[VAULT_WEBDAV_PASSWORD] == "pw-super-secret"
    row = store._conn.execute(
        "SELECT value FROM daemon_settings WHERE key='cloud.sync.config'"
    ).fetchone()
    assert "pw-super-secret" not in row["value"]
    assert "alice" in row["value"]

    cleared = service.update_config({"clear_password": True})
    assert cleared["has_password"] is False
    assert VAULT_WEBDAV_PASSWORD not in vault.values

    s3 = service.update_config(
        {
            "provider": "s3",
            "enabled": True,
            "bucket": "bucket-1",
            "endpoint": "http://127.0.0.1:9000/",
            "prefix": "backups/switch",
            "region": "ap-south-1",
            "access_key_id": "AKIA-TEST-KEY",
            "secret_access_key": "S3-SECRET-VALUE",
        }
    )
    assert s3["provider"] == "s3"
    assert s3["bucket"] == "bucket-1"
    assert s3["prefix"] == "backups/switch"
    assert s3["has_access_key_id"] is True
    assert s3["has_secret_access_key"] is True
    assert vault.values[VAULT_S3_ACCESS_KEY] == "AKIA-TEST-KEY"
    assert vault.values[VAULT_S3_SECRET_KEY] == "S3-SECRET-VALUE"
    row = store._conn.execute(
        "SELECT value FROM daemon_settings WHERE key='cloud.sync.config'"
    ).fetchone()
    assert "S3-SECRET-VALUE" not in row["value"]
    assert "AKIA-TEST-KEY" not in row["value"]

    cleared = service.update_config({"clear_s3_keys": True})
    assert cleared["has_access_key_id"] is False
    assert cleared["has_secret_access_key"] is False
    status = service.status()
    assert status["ok"] is True
    assert status["provider"] == "s3"


def test_webdav_encrypted_upload_download_restore_and_plaintext_guard(tmp_path):
    transport = FakeTransport()
    service, store, vault, now = make_service(tmp_path, transport=transport)
    service.update_config(
        {
            "provider": "webdav",
            "url": "https://dav.example.com/root",
            "username": "alice",
            "password": "pw-super-secret",
            "enabled": True,
            "encryption": True,
        }
    )
    uploaded = service.upload()
    assert uploaded["ok"] is True
    assert uploaded["encrypted"] is True
    assert uploaded["format"] == FORMAT_ENCRYPTED
    url = "https://dav.example.com/root/" + REMOTE_FILENAME
    assert url in transport.objects
    remote_raw = transport.objects[url]
    assert b"sk-raw-cloud-secret" not in remote_raw
    assert b"Relay Provider" not in remote_raw
    assert b"dearsoft-sync-plain-v1" not in remote_raw
    envelope = json.loads(remote_raw.decode("utf-8"))
    assert envelope["format"] == FORMAT_ENCRYPTED
    assert "ciphertext" in envelope
    assert envelope["alg"].startswith("AES-256-GCM")
    put_request = [r for r in transport.requests if r["method"] == "PUT"][-1]
    assert put_request["headers"]["Authorization"].startswith("Basic ")
    decoded_auth = base64.b64decode(put_request["headers"]["Authorization"].split(" ", 1)[1]).decode()
    assert decoded_auth == "alice:pw-super-secret"

    key_file = tmp_path / "cloud-sync.key"
    assert key_file.exists()
    assert len(key_file.read_bytes()) == 32
    if os.name != "nt":
        assert (key_file.stat().st_mode & 0o777) == 0o600

    downloaded = service.download()
    assert downloaded["ok"] is True
    assert downloaded["encrypted"] is True
    assert "Relay Provider" in downloaded["sql"]
    assert "CREATE TABLE IF NOT EXISTS demo_secrets" in downloaded["sql"]
    assert "sk-raw-cloud-secret" not in downloaded["sql"]
    assert downloaded["secrets_redacted"] is True

    dry = service.restore(dry_run=True)
    assert dry["ok"] is True
    assert dry["encrypted"] is True
    assert dry["import"]["dry_run"] is True
    applied = service.restore()
    assert applied["ok"] is True
    assert applied["import"]["imported"] is True
    assert applied["import"]["safety_backup"] is not None

    # Tampered ciphertext fails authentication.
    tampered = dict(envelope)
    raw_ct = bytearray(base64.b64decode(tampered["ciphertext"]))
    raw_ct[-1] ^= 0x01
    tampered["ciphertext"] = base64.b64encode(bytes(raw_ct)).decode("ascii")
    transport.objects[url] = json.dumps(tampered).encode("utf-8")
    with pytest.raises(CloudSyncError) as excinfo:
        service.download()
    assert "decrypt_failed" in str(excinfo.value)
    transport.objects[url] = remote_raw

    # Plaintext upload must refuse to overwrite an encrypted remote.
    service.update_config({"encryption": False})
    with pytest.raises(CloudSyncError) as excinfo:
        service.upload()
    assert "remote_is_encrypted" in str(excinfo.value)
    assert transport.objects[url] == remote_raw

    # Missing local key on another device cannot decrypt.
    other_key = tmp_path / "other" / "cloud-sync.key"
    other = CloudSyncService(
        store, vault=vault, transport=transport, clock=lambda: now[0], key_path=other_key
    )
    other.update_config({"encryption": True})
    with pytest.raises(CloudSyncError) as excinfo:
        other.download()
    assert "cloud_sync_key_missing" in str(excinfo.value)

    # Wrong local key fails decryption.
    other_key.parent.mkdir(parents=True, exist_ok=True)
    other_key.write_bytes(b"x" * 32)
    with pytest.raises(CloudSyncError) as excinfo:
        other.download()
    assert "decrypt_failed" in str(excinfo.value)


def test_plaintext_upload_roundtrip_then_encrypted_replaces_it(tmp_path):
    transport = FakeTransport()
    service, store, vault, now = make_service(tmp_path, transport=transport)
    service.update_config(
        {
            "provider": "webdav",
            "url": "https://dav.example.com/root",
            "enabled": True,
            "encryption": False,
        }
    )
    uploaded = service.upload()
    assert uploaded["encrypted"] is False
    assert uploaded["format"] == FORMAT_PLAIN
    url = "https://dav.example.com/root/" + REMOTE_FILENAME
    envelope = json.loads(transport.objects[url].decode("utf-8"))
    assert envelope["format"] == FORMAT_PLAIN
    assert "Relay Provider" in envelope["payload"]["sql"]
    downloaded = service.download()
    assert downloaded["encrypted"] is False
    assert "Relay Provider" in downloaded["sql"]

    service.update_config({"encryption": True})
    encrypted = service.upload()
    assert encrypted["encrypted"] is True
    downloaded = service.download()
    assert downloaded["encrypted"] is True
    assert "Relay Provider" in downloaded["sql"]


def test_s3_signing_endpoint_and_failure_modes(tmp_path):
    transport = FakeTransport()
    service, store, vault, now = make_service(tmp_path, transport=transport)
    service.update_config(
        {
            "provider": "s3",
            "enabled": True,
            "bucket": "bucket-1",
            "endpoint": "http://127.0.0.1:9000/",
            "prefix": "backups/switch",
            "region": "ap-south-1",
            "access_key_id": "AKIA-TEST-KEY",
            "secret_access_key": "S3-SECRET-VALUE",
            "encryption": True,
        }
    )
    uploaded = service.upload()
    assert uploaded["ok"] is True
    expected_url = "http://127.0.0.1:9000/bucket-1/backups/switch/" + REMOTE_FILENAME
    assert expected_url in transport.objects
    put_request = [r for r in transport.requests if r["method"] == "PUT"][-1]
    assert put_request["url"] == expected_url
    headers = put_request["headers"]
    assert headers["Authorization"].startswith(
        "AWS4-HMAC-SHA256 Credential=AKIA-TEST-KEY/"
    )
    assert "SignedHeaders=host;x-amz-content-sha256;x-amz-date" in headers["Authorization"]
    assert headers["x-amz-content-sha256"] == hashlib.sha256(put_request["data"]).hexdigest()
    assert len(headers["x-amz-date"]) == 16 and headers["x-amz-date"].endswith("Z")

    downloaded = service.download()
    assert downloaded["encrypted"] is True
    assert "Relay Provider" in downloaded["sql"]
    assert service.restore(dry_run=True)["import"]["dry_run"] is True

    svc2 = CloudSyncService(store, vault=vault, transport=transport, clock=lambda: now[0])
    svc2.update_config({"endpoint": "", "region": "ap-south-1"})
    url = svc2._s3_url(svc2.get_config())
    assert url == "https://bucket-1.s3.ap-south-1.amazonaws.com/backups/switch/" + REMOTE_FILENAME
    svc2.update_config({"region": "us-east-1"})
    assert svc2._s3_url(svc2.get_config()).startswith(
        "https://bucket-1.s3.amazonaws.com/"
    )

    test = service.test_connection()
    assert test["ok"] is True
    assert test["reachable"] is True

    transport.fail_status = 500
    with pytest.raises(CloudSyncError) as excinfo:
        service.upload()
    assert "cloud_http_500" in str(excinfo.value)
    transport.fail_status = None

    transport.objects.clear()
    with pytest.raises(KeyError):
        service.download()
    service.update_config({"enabled": False})
    with pytest.raises(CloudSyncError) as excinfo:
        service.upload()
    assert "cloud_sync_disabled" in str(excinfo.value)
    service.update_config({"enabled": True, "bucket": ""})
    with pytest.raises(CloudSyncError) as excinfo:
        service.download()
    assert "bucket_required" in str(excinfo.value)


def test_default_http_transport_against_local_webdav_server(tmp_path):
    objects = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_OPTIONS(self):
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_PUT(self):
            length = int(self.headers.get("Content-Length") or "0")
            objects[self.path] = self.rfile.read(length)
            self.send_response(201)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            body = objects.get(self.path)
            if body is None:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        store = make_store(tmp_path)
        vault = MemoryVault()
        service = CloudSyncService(
            store,
            vault=vault,
            clock=lambda: 1700000000.0,
            timeout=5.0,
        )
        service.update_config(
            {
                "provider": "webdav",
                "url": f"http://127.0.0.1:{port}/dav",
                "enabled": True,
                "encryption": True,
            }
        )
        test = service.test_connection()
        assert test["ok"] is True
        uploaded = service.upload()
        assert uploaded["encrypted"] is True
        assert "/dav/" + REMOTE_FILENAME in objects
        downloaded = service.download()
        assert downloaded["encrypted"] is True
        assert "Relay Provider" in downloaded["sql"]
    finally:
        server.shutdown()
        server.server_close()
