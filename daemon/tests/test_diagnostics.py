from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.diagnostics import DiagnosticsService, mask_proxy_value  # noqa: E402
from dearsoft_skillsd.diagnostics_routes import handle as diagnostics_handle  # noqa: E402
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
        self._diagnostics_service = service


def make_service(extra=None):
    states = {8765: "open", 8766: "closed", 8768: "raise", 8790: "weird"}
    calls = {"fetcher": 0}

    def probe(port):
        state = states.get(port, "closed")
        if state == "raise":
            raise OSError("boom")
        return state

    def fetcher():
        calls["fetcher"] += 1
        if extra and "fetcher" in extra:
            return extra["fetcher"]()
        return "203.0.113.7\n"

    service = DiagnosticsService(
        env={
            "HTTP_PROXY": "http://user:pass@proxy.local:8080/path",
            "https_proxy": "https://token@secure.local:443",
            "NO_PROXY": "localhost,127.0.0.1",
            "all_proxy": "socks5://u:p@127.0.0.1:1080",
            "UNRELATED": "secret-value-should-not-appear",
        },
        platform="linux",
        hostname_provider=lambda: "demo-host",
        addresses_provider=lambda host: [
            "192.168.1.5",
            "not-an-ip",
            "127.0.0.1",
            "192.168.1.5",
        ],
        port_probe=probe,
        external_fetcher=fetcher,
        clock=lambda: 1767400000.0,
    )
    return service, calls


def test_network_local_diagnostics_and_mask_secrets():
    service, calls = make_service()
    result = service.network(external=False)
    assert result["hostname"] == "demo-host"
    assert result["platform"] == "linux"
    assert result["addresses"] == ["192.168.1.5", "127.0.0.1"]
    assert [item["port"] for item in result["ports"]] == [8765, 8766, 8768, 8790]
    assert [item["state"] for item in result["ports"]] == ["open", "closed", "error", "error"]
    assert result["ports"][0]["label"] == "daemon (standalone)"
    assert result["external_checked"] is False
    assert result["public_ip"] is None
    assert result["public_ip_error"] is None
    assert result["checked_at"] == 1767400000.0
    assert calls["fetcher"] == 0

    proxies = {item["name"]: item["value"] for item in result["proxies"]}
    assert proxies["HTTP_PROXY"] == "http://***@proxy.local:8080/path"
    assert proxies["HTTPS_PROXY"] == "https://***@secure.local:443"
    assert proxies["NO_PROXY"] == "localhost,127.0.0.1"
    assert proxies["ALL_PROXY"] == "socks5://***@127.0.0.1:1080"
    serialized = json.dumps(result)
    assert "user:pass" not in serialized
    assert "token@" not in serialized
    assert "u:p@" not in serialized
    assert "UNRELATED" not in serialized
    assert "secret-value-should-not-appear" not in serialized


def test_network_external_opt_in_success_and_errors():
    service, calls = make_service()
    result = service.network(external=True)
    assert calls["fetcher"] == 1
    assert result["external_checked"] is True
    assert result["public_ip"] == "203.0.113.7"
    assert result["public_ip_error"] is None

    invalid, _ = make_service({"fetcher": lambda: "not-an-ip"})
    bad = invalid.network(external=True)
    assert bad["public_ip"] is None
    assert bad["public_ip_error"] == "invalid_public_ip_response"

    broken, _ = make_service({"fetcher": lambda: (_ for _ in ()).throw(OSError("offline"))})
    failed = broken.network(external=True)
    assert failed["public_ip"] is None
    assert "offline" in failed["public_ip_error"]


def test_mask_proxy_value_edge_cases():
    assert mask_proxy_value("HTTP_PROXY", "") == ""
    assert mask_proxy_value("HTTP_PROXY", "http://proxy.local:3128") == "http://proxy.local:3128"
    assert mask_proxy_value("HTTP_PROXY", "http://u:p@proxy.local:3128") == "http://***@proxy.local:3128"
    assert mask_proxy_value("HTTP_PROXY", "user:pass@proxy.local:3128") == "***@proxy.local:3128"
    assert mask_proxy_value("HTTP_PROXY", "http://[::1") == "***"
    assert mask_proxy_value("NO_PROXY", "localhost, .local") == "localhost, .local"


def test_routes_auth_and_external_flag_via_m3_delegation():
    service, _calls = make_service()
    daemon = FakeDaemon(service)

    unauth = FakeHandler(authed=False)
    assert diagnostics_handle(daemon, unauth, "GET", "/api/diagnostics/network") is True
    assert unauth.sent[-1][0] == 401

    handler = FakeHandler()
    assert m3_handle(daemon, handler, "GET", "/api/diagnostics/network") is True
    code, payload = handler.sent[-1]
    assert code == 200
    assert payload["hostname"] == "demo-host"
    assert payload["external_checked"] is False

    ext_handler = FakeHandler()
    assert diagnostics_handle(daemon, ext_handler, "GET", "/api/diagnostics/network?external=1") is True
    assert ext_handler.sent[-1][1]["external_checked"] is True
    assert ext_handler.sent[-1][1]["public_ip"] == "203.0.113.7"

    assert diagnostics_handle(daemon, FakeHandler(), "POST", "/api/diagnostics/network") is False
    assert diagnostics_handle(daemon, FakeHandler(), "GET", "/api/diagnostics/other") is False
    assert m3_handle(daemon, FakeHandler(), "GET", "/api/diagnostics/unknown") is False
