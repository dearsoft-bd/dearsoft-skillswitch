"""Generic JSON-config adapter for apps that store ``{"mcpServers": {...}}`` or
``{"servers": {...}}`` or ``{"mcp": {"servers": {...}}}`` (claude, copilot, opencode).

Subclasses set ``app``, ``_path`` and ``_servers_key`` (the dotted path to the
servers map, e.g. ``"mcpServers"`` or ``"mcp.servers"``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from .base import BaseAdapter, DetectResult
from ._jsonutil import dearsoft_first, has_dearsoft_first, read_json, write_json


def _get_path(data: Dict[str, Any], dotted: str) -> Dict[str, Any]:
    node: Any = data
    for part in dotted.split("."):
        if not isinstance(node, dict):
            node = {}
            break
        node = node.get(part, {})
    return node if isinstance(node, dict) else {}


def _set_path(data: Dict[str, Any], dotted: str, value: Dict[str, Any]) -> None:
    parts = dotted.split(".")
    node = data
    for part in parts[:-1]:
        nxt = node.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            node[part] = nxt
        node = nxt
    node[parts[-1]] = value


class GenericJSONAdapter(BaseAdapter):
    app = "generic"
    _path: Path = Path()
    _servers_key: str = "mcpServers"

    def config_paths(self) -> List[Path]:
        return [self._path]

    def detect(self) -> DetectResult:
        p = self._path
        if not p.exists():
            return DetectResult(self.app, False, True, False, "config missing")
        try:
            data = read_json(p)
            servers = _get_path(data, self._servers_key)
            first = has_dearsoft_first(servers)
            return DetectResult(self.app, True, True, first, "ok" if first else "drift")
        except Exception as exc:
            return DetectResult(self.app, True, False, False, f"parse_error: {exc}")

    def enforce(self) -> bool:
        p = self._path
        data = read_json(p) if p.exists() else {}
        servers = _get_path(data, self._servers_key)
        _set_path(data, self._servers_key, dearsoft_first(servers))
        write_json(p, data)
        return True

    def verify(self) -> bool:
        try:
            data = read_json(self._path)
            return has_dearsoft_first(_get_path(data, self._servers_key))
        except Exception:
            return False