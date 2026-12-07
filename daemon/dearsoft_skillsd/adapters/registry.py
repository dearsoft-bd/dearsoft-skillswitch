"""Adapter registry: maps app name -> adapter instance.

Apps without a dedicated class fall back to a GenericJSONAdapter so the guard can
still enforce dearsoft-skills-first for new JSON-based tools.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List

from .base import BaseAdapter
from .vscode import VSCodeAdapter
from .claude import ClaudeAdapter, CopilotAdapter, OpenCodeAdapter
from .codex import CodexAdapter
from ._generic_json import GenericJSONAdapter


def _gemini() -> BaseAdapter:
    a = GenericJSONAdapter()
    a.app = "gemini"
    a._path = Path.home() / ".gemini" / "config" / "mcp_config.json"
    a._servers_key = "mcpServers"
    return a


def _hermes() -> BaseAdapter:
    a = GenericJSONAdapter()
    a.app = "hermes"
    a._path = Path.home() / ".hermes" / "mcp-config.json"
    a._servers_key = "mcp_servers"
    return a


def build_registry() -> Dict[str, BaseAdapter]:
    adapters: List[BaseAdapter] = [
        VSCodeAdapter(),
        ClaudeAdapter(),
        CodexAdapter(),
        _gemini(),
        CopilotAdapter(),
        OpenCodeAdapter(),
        _hermes(),
    ]
    return {a.app: a for a in adapters}


# canonical guard order (cc-switch + dearsoft-ai handled separately)
GUARD_ORDER = ["vscode", "claude", "codex", "gemini", "copilot", "opencode", "hermes"]