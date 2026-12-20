"""VS Code adapter: enforces ``dearsoft-skills`` first in mcp.json (user + profiles).

Config: ``~/.config/Code/User/mcp.json`` with ``{"servers": {...}}``.

Copilot keeps customizations in ``~/.copilot/instructions`` and fails to
migrate when a same-named copy exists in VS Code's prompts folder, so this
adapter never writes that file: it retires any copy the engine wrote earlier.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import List

from .base import BaseAdapter, DetectResult
from ._jsonutil import dearsoft_first, has_dearsoft_first, read_json, write_json

class VSCodeAdapter(BaseAdapter):
    app = "vscode"

    def config_paths(self) -> List[Path]:
        return [Path.home() / ".config" / "Code" / "User" / "mcp.json"]

    def _retire_duplicate_prompt(self) -> None:
        prompt = Path.home() / ".config" / "Code" / "User" / "prompts" / "dearsoft-auto-skill-loop.instructions.md"
        if not prompt.is_file():
            return
        try:
            body = prompt.read_text(encoding="utf-8")
        except OSError:
            return
        if "DearSoft Auto-Skill-Loop" not in body:
            return  # user-authored rule with the same name: never touch it
        canonical = Path.home() / ".copilot" / "instructions" / "dearsoft-auto-skill-loop.instructions.md"
        if not canonical.exists() and canonical.parent.parent.is_dir():
            canonical.parent.mkdir(parents=True, exist_ok=True)
            prompt.replace(canonical)
            return
        target = prompt.with_name(prompt.name + ".retired.bak")
        index = 1
        while target.exists():
            target = prompt.with_name(f"{prompt.name}.retired-{index}.bak")
            index += 1
        prompt.replace(target)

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
        if p.exists():
            try:
                data = read_json(p)
            except Exception:
                try:
                    sidecar = p.with_name(p.name + ".unreadable.bak")
                    if not sidecar.exists():
                        sidecar.write_text(
                            p.read_text(encoding="utf-8", errors="replace"),
                            encoding="utf-8",
                        )
                except OSError:
                    pass
                data = {}
        else:
            data = {}
        servers = data.get("servers", {}) if isinstance(data, dict) else {}
        data = data if isinstance(data, dict) else {}
        data["servers"] = dearsoft_first(servers)
        write_json(p, data)
        # never recreate the rule Copilot migrates; retire our old copy if present
        self._retire_duplicate_prompt()
        return True

    def verify(self) -> bool:
        try:
            data = read_json(self.config_paths()[0])
            return has_dearsoft_first(data.get("servers", {}))
        except Exception:
            return False