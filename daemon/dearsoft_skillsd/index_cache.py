"""Warm in-memory skill index with mtime-signature invalidation + Unix-socket RPC.

The daemon keeps the (1,958+) skill index hot in RAM so that MCP ``resolve_task`` /
``search_skills`` / ``get_skill_prompt`` calls are answered in <10ms instead of
re-parsing every ``SKILL.md`` on each tool spawn.

A thin stdio shim (``dearsoft-skills mcp``) connects to the Unix socket and forwards
requests here; if the daemon is stopped the shim falls back to a cold load.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Reuse the engine's zero-dependency core + router.
try:  # pragma: no cover - import path depends on deployment
    from hub.core import SkillsHub, get_default_skills_dirs  # type: ignore
    from hub.router import resolve_task as _engine_resolve_task  # type: ignore
except Exception:  # pragma: no cover - allow running from source tree
    import sys

    _ENGINE = Path.home() / "projects" / "dearsoft-skills-engine"
    if _ENGINE.exists():
        sys.path.insert(0, str(_ENGINE))
    from hub.core import SkillsHub, get_default_skills_dirs  # type: ignore
    from hub.router import resolve_task as _engine_resolve_task  # type: ignore


DEFAULT_SOCKET = Path(
    os.environ.get("DEARSOFT_SKILLS_SOCKET", f"/run/user/{os.getuid()}/dearsoft-skills.sock")
)


def _signature(skills_dirs: List[Path]) -> Tuple[int, int]:
    """Cheap signature of the skills tree: (count, latest mtime).

    Used to invalidate the warm index only when files actually change.
    """
    count = 0
    latest = 0.0
    for d in skills_dirs:
        if not d.exists():
            continue
        for p in d.rglob("SKILL.md"):
            count += 1
            try:
                latest = max(latest, p.stat().st_mtime)
            except OSError:
                pass
    return count, int(latest)


class IndexCache:
    """Holds a warm SkillsHub + SkillRouter, rebuilt only on signature change."""

    def __init__(self, skills_dirs: Optional[List[Path]] = None) -> None:
        self._dirs = skills_dirs or get_default_skills_dirs()
        self._lock = threading.RLock()
        self._hub: Optional[SkillsHub] = None
        self._sig: Optional[Tuple[int, int]] = None
        self._built_at = 0.0

    # -- index lifecycle -------------------------------------------------
    def _ensure(self) -> None:
        sig = _signature(self._dirs)
        with self._lock:
            if self._hub is None or sig != self._sig:
                hub = SkillsHub(skills_dir=self._dirs[0])
                hub.reload()
                self._hub = hub
                self._sig = sig
                self._built_at = time.time()

    @property
    def signature(self) -> Tuple[int, int]:
        self._ensure()
        return self._sig  # type: ignore[return-value]

    @property
    def built_at(self) -> float:
        return self._built_at

    @property
    def skill_count(self) -> int:
        self._ensure()
        return self._sig[0] if self._sig else 0

    # -- RPC methods -----------------------------------------------------
    def resolve_task(self, query: str, top_k: int = 3) -> Dict[str, Any]:
        self._ensure()
        decision = _engine_resolve_task(query, self._hub, top_k)
        return decision.to_dict() if hasattr(decision, "to_dict") else dict(decision)

    def search_skills(self, query: str, top_k: int = 10) -> List[Dict[str, Any]]:
        self._ensure()
        results = self._hub.search(query)[:top_k]  # type: ignore[union-attr]
        return [r.to_dict() if hasattr(r, "to_dict") else dict(r) for r in results]

    def get_skill_prompt(self, name: str, target_llm: str = "plain") -> Dict[str, Any]:
        self._ensure()
        skill = self._hub.get_skill(name)  # type: ignore[union-attr]
        if skill is None:
            return {"error": "skill_not_found", "name": name}
        return {"name": name, "prompt": skill.to_system_prompt(target_llm)}

    def stats(self) -> Dict[str, Any]:
        return {
            "skills": self.skill_count,
            "signature": list(self.signature),
            "built_at": self.built_at,
            "socket": str(DEFAULT_SOCKET),
        }


# -- Unix-socket RPC server -------------------------------------------------

_HANDLERS = {
    "resolve_task": lambda c, p: c.resolve_task(p.get("query", ""), int(p.get("top_k", 3))),
    "search_skills": lambda c, p: c.search_skills(p.get("query", ""), int(p.get("top_k", 10))),
    "get_skill_prompt": lambda c, p: c.get_skill_prompt(p.get("name", ""), p.get("target_llm", "plain")),
    "stats": lambda c, p: c.stats(),
    "ping": lambda c, p: {"ok": True, "skills": c.skill_count},
}


def serve(cache: IndexCache, socket_path: Path = DEFAULT_SOCKET, ready: Optional[Any] = None) -> None:
    """Blocking Unix-socket server. Each request is a single JSON line.

    ``ready`` may be a callable or a ``threading.Event`` that is set once listening.
    """
    socket_path.parent.mkdir(parents=True, exist_ok=True)
    if socket_path.exists():
        socket_path.unlink()
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(socket_path))
    os.chmod(socket_path, 0o600)
    srv.listen(64)
    if ready is not None:
        ready.set() if hasattr(ready, "set") else ready()

    while True:
        conn, _ = srv.accept()
        with conn:
            buf = b""
            while b"\n" not in buf:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf += chunk
            line, _, _ = buf.partition(b"\n")
            try:
                req = json.loads(line or b"{}")
                method = req.get("method", "ping")
                handler = _HANDLERS.get(method, _HANDLERS["ping"])
                resp = handler(cache, req.get("params", {}))
            except Exception as exc:  # pragma: no cover - defensive
                resp = {"error": "rpc_error", "detail": str(exc)}
            conn.sendall((json.dumps(resp) + "\n").encode())


def call(socket_path: Path, method: str, params: Optional[Dict[str, Any]] = None, timeout: float = 5.0) -> Dict[str, Any]:
    """Client helper used by the stdio shim and tests."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    s.connect(str(socket_path))
    s.sendall((json.dumps({"method": method, "params": params or {}}) + "\n").encode())
    buf = b""
    while b"\n" not in buf:
        chunk = s.recv(65536)
        if not chunk:
            break
        buf += chunk
    s.close()
    return json.loads(buf.partition(b"\n")[0] or b"{}")