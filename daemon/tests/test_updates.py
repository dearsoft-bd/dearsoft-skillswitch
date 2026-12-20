from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.updates import UpdateService, parse_version  # noqa: E402
from dearsoft_skillsd.updates_routes import handle as updates_handle  # noqa: E402
from dearsoft_skillsd.m3_routes import handle as m3_handle  # noqa: E402


class FakeHandler:
    def __init__(self, authed=True):
        self.authed = authed
        self.sent = []

    def _auth(self):
        if not self.authed:
            self._send(401, {"error": "missing_bearer"})
            return None
        return "sess_test"

    def _send(self, code, payload):
        self.sent.append((code, payload))


class FakeDaemon:
    def __init__(self, service):
        self._update_service = service


def make_fetcher(responses):
    calls = []

    def fetch(url):
        calls.append(url)
        for fragment, response in responses.items():
            if fragment in url:
                if isinstance(response, Exception):
                    raise response
                status, payload = response
                if isinstance(payload, (dict, list)):
                    body = json.dumps(payload).encode()
                elif isinstance(payload, str):
                    body = payload.encode()
                else:
                    body = payload
                return status, body
        return 404, b"{}"

    return fetch, calls


def make_service(responses, current="1.8.2"):
    fetcher, calls = make_fetcher(responses)
    service = UpdateService(
        current_version=current,
        repo="owner/repo",
        fetcher=fetcher,
        clock=lambda: 1767400000.0,
    )
    return service, calls


def test_parse_version_accepts_tags_and_rejects_garbage():
    assert parse_version("v1.8.2") == (1, 8, 2)
    assert parse_version("release-2.0.0") == (2, 0, 0)
    assert parse_version("1.10.3-beta") == (1, 10, 3)
    assert parse_version("") is None
    assert parse_version("latest") is None
    assert parse_version(None) is None


def test_check_newer_release_and_up_to_date():
    release = {
        "tag_name": "v1.9.0",
        "name": "Skill Switch 1.9.0",
        "html_url": "https://github.com/owner/repo/releases/tag/v1.9.0",
        "published_at": "2026-12-20T00:00:00Z",
        "assets": [
            {
                "name": "dearsoft-skillswitch_1.9.0_amd64.deb",
                "browser_download_url": "https://example.test/app.deb",
            }
        ],
    }
    service, calls = make_service({"/releases/latest": (200, release)})
    result = service.check()
    assert result["ok"] is True
    assert result["current_version"] == "1.8.2"
    assert result["latest_version"] == "1.9.0"
    assert result["update_available"] is True
    assert result["up_to_date"] is False
    assert result["source"] == "release"
    assert result["release_name"] == "Skill Switch 1.9.0"
    assert result["release_url"].endswith("/v1.9.0")
    assert result["download_url"] == "https://example.test/app.deb"
    assert result["asset_name"].endswith("_amd64.deb")
    assert result["checked_at"] == 1767400000.0
    assert calls == ["https://api.github.com/repos/owner/repo/releases/latest"]

    same, _ = make_service({
        "/releases/latest": (200, {"tag_name": "v1.8.2", "html_url": "u"})
    })
    same_result = same.check()
    assert same_result["ok"] is True
    assert same_result["latest_version"] == "1.8.2"
    assert same_result["update_available"] is False
    assert same_result["up_to_date"] is True

    older, _ = make_service({
        "/releases/latest": (200, {"tag_name": "v1.7.9"})
    })
    older_result = older.check()
    assert older_result["update_available"] is False
    assert older_result["up_to_date"] is True


def test_check_falls_back_to_tags_and_handles_errors():
    tags = [
        {"name": "junk"},
        {"name": "v1.9.0"},
        {"name": "v2.1.0"},
        {"name": "v2.0.0"},
    ]
    service, calls = make_service({
        "/releases/latest": (404, {}),
        "/tags": (200, tags),
    })
    result = service.check()
    assert result["ok"] is True
    assert result["source"] == "tags"
    assert result["latest_version"] == "2.1.0"
    assert result["update_available"] is True
    assert result["release_url"] == "https://github.com/owner/repo/releases/tag/v2.1.0"
    assert len(calls) == 2

    no_releases, _ = make_service({
        "/releases/latest": (404, {}),
        "/tags": (404, {}),
    })
    none = no_releases.check()
    assert none["ok"] is False
    assert none["error"] == "no_releases"
    assert none["up_to_date"] is False

    offline, _ = make_service({
        "/releases/latest": OSError("offline"),
        "/tags": OSError("offline"),
    })
    offline_result = offline.check()
    assert offline_result["ok"] is False
    assert offline_result["error"] == "update_check_failed"
    assert "Could not reach GitHub" in offline_result["detail"]

    limited, _ = make_service({
        "/releases/latest": (403, {}),
        "/tags": (403, {}),
    })
    limited_result = limited.check()
    assert limited_result["ok"] is False
    assert limited_result["error"] == "update_check_failed"
    assert "403" in limited_result["detail"]

    broken_json, _ = make_service({
        "/releases/latest": (200, b"not json"),
        "/tags": (200, {"not": "a list"}),
    })
    assert broken_json.check()["ok"] is False
    assert broken_json.check()["error"] == "no_releases"


def test_update_route_auth_delegation_and_methods():
    service, _calls = make_service({
        "/releases/latest": (200, {"tag_name": "v1.9.0", "html_url": "h"})
    })
    daemon = FakeDaemon(service)

    unauth = FakeHandler(authed=False)
    assert updates_handle(daemon, unauth, "GET", "/api/updates/check") is True
    assert unauth.sent[-1][0] == 401

    handler = FakeHandler()
    assert m3_handle(daemon, handler, "GET", "/api/updates/check") is True
    code, payload = handler.sent[-1]
    assert code == 200
    assert payload["latest_version"] == "1.9.0"
    assert payload["update_available"] is True

    assert updates_handle(daemon, FakeHandler(), "POST", "/api/updates/check") is False
    assert updates_handle(daemon, FakeHandler(), "GET", "/api/updates/other") is False
    assert m3_handle(daemon, FakeHandler(), "GET", "/api/updates/unknown") is False
