from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.m3_routes import handle  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.usage import UsageService  # noqa: E402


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


class FakeDaemon:
    def __init__(self, store):
        self.store = store
        self.vault = None
        self.home = Path("/tmp")
        self.platform = "linux"
        self.env = {}
        self._usage_clock = lambda: 1700010000.0


def make_daemon(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    service = UsageService(store, clock=lambda: 1700010000.0)
    service.record(
        {
            "ts": 1700000000,
            "app_id": "claude",
            "card_id": "c1",
            "provider_label": "Anthropic",
            "model": "claude-sonnet",
            "input_tokens": 100,
            "output_tokens": 50,
            "cost_usd": 0.01,
            "latency_ms": 1000,
            "status_code": 200,
            "source": "gateway",
        }
    )
    service.record(
        {
            "ts": 1700000100,
            "app_id": "codex",
            "card_id": "c2",
            "provider_label": "OpenAI",
            "model": "gpt-5",
            "input_tokens": 200,
            "output_tokens": 80,
            "cost_usd": 0.02,
            "latency_ms": 2000,
            "status_code": 500,
            "source": "session_log",
        }
    )
    return FakeDaemon(store)


def call(daemon, method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(daemon, handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def test_usage_routes_summary_trends_heatmap_logs_breakdowns(tmp_path):
    daemon = make_daemon(tmp_path)

    code, payload = call(daemon, "GET", "/api/usage/summary", authed=False)
    assert code == 401

    code, payload = call(daemon, "GET", "/api/usage/summary")
    assert code == 200
    assert payload["totals"]["requests"] == 2
    assert payload["totals"]["input_tokens"] == 300
    assert payload["totals"]["cost_usd"] == 0.03
    by_source = {row["source"]: row for row in payload["by_source"]}
    assert by_source["gateway"] == {
        "source": "gateway",
        "requests": 1,
        "tokens": 150,
        "cost_usd": 0.01,
    }
    assert by_source["session_log"] == {
        "source": "session_log",
        "requests": 1,
        "tokens": 280,
        "cost_usd": 0.02,
    }

    code, payload = call(daemon, "GET", "/api/usage/summary?app=claude&range=24h")
    assert code == 200
    assert payload["range"] == "24h"
    assert payload["totals"]["requests"] == 1
    assert payload["totals"]["cost_usd"] == 0.01

    code, payload = call(
        daemon, "GET", "/api/usage/summary?provider=OpenAI&status=500"
    )
    assert code == 200
    assert payload["totals"]["requests"] == 1

    code, payload = call(daemon, "GET", "/api/usage/trends?range=24h")
    assert code == 200
    assert len(payload["points"]) == 1
    assert payload["points"][0]["requests"] == 2

    code, payload = call(daemon, "GET", "/api/usage/heatmap?range=7d")
    assert code == 200
    assert payload["total_requests"] == 2
    assert payload["end_date"] == "2023-11-15"
    assert any(day["date"] == "2023-11-14" and day["requests"] == 2 for day in payload["days"])

    code, payload = call(daemon, "GET", "/api/usage/logs?limit=1&offset=0")
    assert code == 200
    assert payload["total"] == 2
    assert len(payload["logs"]) == 1
    assert payload["logs"][0]["model"] == "gpt-5"

    code, payload = call(daemon, "GET", "/api/usage/logs?app=claude")
    assert code == 200
    assert payload["total"] == 1
    assert payload["logs"][0]["card_id"] == "c1"

    code, payload = call(daemon, "GET", "/api/usage/providers")
    assert code == 200
    assert len(payload["providers"]) == 2

    code, payload = call(daemon, "GET", "/api/usage/models")
    assert code == 200
    assert [row["model"] for row in payload["models"]] == ["gpt-5", "claude-sonnet"]

    code, payload = call(daemon, "GET", "/api/usage/filters")
    assert code == 200
    assert payload["apps"] == ["claude", "codex"]
    assert payload["sources"] == ["gateway", "session_log"]
    assert "all" in payload["ranges"]

    for bad_path in (
        "/api/usage/summary?range=bad",
        "/api/usage/summary?start=abc",
        "/api/usage/summary?status=abc",
        "/api/usage/logs?limit=0",
        "/api/usage/logs?offset=x",
    ):
        code, payload = call(daemon, "GET", bad_path)
        assert code == 400, bad_path
        assert "error" in payload


def test_usage_routes_sync(tmp_path):
    daemon = make_daemon(tmp_path)

    code, payload = call(daemon, "POST", "/api/usage/sync", {})
    assert code == 200
    assert payload["ok"] is True
    assert payload["app_id"] is None

    code, payload = call(daemon, "POST", "/api/usage/sync", {"app_id": "claude"})
    assert code == 200
    assert payload["app_id"] == "claude"

    code, payload = call(daemon, "POST", "/api/usage/sync", {"app_id": 123})
    assert code == 400

    code, payload = call(daemon, "POST", "/api/usage/sync", ["bad"])
    assert code == 400

    code, payload = call(daemon, "POST", "/api/usage/sync", {}, authed=False)
    assert code == 401
