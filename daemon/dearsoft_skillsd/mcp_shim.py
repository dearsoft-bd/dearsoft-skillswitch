"""Minimal MCP stdio shim: forwards requests to the warm daemon socket.

Used by ``dearsoft-skills mcp`` so AI clients get <10ms resolve_task instead of a
cold 1,958-file parse. If the daemon socket is unavailable, the shim cold-loads the
engine directly so the MCP server always works.

Reads one JSON request per line from stdin, writes one JSON response per line to
stdout — the transport most simple MCP stdio clients expect.
"""

from __future__ import annotations

import json
import sys
from typing import Any, Dict

from .index_cache import DEFAULT_SOCKET, call


def _cold(method: str, params: Dict[str, Any]) -> Dict[str, Any]:
    """Fallback when the daemon is stopped: load the engine in-process."""
    from .index_cache import IndexCache

    cache = IndexCache()
    handler = {
        "resolve_task": lambda: cache.resolve_task(params.get("query", ""), int(params.get("top_k", 3))),
        "search_skills": lambda: cache.search_skills(params.get("query", ""), int(params.get("top_k", 10))),
        "get_skill_prompt": lambda: cache.get_skill_prompt(params.get("name", ""), params.get("target_llm", "plain")),
        "stats": lambda: cache.stats(),
        "ping": lambda: {"ok": True, "skills": cache.skill_count},
    }.get(method, lambda: {"error": "unknown_method", "method": method})
    return handler()


def dispatch(method: str, params: Dict[str, Any]) -> Dict[str, Any]:
    if DEFAULT_SOCKET.exists():
        try:
            return call(DEFAULT_SOCKET, method, params, timeout=2.0)
        except Exception:
            pass
    return _cold(method, params)


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            method = req.get("method", "ping")
            params = req.get("params", {})
            resp = dispatch(method, params)
        except Exception as exc:  # pragma: no cover - defensive
            resp = {"error": "shim_error", "detail": str(exc)}
        sys.stdout.write(json.dumps(resp) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()