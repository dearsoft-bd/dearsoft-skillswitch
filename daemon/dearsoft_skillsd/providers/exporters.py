"""Exporters: push the active provider + fallback chain into target apps.

Invariant: every exported profile keeps the ``dearsoft-skills`` MCP entry **first**,
so provider APIs are only used when local skills cannot solve the task.

Supported export targets: claude, codex, opencode, dearsoft-ai (.env), cc-switch.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..adapters._jsonutil import dearsoft_first, read_json, write_json


def _write_env(path: Path, values: Dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    if path.exists():
        lines = [ln for ln in path.read_text().splitlines()
                 if not any(ln.startswith(k + "=") for k in values)]
    for k, v in values.items():
        lines.append(f"{k}={v}")
    path.write_text("\n".join(lines) + "\n")


def export(app: str, provider: Dict[str, Any], api_key: Optional[str] = None,
           home: Optional[Path] = None) -> Dict[str, Any]:
    """Export ``provider`` to ``app``. Returns a status dict."""
    home = home or Path.home()
    base_url = provider["base_url"]
    model = provider.get("default_model") or ""

    if app == "claude":
        p = home / ".claude.json"
        data = read_json(p) if p.exists() else {}
        servers = data.get("mcpServers", {})
        data["mcpServers"] = dearsoft_first(servers)
        env = data.setdefault("env", {})
        env["DEARSOFT_PROVIDER_BASE_URL"] = base_url
        env["DEARSOFT_PROVIDER_MODEL"] = model
        write_json(p, data)

    elif app == "opencode":
        p = home / ".config" / "opencode" / "opencode.json"
        data = read_json(p) if p.exists() else {}
        mcp = data.get("mcp", {})
        servers = mcp.get("servers", {})
        mcp["servers"] = dearsoft_first(servers)
        data["mcp"] = mcp
        write_json(p, data)

    elif app == "codex":
        p = home / ".codex" / "config.toml"
        text = p.read_text() if p.exists() else ""
        if "dearsoft_provider" not in text:
            block = (
                "\n[dearsoft_provider]\n"
                f'base_url = "{base_url}"\n'
                f'model = "{model}"\n'
            )
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text + block)

    elif app == "dearsoft-ai":
        env_path = home / "dearsoft-ai" / ".env"
        values = {"DEARSOFT_PROVIDER_BASE_URL": base_url, "DEARSOFT_PROVIDER_MODEL": model}
        if api_key:
            values["DEARSOFT_PROVIDER_API_KEY"] = api_key
        _write_env(env_path, values)

    elif app == "cc-switch":
        # CC-Switch uses SQLite; a safe JSON mirror is written for the GUI to import.
        p = home / ".cc-switch" / "providers-export.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        existing = json.loads(p.read_text()) if p.exists() else {}
        existing[provider["id"]] = {"base_url": base_url, "model": model}
        p.write_text(json.dumps(existing, indent=2) + "\n")

    else:
        return {"app": app, "ok": False, "detail": "unsupported_app"}

    return {"app": app, "ok": True, "detail": "exported"}


def export_to_apps(provider: Dict[str, Any], apps: List[str], api_key: Optional[str] = None,
                   home: Optional[Path] = None) -> Dict[str, Any]:
    return {app: export(app, provider, api_key=api_key, home=home) for app in apps}