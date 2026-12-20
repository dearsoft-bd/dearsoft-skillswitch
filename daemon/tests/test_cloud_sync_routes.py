from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.cloud_sync_routes import handle  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402


class FakeHandler:
    def __init__(self, body=None, authed=True):
        self.body = body if body is not None else {}
        self.authed = authed
        self.sent = []

    def _auth(self):
        if not self.authed:
            self._send(401, {"error": "missing_bearer"})
            return None
        return "sess_test"

    def _body(self):
        return self.body

    def _send(self, code, payload):
        self.sent.append((code, payload))

    @property
    def last(self):
        return self.sent[-1]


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

    def __call__(self, method, url, headers, data, timeout):
        if method == "OPTIONS":
            return 200, {}, b""
        if method == "PUT":
            self.objects[url] = bytes(data or b"")
            return 201, {}, b""
        if method == "GET":
            if url in self.objects:
                return 200, {}, self.objects[url]
            return 404, {}, b""
        return 405, {}, b""


class FakeDaemon:
    def __init__(self, store, transport):
        self.store = store
        self.vault = MemoryVault()
        self._cloud_transport = transport
        self._cloud_clock = lambda: 1700000000.0


def call(daemon, method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(daemon, handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def make_daemon(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    store.upsert_provider(
        {
            "id": "p1",
            "display_name": "Relay",
            "protocol": "openai",
            "tier": "standard",
            "base_url": "https://api.example.com",
        }
    )
    return FakeDaemon(store, FakeTransport())


def test_cloud_sync_routes_config_status_and_auth(tmp_path):
    daemon = make_daemon(tmp_path)
    assert call(daemon, "GET", "/api/cloud/sync/config", authed=False) == (
        401,
        {"error": "missing_bearer"},
    )
    code, config = call(daemon, "GET", "/api/cloud/sync/config")
    assert code == 200
    assert config["provider"] == "webdav"
    assert config["has_password"] is False
    assert config["encryption"] is True

    code, updated = call(
        daemon,
        "PUT",
        "/api/cloud/sync/config",
        {
            "provider": "webdav",
            "url": "https://dav.example.com/root",
            "username": "alice",
            "password": "pw-secret",
            "enabled": True,
            "encryption": True,
        },
    )
    assert code == 200
    assert updated["ok"] is True
    assert updated["has_password"] is True
    assert "pw-secret" not in json.dumps(updated)
    assert daemon.vault.values["cloud-sync/webdav_password"] == "pw-secret"

    code, status = call(daemon, "GET", "/api/cloud/sync/status")
    assert code == 200
    assert status["enabled"] is True
    assert status["provider"] == "webdav"

    assert call(daemon, "PUT", "/api/cloud/sync/config", {"provider": "ftp"})[0] == 400
    assert call(daemon, "PUT", "/api/cloud/sync/config", ["bad"])[0] == 400


def test_cloud_sync_routes_test_upload_download_restore_and_errors(tmp_path):
    daemon = make_daemon(tmp_path)
    assert call(daemon, "POST", "/api/cloud/sync/upload")[0] == 400

    code, updated = call(
        daemon,
        "PUT",
        "/api/cloud/sync/config",
        {
            "provider": "webdav",
            "url": "https://dav.example.com/root",
            "enabled": True,
            "encryption": True,
        },
    )
    assert code == 200
    assert updated["enabled"] is True

    code, tested = call(daemon, "POST", "/api/cloud/sync/test")
    assert code == 200
    assert tested["ok"] is True

    code, uploaded = call(daemon, "POST", "/api/cloud/sync/upload")
    assert code == 200
    assert uploaded["encrypted"] is True

    code, downloaded = call(daemon, "POST", "/api/cloud/sync/download")
    assert code == 200
    assert downloaded["encrypted"] is True
    assert "Relay" in downloaded["sql"]

    code, dry = call(daemon, "POST", "/api/cloud/sync/restore", {"dry_run": True})
    assert code == 200
    assert dry["ok"] is True
    assert dry["import"]["dry_run"] is True

    code, restored = call(daemon, "POST", "/api/cloud/sync/restore")
    assert code == 200
    assert restored["import"]["imported"] is True
    assert restored["import"]["safety_backup"] is not None

    url = "https://dav.example.com/root/dearsoft-skillswitch-sync.json"
    del daemon._cloud_transport.objects[url]
    assert call(daemon, "POST", "/api/cloud/sync/download") == (
        404,
        {"error": "remote_not_found"},
    )
    assert call(daemon, "POST", "/api/cloud/sync/restore", {"dry_run": True}) == (
        404,
        {"error": "remote_not_found"},
    )
    assert call(daemon, "POST", "/api/cloud/sync/restore", ["bad"])[0] == 400
    assert handle(daemon, FakeHandler(), "DELETE", "/api/cloud/sync/config") is False
