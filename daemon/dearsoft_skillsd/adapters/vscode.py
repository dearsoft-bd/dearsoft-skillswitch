"""VS Code adapter: enforces ``dearsoft-skills`` first in mcp.json (user + profiles).

Config: ``~/.config/Code/User/mcp.json`` with ``{"servers": {...}}``.
Global rule: ``~/.config/Code/User/prompts/dearsoft-auto-skill-loop.instructions.md``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import List

from .base import BaseAdapter, DetectResult
from ._jsonutil import dearsoft_first, has_dearsoft_first, read_json, write_json

AUTO_SKILL_LOOP = """---
description: DearSoft Auto-Skill-Loop (Zero-Token-First + Auto-Upsert)
applyTo: '**'
---
Follow this 3-step loop on every task:
1. Zero-Token Local Skills First: call `dearsoft-skills` `resolve_task`. If `mode == "local_skill"`, follow the matched skill and run bundled scripts directly.
2. Provider Help Only When Needed: `provider_with_skills` → pass matched skills as compact context; `provider_needed` → use active provider.
3. Auto-Test & Upsert: after a new reusable task, call `upsert_skill` to smoke-test and sync across all agents.
"""


class VSCodeAdapter(BaseAdapter):
    app = "vscode"

    def config_paths(self) -> List[Path]:
        return [Path.home() / ".config" / "Code" / "User" / "mcp.json"]

    def _prompt_path(self) -> Path:
        return Path.home() / ".config" / "Code" / "User" / "prompts" / "dearsoft-auto-skill-loop.instructions.md"

    def detect(self) -> DetectResult:
        p = self.config_paths()[0]
        if not p.exists():
            return DetectResult(self.app, False, True, False, "mcp.json missing")
        try:
            data = read_json(p)
            servers = data.get("servers", {})
            first = has_dearsoft_first(servers)
            return DetectResult(self.app, True, True, first, "ok" if first else "drift")
        except Exception as exc:
            return DetectResult(self.app, True, False, False, f"parse_error: {exc}")

    def enforce(self) -> bool:
        p = self.config_paths()[0]
        data = read_json(p) if p.exists() else {}
        servers = data.get("servers", {})
        data["servers"] = dearsoft_first(servers)
        write_json(p, data)
        # global auto-skill-loop rule
        prompt = self._prompt_path()
        if not prompt.exists():
            prompt.parent.mkdir(parents=True, exist_ok=True)
            prompt.write_text(AUTO_SKILL_LOOP)
        return True

    def verify(self) -> bool:
        try:
            data = read_json(self.config_paths()[0])
            return has_dearsoft_first(data.get("servers", {}))
        except Exception:
            return False