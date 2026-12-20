from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.usage import UsageService  # noqa: E402


def make_service(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    service = UsageService(store, clock=lambda: 1700010000.0)
    events = [
        {
            "ts": 1700000000,
            "app_id": "claude",
            "card_id": "c1",
            "provider_label": "Anthropic",
            "model": "claude-sonnet",
            "requested_model": "sonnet",
            "input_tokens": 100,
            "output_tokens": 50,
            "cache_read_tokens": 10,
            "cache_write_tokens": 5,
            "cost_usd": 0.01,
            "latency_ms": 1200,
            "ttft_ms": 300,
            "speed_tps": 40.0,
            "status_code": 200,
            "source": "gateway",
            "request_id": "req-1",
            "details": {"stream": False},
        },
        {
            "ts": 1700000100,
            "app_id": "claude",
            "card_id": "c1",
            "provider_label": "Anthropic",
            "model": "claude-sonnet",
            "requested_model": "sonnet",
            "input_tokens": 200,
            "output_tokens": 80,
            "cost_usd": 0.02,
            "latency_ms": 800,
            "ttft_ms": 200,
            "speed_tps": 45.0,
            "status_code": 200,
            "source": "gateway",
        },
        {
            "ts": 1700000200,
            "app_id": "codex",
            "card_id": "c2",
            "provider_label": "OpenAI",
            "model": "gpt-5",
            "requested_model": "gpt-5",
            "input_tokens": 300,
            "output_tokens": 100,
            "cost_usd": 0.05,
            "latency_ms": 2000,
            "status_code": 500,
            "source": "gateway",
        },
        {
            "ts": 1700000300,
            "app_id": "codex",
            "card_id": "c3",
            "provider_label": "OpenAI",
            "model": "gpt-5",
            "requested_model": "gpt-5-mini",
            "input_tokens": 50,
            "output_tokens": 20,
            "cost_usd": 0.005,
            "latency_ms": 400,
            "ttft_ms": 100,
            "speed_tps": 50.0,
            "status_code": 200,
            "source": "session_log",
        },
        {
            "ts": 1699000000,
            "app_id": "claude",
            "card_id": "c1",
            "provider_label": "Anthropic",
            "model": "claude-sonnet",
            "requested_model": "sonnet",
            "input_tokens": 10,
            "output_tokens": 5,
            "cost_usd": 0.001,
            "latency_ms": 500,
            "status_code": 200,
            "source": "gateway",
        },
    ]
    for event in events:
        service.record(event)
    return service, store


def test_summary_totals_filters_and_previous(tmp_path):
    service, _store = make_service(tmp_path)
    summary = service.summary()
    assert summary["range"] == "30d"
    totals = summary["totals"]
    assert totals["requests"] == 5
    assert totals["input_tokens"] == 660
    assert totals["output_tokens"] == 255
    assert totals["total_tokens"] == 915
    assert totals["cache_read_tokens"] == 10
    assert totals["cache_write_tokens"] == 5
    assert totals["cost_usd"] == 0.086
    assert totals["avg_latency_ms"] == 980.0
    assert totals["avg_ttft_ms"] == 200.0
    assert totals["success_requests"] == 4
    assert totals["error_requests"] == 1
    assert summary["previous"]["requests"] == 0
    sources = {item["source"]: item for item in summary["by_source"]}
    assert sources["gateway"]["requests"] == 4
    assert sources["session_log"]["requests"] == 1

    last_day = service.summary(range_name="24h")
    assert last_day["totals"]["requests"] == 4
    assert last_day["totals"]["cost_usd"] == 0.085
    all_time = service.summary(range_name="all")
    assert all_time["totals"]["requests"] == 5
    assert all_time["previous"] is None

    claude = service.summary(filters={"app": "claude"})
    assert claude["totals"]["requests"] == 3
    assert claude["totals"]["input_tokens"] == 310
    assert claude["totals"]["cost_usd"] == 0.031
    openai = service.summary(filters={"provider": "OpenAI"})
    assert openai["totals"]["requests"] == 2
    assert openai["totals"]["cost_usd"] == 0.055
    model = service.summary(filters={"model": "gpt-5"})
    assert model["totals"]["requests"] == 2
    session = service.summary(filters={"source": "session_log"})
    assert session["totals"]["requests"] == 1
    errors = service.summary(filters={"status": "500"})
    assert errors["totals"]["requests"] == 1
    assert errors["totals"]["error_requests"] == 1

    with pytest.raises(ValueError):
        service.summary(range_name="bad")
    with pytest.raises(ValueError):
        service.summary(start=10, end=5)
    with pytest.raises(ValueError):
        service.summary(start="abc")
    with pytest.raises(ValueError):
        service.summary(filters={"status": "abc"})


def test_trends_heatmap_logs_providers_models_filters(tmp_path):
    service, store = make_service(tmp_path)
    trends = service.trends(range_name="24h")
    assert trends["range"] == "24h"
    assert len(trends["points"]) == 1
    point = trends["points"][0]
    assert point["date"] == "2023-11-14"
    assert point["requests"] == 4
    assert point["input_tokens"] == 650
    assert point["output_tokens"] == 250
    assert point["cost_usd"] == 0.085

    heatmap = service.heatmap(range_name="7d")
    assert heatmap["end_date"] == "2023-11-15"
    assert heatmap["total_requests"] == 4
    assert heatmap["max_requests"] == 4
    day = next(item for item in heatmap["days"] if item["date"] == "2023-11-14")
    assert day["requests"] == 4
    assert day["input_tokens"] == 650
    assert any(item["requests"] == 0 for item in heatmap["days"])

    logs = service.logs(range_name="all", limit=2, offset=1)
    assert logs["total"] == 5
    assert len(logs["logs"]) == 2
    assert [item["ts"] for item in logs["logs"]] == [1700000200, 1700000100]
    newest = service.logs(range_name="all", limit=1)["logs"][0]
    assert newest["requested_model"] == "gpt-5-mini"
    assert newest["source"] == "session_log"
    assert service.logs(range_name="all", filters={"app": "claude"})["total"] == 3
    first = next(
        item
        for item in service.logs(range_name="all", filters={"model": "claude-sonnet"})["logs"]
        if item["ts"] == 1700000000
    )
    assert first["details"] == {"stream": False}
    with pytest.raises(ValueError):
        service.logs(limit=0)
    with pytest.raises(ValueError):
        service.logs(limit="abc")
    with pytest.raises(ValueError):
        service.logs(offset=-1)

    providers = service.providers()["providers"]
    by_key = {(row["provider_label"], row["card_id"], row["app_id"]): row for row in providers}
    assert by_key[("OpenAI", "c2", "codex")]["cost_usd"] == 0.05
    assert by_key[("Anthropic", "c1", "claude")]["requests"] == 3
    assert by_key[("Anthropic", "c1", "claude")]["avg_latency_ms"] == 833.3
    assert providers[0]["cost_usd"] >= providers[-1]["cost_usd"]

    models = {row["model"]: row for row in service.models()["models"]}
    assert models["claude-sonnet"]["requests"] == 3
    assert models["gpt-5"]["requests"] == 2
    assert models["gpt-5"]["cost_usd"] == 0.055

    meta = service.filters()
    assert meta["apps"] == ["claude", "codex"]
    assert meta["cards"] == ["c1", "c2", "c3"]
    assert meta["models"] == ["claude-sonnet", "gpt-5"]
    assert meta["providers"] == ["Anthropic", "OpenAI"]
    assert meta["sources"] == ["gateway", "session_log"]
    assert meta["first_ts"] == 1699000000
    assert meta["last_ts"] == 1700000300

    with store._lock:
        rows = store._conn.execute(
            "SELECT day, app_id, card_id, model, requests FROM usage_rollups_daily "
            "ORDER BY day, app_id, card_id, model"
        ).fetchall()
    assert len(rows) == 4
    same_day = [row for row in rows if row["app_id"] == "claude"]
    assert any(row["requests"] == 2 for row in same_day)

    sync = service.sync()
    assert sync["ok"] is True
    assert sync["inserted"] == 0
    with pytest.raises(ValueError):
        service.sync(123)
