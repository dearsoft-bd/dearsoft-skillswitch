from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.pricing import (  # noqa: E402
    MODELS_DEV_URL,
    PRESET_PRICES,
    PricingError,
    PricingFetchError,
    PricingService,
    candidate_model_ids,
    normalize_model_id,
)
from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.usage import UsageService  # noqa: E402


def make_service(tmp_path, fetcher=None):
    store = Store(tmp_path / "db.sqlite")
    service = PricingService(store, clock=lambda: 1700010000.0, fetcher=fetcher)
    return service, store


def test_presets_and_normalization():
    assert len(PRESET_PRICES) >= 25
    assert normalize_model_id("stepfun-ai/step-3.5-flash") == "step-3.5-flash"
    assert normalize_model_id("moonshotai/kimi-k2-0905:exa") == "kimi-k2-0905"
    assert normalize_model_id("gpt-5.2-codex@low") == "gpt-5.2-codex-low"
    assert normalize_model_id("OpenAI/GPT-5.5-2026-05-14") == "gpt-5.5"
    assert normalize_model_id("anthropic/claude-opus-4.8") == "claude-opus-4.8"
    assert (
        normalize_model_id("global.anthropic.claude-opus-4-8-v1:0")
        == "claude-opus-4-8"
    )
    assert normalize_model_id("claude-opus-4-8[1m]") == "claude-opus-4-8"
    assert normalize_model_id("deepseek-chat") == "deepseek-v4-flash"
    assert normalize_model_id("deepseek-reasoner") == "deepseek-v4-flash"
    assert normalize_model_id("gemini-4-hydrogen-orchestrator") == "gemini-4-hydrogen"
    assert normalize_model_id("gemini-flash-worker-agy") == "gemini-4-hydrogen"
    assert normalize_model_id("") == ""
    assert normalize_model_id("/") == ""

    assert "claude-opus-4-8" in candidate_model_ids("anthropic/claude-opus-4.8")
    assert "gemini-3.8-flash" in candidate_model_ids("gemini-3.8-flash-tiered")
    assert "claude-opus-4-6" in candidate_model_ids("claude-opus-4.6-thinking")
    assert "gpt-5.2-codex-low" in candidate_model_ids("gpt-5.2-codex-low")
    assert "gpt-5.2-codex" in candidate_model_ids("gpt-5.2-codex-low")


def test_pricing_crud_list_and_validation(tmp_path):
    service, _store = make_service(tmp_path)
    presets = service.list_pricing()
    ids = {row["model_id"] for row in presets}
    assert "claude-sonnet-4-5" in ids
    assert "gpt-5" in ids
    assert "deepseek-v4-flash" in ids
    source = {row["model_id"]: row["source"] for row in presets}
    assert source["claude-sonnet-4-5"] == "preset"
    assert any(
        row["model_id"] == "claude-sonnet-4-5"
        for row in service.list_pricing("sonnet")
    )
    assert service.get_pricing("claude-sonnet-4-5")["input_per_m"] == 3.0

    created = service.upsert_pricing(
        {
            "model_id": "Vendor/Fancy-Model",
            "display_name": "Fancy Model",
            "input_per_m": 2,
            "output_per_m": 4,
            "cache_read_per_m": 0.2,
            "cache_write_per_m": 0.4,
            "currency": "usd",
        }
    )
    assert created["created"] is True
    assert created["pricing"]["model_id"] == "fancy-model"
    assert created["pricing"]["currency"] == "USD"
    assert created["pricing"]["source"] == "manual"
    assert service.list_pricing("fancy")[0]["display_name"] == "Fancy Model"

    updated = service.upsert_pricing({"model_id": "fancy-model", "output_per_m": 8})
    assert updated["created"] is False
    assert updated["pricing"]["input_per_m"] == 0.0
    assert updated["pricing"]["output_per_m"] == 8.0

    patched = service.update_pricing("fancy-model", {"output_per_m": 9})
    assert patched["output_per_m"] == 9.0
    assert patched["source"] == "manual"
    with pytest.raises(PricingError):
        service.update_pricing("fancy-model", {"model_id": "other-model"})
    with pytest.raises(PricingError):
        service.update_pricing("fancy-model", {"input_per_m": -1})
    with pytest.raises(PricingError):
        service.update_pricing("fancy-model", {"currency": "us"})
    with pytest.raises(KeyError):
        service.update_pricing("missing-model", {"output_per_m": 1})
    with pytest.raises(KeyError):
        service.get_pricing("missing-model")
    with pytest.raises(KeyError):
        service.delete_pricing("missing-model")

    for bad in (
        "not-a-dict",
        {},
        {"model_id": ""},
        {"model_id": "x", "input_per_m": "3"},
        {"model_id": "x", "input_per_m": True},
        {"model_id": "x", "output_per_m": -2},
        {"model_id": "x", "currency": "US"},
        {"model_id": "x", "display_name": "z" * 201},
    ):
        with pytest.raises(PricingError):
            service.upsert_pricing(bad)

    deleted = service.delete_pricing("fancy-model")
    assert deleted["ok"] is True
    assert not any(
        row["model_id"] == "fancy-model" for row in service.list_pricing()
    )


def test_cost_calculation_matching_and_currency(tmp_path):
    service, _store = make_service(tmp_path)
    cost = service.calculate_cost(
        "anthropic/claude-sonnet-4-5",
        input_tokens=1_000_000,
        output_tokens=1_000_000,
        cache_read_tokens=1_000_000,
        cache_write_tokens=1_000_000,
    )
    assert cost["priced"] is True
    assert cost["matched_model_id"] == "claude-sonnet-4-5"
    assert cost["currency"] == "USD"
    assert cost["input_cost"] == pytest.approx(3.0)
    assert cost["output_cost"] == pytest.approx(15.0)
    assert cost["cache_read_cost"] == pytest.approx(0.3)
    assert cost["cache_write_cost"] == pytest.approx(3.75)
    assert cost["total"] == pytest.approx(22.05)
    assert cost["total_usd"] == pytest.approx(22.05)

    dotted = service.calculate_cost("anthropic/claude-opus-4.8", 1_000_000, 0)
    assert dotted["matched_model_id"] == "claude-opus-4-8"
    assert dotted["total_usd"] == pytest.approx(5.0)

    orchestrator = service.calculate_cost("gemini-4-hydrogen-orchestrator", 1_000_000, 0)
    assert orchestrator["matched_model_id"] == "gemini-4-hydrogen"
    assert orchestrator["total_usd"] == pytest.approx(1.25)

    service.upsert_pricing({"model_id": "custom-model", "input_per_m": 2, "output_per_m": 4})
    suffix = service.calculate_cost("custom-model-low", 1_000_000, 1_000_000)
    assert suffix["matched_model_id"] == "custom-model"
    assert suffix["total_usd"] == pytest.approx(6.0)

    service.upsert_pricing({"model_id": "claude-opus-4-6", "input_per_m": 5, "output_per_m": 25})
    thinking = service.calculate_cost("claude-opus-4.6-thinking", 1_000_000, 0)
    assert thinking["matched_model_id"] == "claude-opus-4-6"
    assert thinking["total_usd"] == pytest.approx(5.0)

    service.upsert_pricing({"model_id": "gemini-3.8-flash", "input_per_m": 0.5, "output_per_m": 3})
    tiered = service.calculate_cost("gemini-3.8-flash-tiered", 1_000_000, 1_000_000)
    assert tiered["matched_model_id"] == "gemini-3.8-flash"
    assert tiered["total_usd"] == pytest.approx(3.5)

    # Short ID finds a versioned pricing row stored directly.
    with service.store._lock:
        service.store._conn.execute(
            "INSERT INTO model_pricing (model_id, display_name, input_per_m, output_per_m, "
            "cache_read_per_m, cache_write_per_m, currency, source, updated_at) "
            "VALUES ('claude-test-1-20250101', 'Test', 2, 4, 0, 0, 'USD', 'manual', 0)"
        )
        service.store._conn.commit()
    versioned = service.calculate_cost("claude-test-1", 1_000_000, 0)
    assert versioned["matched_model_id"] == "claude-test-1-20250101"
    assert versioned["total_usd"] == pytest.approx(2.0)

    cny = service.calculate_cost("deepseek-v4-flash", 1_000_000, 1_000_000)
    assert cny["currency"] == "CNY"
    assert cny["total"] == pytest.approx(3.0)
    assert cny["total_usd"] == pytest.approx(0.42)
    rates = service.set_exchange_rates({"CNY": 0.2})
    assert rates["CNY"] == 0.2
    assert service.get_exchange_rates()["CNY"] == 0.2
    assert service.calculate_cost("deepseek-v4-flash", 1_000_000, 1_000_000)[
        "total_usd"
    ] == pytest.approx(0.6)
    with pytest.raises(PricingError):
        service.set_exchange_rates({"CNY": -1})
    with pytest.raises(PricingError):
        service.set_exchange_rates({"CNY": "bad"})
    with pytest.raises(PricingError):
        service.set_exchange_rates({"??": 1})
    with pytest.raises(PricingError):
        service.set_exchange_rates(["bad"])

    missing = service.calculate_cost("totally-unknown-model", 1000, 1000)
    assert missing["priced"] is False
    assert missing["matched_model_id"] is None
    assert missing["total_usd"] == 0.0


def test_models_dev_import_with_fake_fetcher(tmp_path):
    payload = {
        "anthropic": {
            "models": {
                "claude-sonnet-4-5": {
                    "id": "claude-sonnet-4-5",
                    "name": "Claude Sonnet 4.5",
                    "cost": {"input": 3.5, "output": 16, "cache_read": 0.35, "cache_write": 4},
                }
            }
        },
        "openai": {
            "models": {
                "gpt-5": {
                    "id": "gpt-5",
                    "name": "GPT-5",
                    "cost": {"input": 2, "output": 12, "cache_read": 0.2},
                }
            }
        },
    }
    calls = []

    def fetcher(url, timeout):
        calls.append((url, timeout))
        return 200, json.dumps(payload).encode("utf-8")

    service, _store = make_service(tmp_path, fetcher=fetcher)
    result = service.import_models_dev(selected=["claude-sonnet-4-5"])
    assert calls == [(MODELS_DEV_URL, 15.0)]
    assert result["ok"] is True
    assert result["imported"] == 1
    assert result["skipped"] == 1
    assert result["models"] == ["claude-sonnet-4-5"]
    updated = service.get_pricing("claude-sonnet-4-5")
    assert updated["input_per_m"] == 3.5
    assert updated["source"] == "models_dev"
    assert service.get_pricing("gpt-5")["input_per_m"] == 1.25

    by_query = service.import_models_dev(query="gpt")
    assert by_query["imported"] == 1
    assert by_query["models"] == ["gpt-5"]
    assert service.get_pricing("gpt-5")["input_per_m"] == 2.0
    assert service.get_pricing("gpt-5")["output_per_m"] == 12.0

    all_result = service.import_models_dev()
    assert all_result["imported"] == 2
    with pytest.raises(PricingError):
        service.import_models_dev(selected="not-a-list")


def test_models_dev_import_errors_and_backfill(tmp_path):
    def bad_status(url, timeout):
        return 500, b""

    service, _store = make_service(tmp_path / "a", fetcher=bad_status)
    with pytest.raises(PricingFetchError):
        service.import_models_dev()

    def bad_json(url, timeout):
        return 200, b"not json"

    service2, _store2 = make_service(tmp_path / "b", fetcher=bad_json)
    with pytest.raises(PricingFetchError):
        service2.import_models_dev()

    def boom(url, timeout):
        raise PricingFetchError("network down")

    service3, _store3 = make_service(tmp_path / "c", fetcher=boom)
    with pytest.raises(PricingFetchError):
        service3.import_models_dev()

    store = Store(tmp_path / "d" / "db.sqlite")
    usage = UsageService(store, clock=lambda: 1700010000.0)
    pricing = PricingService(store)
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
    usage.record(
        {
            "ts": 1700000001,
            "app_id": "claude",
            "model": "",
            "requested_model": "deepseek-v4-flash",
            "input_tokens": 1_000_000,
            "output_tokens": 1_000_000,
            "cost_usd": 0,
            "status_code": 200,
        }
    )
    usage.record(
        {
            "ts": 1700000002,
            "app_id": "claude",
            "model": "unknown-model",
            "input_tokens": 1000,
            "output_tokens": 1000,
            "cost_usd": 0,
            "status_code": 200,
        }
    )
    result = pricing.backfill_usage_costs()
    assert result["ok"] is True
    assert result["scanned"] == 3
    assert result["updated"] == 2
    assert result["total_usd"] == pytest.approx(18.42)
    logs = usage.logs(range_name="all")["logs"]
    by_model = {item["model"]: item["cost_usd"] for item in logs}
    assert by_model["claude-sonnet-4-5"] == pytest.approx(18.0)
    assert by_model[""] == pytest.approx(0.42)
    assert by_model["unknown-model"] == 0.0
    again = pricing.backfill_usage_costs()
    assert again["updated"] == 0
