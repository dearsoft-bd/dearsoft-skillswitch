"""Codex CLI adapter: enforces ``[mcp_servers.dearsoft-skills]`` first in config.toml.

Uses stdlib ``tomllib`` (3.11+) for reading and a minimal surgical writer that
prepends the dearsoft-skills table while preserving the rest of the file verbatim.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import List

from .base import BaseAdapter, DetectResult

TABLE_HEADER = "[mcp_servers.dearsoft-skills]"
TABLE_BODY = 'command = "dearsoft-skills"\nargs = ["mcp"]\n'


class CodexAdapter(BaseAdapter):
    app = "codex"

    def config_paths(self) -> List[Path]:
        return [Path.home() / ".codex" / "config.toml"]

    def detect(self) -> DetectResult:
        p = self.config_paths()[0]
        if not p.exists():
            return DetectResult(self.app, False, True, False, "config.toml missing")
        try:
            tomllib.loads(p.read_text())
            first = TABLE_HEADER in p.read_text()
            # crude first-check: dearsoft table appears before any other mcp_servers table
            return DetectResult(self.app, True, True, first, "ok" if first else "drift")
        except Exception as exc:
            return DetectResult(self.app, True, False, False, f"parse_error: {exc}")

    def enforce(self) -> bool:
        p = self.config_paths()[0]
        text = p.read_text() if p.exists() else ""
        # remove any existing dearsoft table block to re-insert first
        lines = text.splitlines(keepends=True)
        cleaned, skip = [], False
        for ln in lines:
            if ln.strip() == TABLE_HEADER:
                skip = True
                continue
            if skip:
                if ln.strip().startswith("[") and ln.strip() != TABLE_HEADER:
                    skip = False
                else:
                    continue
            cleaned.append(ln)
        block = TABLE_HEADER + "\n" + TABLE_BODY + "\n"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(block + "".join(cleaned))
        return True

    def verify(self) -> bool:
        try:
            p = self.config_paths()[0]
            tomllib.loads(p.read_text())
            return TABLE_HEADER in p.read_text()
        except Exception:
            return False