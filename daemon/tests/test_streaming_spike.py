from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH_PATH = ROOT.parent / "tools" / "benchmarks" / "stream_bench.py"


def _load_bench_module():
    assert BENCH_PATH.exists(), f"benchmark script missing: {BENCH_PATH}"
    spec = importlib.util.spec_from_file_location("stream_bench_spike", BENCH_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("stream_bench_spike", module)
    spec.loader.exec_module(module)
    return module


def test_streaming_benchmark_smoke():
    module = _load_bench_module()
    result = module.run_benchmark(
        streams=4,
        bytes_total=65536,
        rate=4 * 1024 * 1024,
        chunk_size=8192,
        timeout=10.0,
    )
    assert result["config"]["streams"] == 4
    assert result["streams_completed"] == 4
    assert result["streams_failed"] == 0
    assert result["errors"] == []
    assert result["total_bytes_received"] == 4 * 65536
    assert result["aggregate_mbps"] is not None and result["aggregate_mbps"] > 0
    assert result["ttfb_ms"]["p95"] is not None
    assert result["duration_ms"]["max"] is not None
    assert result["wall_seconds"] > 0


def test_streaming_benchmark_validation():
    module = _load_bench_module()
    for kwargs in (
        {"streams": 0},
        {"bytes_total": 0},
        {"rate": 0},
        {"chunk_size": 0},
    ):
        try:
            module.run_benchmark(**kwargs)
        except ValueError:
            pass
        else:  # pragma: no cover
            raise AssertionError(f"expected ValueError for {kwargs}")
