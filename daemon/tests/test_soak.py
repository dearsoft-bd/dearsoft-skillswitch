from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.usage import UsageService  # noqa: E402

BASE_TS = 1767400000.0


def test_usage_ingest_query_soak(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    service = UsageService(store, clock=lambda: BASE_TS + 10000, home=tmp_path)
    session_file = tmp_path / ".claude" / "projects" / "soak" / "session.jsonl"
    session_file.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for index in range(120):
        lines.append(
            json.dumps(
                {
                    "type": "assistant",
                    "timestamp": BASE_TS + index,
                    "requestId": f"soak-{index}",
                    "message": {
                        "model": "claude-sonnet-4-5",
                        "usage": {"input_tokens": 10, "output_tokens": 5},
                    },
                }
            )
        )
    session_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    first = service.sync("claude")
    assert first["inserted"] == 120
    assert first["scanned_sessions"] == 1
    repeat = service.sync("claude")
    assert repeat["inserted"] == 0
    assert repeat["skipped_duplicates"] == 120

    apps = ["claude", "codex", "gemini"]
    models = ["claude-sonnet-4-5", "gpt-5", "gemini-2.5-pro"]
    for index in range(180):
        service.record(
            {
                "ts": BASE_TS + index,
                "app_id": apps[index % 3],
                "model": models[index % 3],
                "provider_label": apps[index % 3],
                "input_tokens": 20,
                "output_tokens": 10,
                "cost_usd": 0.001,
                "latency_ms": 100 + (index % 50),
                "status_code": 200 if index % 17 else 500,
                "source": "gateway",
                "request_id": f"gateway-soak-{index}",
            }
        )

    for _ in range(10):
        summary = service.summary(range_name="all")
        assert summary["totals"]["requests"] == 300
        assert summary["totals"]["input_tokens"] == 4800
        assert summary["totals"]["output_tokens"] == 2400
        assert summary["totals"]["total_tokens"] == 7200
        assert summary["totals"]["error_requests"] == 11
        logs = service.logs(range_name="all", limit=100, offset=200)
        assert logs["total"] == 300
        assert len(logs["logs"]) == 100
        heatmap = service.heatmap(range_name="all")
        assert heatmap["total_requests"] == 300
        trends = service.trends(range_name="all")
        assert trends["points"]
        assert sum(point["requests"] for point in trends["points"]) == 300
        assert service.providers(range_name="all")["providers"]
        assert service.models(range_name="all")["models"]
        service.filters()

    with session_file.open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {
                    "type": "assistant",
                    "timestamp": BASE_TS + 999,
                    "requestId": "soak-final",
                    "message": {
                        "model": "claude-opus-4-1",
                        "usage": {"input_tokens": 7, "output_tokens": 3},
                    },
                }
            )
            + "\n"
        )
    final = service.sync("claude")
    assert final["inserted"] == 1
    assert service.summary(range_name="all")["totals"]["requests"] == 301
