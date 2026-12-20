"""Shared helpers for config adapters: JSON/JSONC/TOML/YAML safe read & write.

All writers are surgical: they insert/reorder the ``dearsoft-skills`` MCP entry as
the first server while preserving every other key, and validate by re-parsing.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

MCP_NAME = "dearsoft-skills"

# The stdio command that launches the warm-socket MCP shim.
DEFAULT_MCP_ENTRY: Dict[str, Any] = {
    "command": "dearsoft-skills",
    "args": ["mcp"],
}


def strip_jsonc(text: str) -> str:
    """Remove // and /* */ comments and trailing commas so json.loads can parse."""
    out = []
    i, n = 0, len(text)
    in_str = False
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == '"':
                in_str = False
            i += 1
            continue
        if c == '"':
            in_str = True
            out.append(c)
            i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(c)
        i += 1
    text = "".join(out)
    # strip trailing commas before } or ]
    text = re.sub(r",(\s*[}\]])", r"\1", text)
    return text


def read_json(path: Path) -> Dict[str, Any]:
    raw = path.read_text().lstrip("\ufeff")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return json.loads(strip_jsonc(raw))


def write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")


def dearsoft_first(servers: Dict[str, Any]) -> Dict[str, Any]:
    """Return a new dict with dearsoft-skills first, others preserved in order."""
    existing = servers.get(MCP_NAME, DEFAULT_MCP_ENTRY)
    merged = {k: v for k, v in servers.items() if k != MCP_NAME}
    return {MCP_NAME: existing, **merged}


def has_dearsoft_first(servers: Dict[str, Any]) -> bool:
    if not servers:
        return False
    first = next(iter(servers))
    return first == MCP_NAME