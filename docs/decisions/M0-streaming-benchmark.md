# M0 Decision Note — Streaming Gateway Transport (Python stdlib vs sidecar)

**Date:** 2026-12-18
**Status:** Accepted for M2 (re-evaluate after M2 streaming implementation)
**Related:** ADR-06 (Streaming in the Python daemon), ADR-05 (Gateway v2 pipeline), risk "Python daemon streaming performance"
**Benchmark tool:** `tools/benchmarks/stream_bench.py`
**Raw result:** `docs/decisions/M0-streaming-result.json`

## Question

Can the Python daemon's stdlib `ThreadingHTTPServer` + `http.client` relay many
concurrent SSE streams incrementally (chunked, unbuffered) without a sidecar
proxy or an async rewrite, or does M2 need a separate high-performance
streaming process?

## Method

The spike mirrors the planned gateway v2 hot path without any protocol
conversion yet:

1. A fake SSE upstream (`UpstreamHandler`) streams a requested number of bytes
   at a fixed per-stream rate in chunked frames.
2. A proxy handler (`ProxyHandler`, `ThreadingHTTPServer`, one thread per
   connection) opens an `http.client.HTTPConnection`, reads the upstream
   response in 16 KiB pieces and immediately writes each piece downstream as
   a chunked frame (`Transfer-Encoding: chunked`, no full-response buffering).
3. 100 concurrent client threads release together on a barrier, each reading
   from the proxy until EOF while timing TTFB and total duration.

Workload: **100 streams × 1,048,576 bytes at 1,048,576 B/s per stream**
(100 MiB aggregate target, ~1 s minimum stream duration). Environment: Linux
x86_64, Python 3.12.3, HP EliteBook 840 G3 laptop, loopback only. A short
warm-up run precedes the measured run.

## Results

| Metric | Value |
|---|---|
| Streams completed / failed | 100 / 0 |
| Bytes received | 104,857,600 (all expected bytes) |
| Wall time | 2.16 s |
| Aggregate throughput | 46.2 MiB/s (paced target 100 MiB/s) |
| TTFB p50 / p95 / max | 231 ms / 1,072 ms / 1,207 ms |
| Stream duration p50 / p95 / max | 1,464 ms / 1,982 ms / 2,158 ms |
| Process CPU time | 3.19 s (~147% of one core during the run) |
| Peak RSS | 41.5 MiB |
| Errors | none |

Observations:

- **Correctness and memory are fine.** Every stream delivered the exact byte
  count, no connections failed, and memory stayed at ~42 MiB for 100
  simultaneous streams (no per-stream full buffering).
- **Latency inflation under maximum burst.** The upstream pacing is 1 MiB/s
  per stream (~1 s stream), but p95 stream duration is ~2 s and p95 TTFB is
  ~1 s. Starting 100 connections at the same instant makes the 100 handler
  threads compete for the GIL and CPU (147% CPU) during connection setup and
  chunk framing.
- **CPU cost is in Python-level chunk framing/relaying** (reading + writing
  two chunked encodings per 16 KiB), not in memory or kernel I/O.

## Decision

**Proceed with the stdlib `ThreadingHTTPServer` + `http.client` incremental
streaming design for M2. Do not introduce an asyncio/sidecar gateway for M2.**

Rationale:

- A real LLM stream emits tokens slowly (well below 1 MiB/s per stream); the
  measured worst case is a synthetic 100 MiB burst, and even there all
  streams completed without errors or memory growth.
- Keeping the daemon dependency-free preserves packaging simplicity, the
  existing auth/token gate model, and the M0–M6 schedule.
- The observed overhead is a throughput/latency margin issue, not a
  correctness or architecture blocker.

## Required mitigations in M2

1. Keep the gateway on its own `ThreadingHTTPServer` instance with
   `daemon_threads = True`, `request_queue_size` ≥ 256 and a separate port
   from the control API (already the packaged-desktop pattern).
2. Relay response bytes with the smallest practical framing overhead; avoid
   double-buffering and avoid holding locks around socket I/O.
3. Stream protocol conversion incrementally (SSE state machine), never buffer
   whole responses; large request bodies stay capped.
4. Add per-phase socket timeouts (first byte, idle, total) and close the
   upstream on client disconnect.
5. Run the same benchmark against the real gateway v2 path in M2 and record
   the result next to this note.

## Re-evaluation triggers (sidecar / async gateway)

Re-open the transport decision if, on the target hardware, the M2 gateway
benchmark shows any of:

- any failed stream at 100 concurrent streams × 1 MiB at 1 MiB/s;
- p95 TTFB > 1,500 ms or p95 stream duration > 2,500 ms at that workload;
- sustained CPU > 250% of one core or RSS growth beyond ~256 MiB;
- real-client tests (Claude Code / Codex streaming through routing) showing
  visible token-stream stalls caused by the daemon.

## Raw result

```json
{
  "config": {
    "streams": 100,
    "bytes_per_stream": 1048576,
    "rate_bytes_per_s": 1048576.0,
    "chunk_size": 16384,
    "timeout_s": 30.0
  },
  "streams_completed": 100,
  "streams_failed": 0,
  "errors": [],
  "wall_seconds": 2.1645,
  "total_bytes_received": 104857600,
  "aggregate_mbps": 46.201,
  "target_aggregate_mbps": 100.0,
  "ttfb_ms": {"avg": 385.1664, "p50": 231.1603, "p95": 1071.7551, "max": 1207.1241},
  "duration_ms": {"avg": 1533.5357, "p50": 1464.3026, "p95": 1981.6236, "max": 2158.2163},
  "cpu_seconds": 3.1911,
  "cpu_utilization_pct": 147.43,
  "max_rss_mb": 41.52,
  "platform": {"python": "3.12.3", "system": "Linux", "machine": "x86_64"}
}
```
