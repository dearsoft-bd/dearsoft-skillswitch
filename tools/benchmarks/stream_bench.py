#!/usr/bin/env python3
"""M0 streaming-gateway benchmark spike for DearSoft SkillSwitch.

Measures the stdlib approach proposed in ADR-06: ``ThreadingHTTPServer`` +
``http.client`` relaying chunked SSE streams incrementally from a fake
upstream to many concurrent clients (default 100 streams x 1 MB at 1 MB/s).

Run:
    python3 tools/benchmarks/stream_bench.py --streams 100 --bytes 1048576 --rate 1048576
"""

from __future__ import annotations

import argparse
import http.client
import json
import platform
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

try:
    import resource
except ImportError:  # pragma: no cover - Windows
    resource = None  # type: ignore[assignment]


class _BenchHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 256


class _QuietHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: Any) -> None:  # noqa: D102
        pass


class UpstreamHandler(_QuietHandler):
    """Fake SSE upstream: sends ``bytes`` bytes at ``rate`` bytes/s per stream."""

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path != "/stream":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        params = parse_qs(parsed.query)
        total = int(params.get("bytes", ["1048576"])[0])
        rate = float(params.get("rate", ["1048576"])[0])
        chunk_size = int(params.get("chunk", ["16384"])[0])
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        sent = 0
        started = time.monotonic()
        try:
            while sent < total:
                size = min(chunk_size, total - sent)
                frame = f"{size:x}\r\n".encode() + b"x" * size + b"\r\n"
                self.wfile.write(frame)
                sent += size
                delay = started + (sent / rate) - time.monotonic()
                if delay > 0:
                    time.sleep(delay)
            self.wfile.write(b"0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError):
            return


class ProxyHandler(_QuietHandler):
    """Incremental relaying proxy mirroring the planned daemon gateway path."""

    upstream_port = 0

    def do_GET(self) -> None:  # noqa: N802
        conn = http.client.HTTPConnection("127.0.0.1", self.upstream_port, timeout=60)
        try:
            conn.request("GET", self.path, headers={"Accept": "text/event-stream"})
            response = conn.getresponse()
            self.send_response(response.status)
            self.send_header(
                "Content-Type", response.getheader("Content-Type", "application/octet-stream")
            )
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            while True:
                data = response.read(16384)
                if not data:
                    break
                self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError, OSError):
            self.close_connection = True
        finally:
            conn.close()


class _Server:
    def __init__(self, handler: type) -> None:
        self.httpd = _BenchHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def _make_proxy_handler(upstream_port: int) -> type:
    class _BoundProxy(ProxyHandler):
        pass

    _BoundProxy.upstream_port = upstream_port
    return _BoundProxy


def _client_stream(
    port: int,
    total_bytes: int,
    rate: float,
    chunk_size: int,
    timeout: float,
    barrier: threading.Barrier,
    results: List[Optional[Dict[str, Any]]],
    index: int,
) -> None:
    barrier.wait()
    started = time.monotonic()
    first_byte: Optional[float] = None
    received = 0
    error: Optional[str] = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        path = f"/stream?bytes={total_bytes}&rate={rate}&chunk={chunk_size}"
        conn.request("GET", path)
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"unexpected status {response.status}")
        while True:
            data = response.read(chunk_size)
            if not data:
                break
            if first_byte is None:
                first_byte = time.monotonic() - started
            received += len(data)
        conn.close()
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
    finished = time.monotonic()
    results[index] = {
        "bytes": received,
        "ttfb_s": first_byte,
        "duration_s": finished - started,
        "error": error,
    }


def _percentile(values: List[float], pct: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * pct / 100.0
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * weight


def _stats(values: List[float]) -> Dict[str, Optional[float]]:
    if not values:
        return {"avg": None, "p50": None, "p95": None, "max": None}
    return {
        "avg": round(sum(values) / len(values), 4),
        "p50": round(_percentile(values, 50) or 0.0, 4),
        "p95": round(_percentile(values, 95) or 0.0, 4),
        "max": round(max(values), 4),
    }


def _rusage() -> Optional[Dict[str, float]]:
    if resource is None:
        return None
    usage = resource.getrusage(resource.RUSAGE_SELF)
    maxrss = usage.ru_maxrss
    if sys.platform == "darwin":
        maxrss_mb = maxrss / (1024 * 1024)
    else:
        maxrss_mb = maxrss / 1024
    return {
        "cpu_s": usage.ru_utime + usage.ru_stime,
        "maxrss_mb": round(maxrss_mb, 2),
    }


def run_benchmark(
    streams: int = 100,
    bytes_total: int = 1048576,
    rate: float = 1048576.0,
    chunk_size: int = 16384,
    timeout: float = 30.0,
) -> Dict[str, Any]:
    if streams < 1:
        raise ValueError("streams must be >= 1")
    if bytes_total < 1 or rate <= 0 or chunk_size < 1:
        raise ValueError("bytes, rate and chunk size must be positive")

    upstream = _Server(UpstreamHandler)
    proxy = _Server(_make_proxy_handler(upstream.port))
    upstream.start()
    proxy.start()
    try:
        barrier = threading.Barrier(streams + 1)
        results: List[Optional[Dict[str, Any]]] = [None] * streams
        threads = [
            threading.Thread(
                target=_client_stream,
                args=(proxy.port, bytes_total, rate, chunk_size, timeout, barrier, results, index),
                daemon=True,
            )
            for index in range(streams)
        ]
        for thread in threads:
            thread.start()
        usage_before = _rusage()
        wall_start = time.monotonic()
        barrier.wait(timeout=timeout)
        for thread in threads:
            thread.join(timeout=timeout + 10)
        wall = time.monotonic() - wall_start
        usage_after = _rusage()
    finally:
        proxy.stop()
        upstream.stop()

    completed = [item for item in results if item is not None]
    errors = [item["error"] for item in completed if item["error"]]
    missing = streams - len(completed)
    if missing:
        errors.append(f"{missing} client threads did not finish")
    ok = [
        item
        for item in completed
        if item["error"] is None and item["bytes"] == bytes_total
    ]
    wrong_size = [
        item for item in completed if item["error"] is None and item["bytes"] != bytes_total
    ]
    if wrong_size:
        errors.append(f"{len(wrong_size)} streams received an unexpected byte count")

    total_received = sum(item["bytes"] for item in completed)
    ttfb_ms = [item["ttfb_s"] * 1000.0 for item in ok if item["ttfb_s"] is not None]
    duration_ms = [item["duration_s"] * 1000.0 for item in completed]
    cpu_s = None
    maxrss_mb = None
    if usage_before and usage_after:
        cpu_s = round(usage_after["cpu_s"] - usage_before["cpu_s"], 4)
        maxrss_mb = usage_after["maxrss_mb"]
    cpu_utilization_pct = round((cpu_s / wall) * 100.0, 2) if cpu_s is not None and wall > 0 else None
    target_aggregate_mbps = streams * rate / (1024 * 1024)

    return {
        "config": {
            "streams": streams,
            "bytes_per_stream": bytes_total,
            "rate_bytes_per_s": rate,
            "chunk_size": chunk_size,
            "timeout_s": timeout,
        },
        "streams_completed": len(ok),
        "streams_failed": streams - len(ok),
        "errors": errors[:10],
        "wall_seconds": round(wall, 4),
        "total_bytes_received": total_received,
        "aggregate_mbps": round(total_received / (1024 * 1024) / wall, 3) if wall > 0 else None,
        "target_aggregate_mbps": round(target_aggregate_mbps, 3),
        "ttfb_ms": _stats(ttfb_ms),
        "duration_ms": _stats(duration_ms),
        "cpu_seconds": cpu_s,
        "cpu_utilization_pct": cpu_utilization_pct,
        "max_rss_mb": maxrss_mb,
        "platform": {
            "python": platform.python_version(),
            "system": platform.system(),
            "machine": platform.machine(),
        },
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="DearSoft SkillSwitch M0 streaming benchmark")
    parser.add_argument("--streams", type=int, default=100)
    parser.add_argument("--bytes", type=int, default=1048576, help="bytes per stream")
    parser.add_argument("--rate", type=float, default=1048576.0, help="bytes per second per stream")
    parser.add_argument("--chunk-size", type=int, default=16384)
    parser.add_argument("--timeout", type=float, default=30.0)
    parser.add_argument("--json-out", type=str, default="")
    parser.add_argument("--no-warmup", action="store_true")
    parser.add_argument("--quick", action="store_true", help="10 streams x 256 KB smoke run")
    args = parser.parse_args(argv)
    if args.quick:
        args.streams = 10
        args.bytes = 262144
        args.rate = 1048576.0
    if not args.no_warmup:
        run_benchmark(streams=2, bytes_total=65536, rate=2 * 1024 * 1024, chunk_size=8192, timeout=args.timeout)
    result = run_benchmark(
        streams=args.streams,
        bytes_total=args.bytes,
        rate=args.rate,
        chunk_size=args.chunk_size,
        timeout=args.timeout,
    )
    text = json.dumps(result, indent=2)
    if args.json_out:
        output = Path(args.json_out)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if result["streams_failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
