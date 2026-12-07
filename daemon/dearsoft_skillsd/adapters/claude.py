"""Concrete JSON-config adapters (claude, copilot, opencode)."""

from __future__ import annotations

from pathlib import Path

from ._generic_json import GenericJSONAdapter


class ClaudeAdapter(GenericJSONAdapter):
    app = "claude"
    _path = Path.home() / ".claude.json"
    _servers_key = "mcpServers"


class CopilotAdapter(GenericJSONAdapter):
    app = "copilot"
    _path = Path.home() / ".copilot" / "mcp-config.json"
    _servers_key = "mcpServers"


class OpenCodeAdapter(GenericJSONAdapter):
    app = "opencode"
    _path = Path.home() / ".config" / "opencode" / "opencode.json"
    _servers_key = "mcp.servers"