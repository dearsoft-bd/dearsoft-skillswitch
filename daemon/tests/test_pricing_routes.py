from __future__ import annotations

import json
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
    def __init__(self, store, fetcher=None):
        self.store = store
        self.vault = None
        self.home = Path("/tmp")
        self.platform = "linux"
        self.env = {}
        self._pricing_clock = lambda: 1700010000.0
        self._usage_clock = lambda: 1700010000.0
        if fetcher is not None:
            self._pricing_fetcher = fetcher


def make_daemon(tmp_path, fetcher=None):
    store = Store(tmp_path / "db.sqlite")
    return FakeDaemon(store, fetcher=fetcher)


def call(daemon, method, path, body=None, authed=True):
    handler = FakeHandler(body=body, authed=authed)
    handled = handle(daemon, handler, method, path)
    assert handled is True, f"{method} {path} not handled"
    return handler.last


def test_pricing_routes_crud_exchange_rates_and_auth(tmp_path):
    daemon = make_daemon(tmp_path)

    code, payload = call(daemon, "GET", "/api/pricing", authed=False)
    assert code == 401

    code, payload = call(daemon, "GET", "/api/pricing")
    assert code == 200
    assert len(payload["pricing"]) >= 25
    assert payload["exchange_rates"]["CNY"] == 0.14

    code, payload = call(daemon, "GET", "/api/pricing?query=sonnet")
    assert code == 200
    assert any(row["model_id"] == "claude-sonnet-4-5" for row in payload["pricing"])

    code, payload = call(daemon, "GET", "/api/pricing/exchange-rates")
    assert code == 200
    assert payload["rates"]["USD"] == 1.0

    code, payload = call(
        daemon, "PUT", "/api/pricing/exchange-rates", {"CNY": 0.2}
    )
    assert code == 200
    assert payload["rates"]["CNY"] == 0.2
    code, payload = call(
        daemon, "PUT", "/api/pricing/exchange-rates", {"rates": {"CNY": 0.15}}
    )
    assert code == 200
    assert payload["rates"]["CNY"] == 0.15
    code, payload = call(
        daemon, "PUT", "/api/pricing/exchange-rates", {"CNY": -1}
    )
    assert code == 400
    code, payload = call(daemon, "PUT", "/api/pricing/exchange-rates", ["bad"])
    assert code == 400
    code, payload = call(
        daemon, "PUT", "/api/pricing/exchange-rates", {"CNY": 0.1}, authed=False
    )
    assert code == 401

    code, payload = call(
        daemon,
        "POST",
        "/api/pricing",
        {
            "model_id": "Vendor/Fancy-Model",
            "display_name": "Fancy",
            "input_per_m": 2,
            "output_per_m": 4,
            "currency": "USD",
        },
    )
    assert code == 200
    assert payload["ok"] is True
    assert payload["created"] is True
    assert payload["pricing"]["model_id"] == "fancy-model"

    code, payload = call(daemon, "GET", "/api/pricing/fancy-model")
    assert code == 200
    assert payload["pricing"]["input_per_m"] == 2.0

    code, payload = call(
        daemon, "PUT", "/api/pricing/fancy-model", {"output_per_m": 9}
    )
    assert code == 200
    assert payload["pricing"]["output_per_m"] == 9.0
    code, payload = call(
        daemon, "PUT", "/api/pricing/fancy-model", {"input_per_m": -1}
    )
    assert code == 400
    code, payload = call(daemon, "PUT", "/api/pricing/missing-model", {"output_per_m": 1})
    assert code == 404
    code, payload = call(
        daemon, "PUT", "/api/pricing/fancy-model", {"output_per_m": 5}, authed=False
    )
    assert code == 401

    code, payload = call(daemon, "GET", "/api/pricing/missing-model")
    assert code == 404
    code, payload = call(daemon, "DELETE", "/api/pricing/fancy-model", authed=False)
    assert code == 401
    code, payload = call(daemon, "DELETE", "/api/pricing/fancy-model")
    assert code == 200
    assert payload["ok"] is True
    code, payload = call(daemon, "DELETE", "/api/pricing/fancy-model")
    assert code == 404
    code, payload = call(daemon, "POST", "/api/pricing", {"model_id": "bad", "input_per_m": "x"})
    assert code == 400
    code, payload = call(daemon, "POST", "/api/pricing", ["bad"])
    assert code == 400


def test_pricing_routes_models_dev_import_and_backfill(tmp_path):
    payload = {
        "openai": {
            "models": {
                "gpt-5": {
                    "id": "gpt-5",
                    "name": "GPT-5",
                    "cost": {"input": 2, "output": 12, "cache_read": 0.2},
                }
            }
        }
    }

    def fetcher(url, timeout):
        return 200, json.dumps(payload).encode("utf-8")

    daemon = make_daemon(tmp_path, fetcher=fetcher)
    code, result = call(
        daemon, "POST", "/api/pricing/import-models-dev", {"models": ["gpt-5"]}
    )
    assert code == 200
    assert result["imported"] == 1
    code, payload2 = call(daemon, "GET", "/api/pricing/gpt-5")
    assert payload2["pricing"]["input_per_m"] == 2.0
    assert payload2["pricing"]["source"] == "models_dev"
    code, payload2 = call(
        daemon, "POST", "/api/pricing/import-models-dev", {"models": "bad"}
    )
    assert code == 400
    code, payload2 = call(
        daemon, "POST", "/api/pricing/import-models-dev", {}, authed=False
    )
    assert code == 401

    def bad_fetcher(url, timeout):
        return 503, b""

    daemon2 = make_daemon(tmp_path / "bad", fetcher=bad_fetcher)
    code, result = call(daemon2, "POST", "/api/pricing/import-models-dev", {})
    assert code == 502
    assert "error" in result

    # Backfill usage costs
    store = daemon.store
    usage = UsageService(store, clock=lambda: 1700010000.0)
    usage.record(
        {
            "ts": 1700000000,
            "app_id": "claude",
            "model": "claude-sonnet-4-5",
            "input_tokens": 1_000_000,
            "output_tokens": 1_000_000,
            "cost_usd": 0,
            "status_code": 200,
        }
    )
    code, result = call(daemon, "POST", "/api/pricing/backfill", {})
    assert code == 200
    assert result["ok"] is True
    assert result["updated"] == 1
    assert result["total_usd"] == 18.0
    code, logs = call(daemon, "GET", "/api/usage/logs")
    assert logs["logs"][0]["cost_usd"] == 18.0
    code, result = call(daemon, "POST", "/api/pricing/backfill", ["bad"])
    assert code == 400
    code, result = call(daemon, "POST", "/api/pricing/backfill", {}, authed=False)
    assert code == 401
