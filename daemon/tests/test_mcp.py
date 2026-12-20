from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.config_engine import TomlDocument  # noqa: E402
from dearsoft_skillsd.mcp import (  # noqa: E402
    MCP_SYNC_APPS,
    MCP_TEMPLATES,
    McpService,
)
from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.writers.yaml_lite import parse_top_level_section  # noqa: E402


class MemoryVault:
    def __init__(self):
        self.values = {}

    def set_secret(self, ref, value):
        self.values[ref] = value

    def get_secret(self, ref):
        return self.values.get(ref)

    def delete_secret(self, ref):
        self.values.pop(ref, None)


def make_service(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    service = McpService(
        store,
        vault=vault,
        home=home,
        platform="linux",
        env={},
        backup_root=tmp_path / "backups",
    )
    return store, vault, home, service


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_mcp_store_secrets_bindings_and_templates(tmp_path):
    store, vault, home, service = make_service(tmp_path)
    assert len(MCP_TEMPLATES) == 5
    assert set(MCP_SYNC_APPS) == {
        "claude",
        "codex",
        "gemini",
        "grokbuild",
        "opencode",
        "hermes",
        "pi",
        "mcode",
    }
    with pytest.raises(ValueError):
        service.create_server({"name": "bad name", "command": "uvx"})
    with pytest.raises(ValueError):
        service.create_server({"name": "nostdio", "transport": "stdio"})
    with pytest.raises(ValueError):
        service.create_server({"name": "badurl", "transport": "http", "url": "ftp://x"})

    server = service.create_server(
        {
            "name": "fetch",
            "transport": "stdio",
            "command": "uvx",
            "args": ["mcp-server-fetch"],
            "env": {"DEBUG": "1", "GITHUB_TOKEN": "secret-token-123"},
            "description": "Fetch pages",
            "tags": ["web", "web"],
        }
    )
    server_id = server["id"]
    assert server["env"] == {"DEBUG": "1"}
    assert server["env_secret_keys"] == ["GITHUB_TOKEN"]
    assert server["tags"] == ["web"]
    with store._lock:
        row = store._conn.execute(
            "SELECT config_json FROM mcp_servers WHERE id=?", (server_id,)
        ).fetchone()
    assert "secret-token-123" not in row["config_json"]
    assert vault.get_secret(f"mcp/{server_id}/env/GITHUB_TOKEN") == "secret-token-123"
    resolved = service._row_to_server(
        service.get_server_row(server_id), resolve_secrets=True
    )
    assert resolved["env"]["GITHUB_TOKEN"] == "secret-token-123"

    remote = service.create_server(
        {
            "name": "docs-remote",
            "transport": "http",
            "url": "https://mcp.example/sse",
            "headers": {"Authorization": "Bearer top-secret"},
        }
    )
    assert remote["headers"] == {}
    assert remote["header_secret_keys"] == ["Authorization"]
    assert vault.get_secret(f"mcp/{remote['id']}/headers/Authorization") == "Bearer top-secret"

    bindings = service.set_bindings(server_id, {"claude": True, "gemini": True})
    assert bindings["claude"]["enabled"] is True
    assert bindings["codex"]["enabled"] is False
    with pytest.raises(ValueError):
        service.set_bindings(server_id, {"unknown": True})
    with pytest.raises(ValueError):
        service.set_bindings(server_id, {"claude": "yes"})

    updated = service.update_server(
        server_id,
        {"args": ["mcp-server-fetch", "--ignore-robots"]},
    )
    assert updated["args"] == ["mcp-server-fetch", "--ignore-robots"]
    assert updated["env_secret_keys"] == ["GITHUB_TOKEN"]
    listed = service.list_servers()
    assert len(listed) == 2
    assert listed[0]["bindings"]["claude"]["enabled"] in (True, False)


def test_mcp_parse_json_toml_and_opencode(tmp_path):
    store, vault, home, service = make_service(tmp_path)
    parsed = McpService.parse_config(
        json.dumps(
            {
                "mcpServers": {
                    "fetch": {
                        "command": "uvx",
                        "args": ["mcp-server-fetch"],
                        "env": {"A": "B"},
                    }
                }
            }
        )
    )
    assert parsed[0]["name"] == "fetch"
    assert parsed[0]["command"] == "uvx"
    assert parsed[0]["args"] == ["mcp-server-fetch"]
    assert parsed[0]["env"] == {"A": "B"}

    toml_text = (
        '[mcp_servers.time]\n'
        'command = "uvx"\n'
        'args = ["mcp-server-time"]\n'
        '[mcp_servers.time.env]\n'
        'TZ = "UTC"\n'
    )
    toml_parsed = McpService.parse_config(toml_text)
    assert toml_parsed[0]["name"] == "time"
    assert toml_parsed[0]["env"] == {"TZ": "UTC"}

    opencode = McpService.parse_config(
        json.dumps(
            {
                "mcp": {
                    "local-one": {
                        "type": "local",
                        "command": ["npx", "-y", "some-mcp"],
                        "environment": {"X": "1"},
                    },
                    "remote-one": {
                        "type": "remote",
                        "url": "https://remote.example/mcp",
                        "headers": {"X-Key": "v"},
                    },
                }
            }
        )
    )
    by_name = {item["name"]: item for item in opencode}
    assert by_name["local-one"]["command"] == "npx"
    assert by_name["local-one"]["args"] == ["-y", "some-mcp"]
    assert by_name["local-one"]["env"] == {"X": "1"}
    assert by_name["remote-one"]["transport"] == "http"
    assert by_name["remote-one"]["url"] == "https://remote.example/mcp"

    with pytest.raises(ValueError):
        McpService.parse_config("not json or toml")


def test_mcp_sync_all_eight_apps_preserves_and_removes(tmp_path):
    store, vault, home, service = make_service(tmp_path)
    claude_path = home / ".claude.json"
    claude_path.write_text(
        json.dumps(
            {
                "permissions": {"keep": True},
                "mcpServers": {
                    "existing": {"command": "existing-cmd", "args": []}
                },
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    fetch = service.create_server(
        {
            "name": "fetch",
            "transport": "stdio",
            "command": "uvx",
            "args": ["mcp-server-fetch"],
            "env": {"DEBUG": "1", "GITHUB_TOKEN": "secret-token-123"},
        }
    )
    remote = service.create_server(
        {
            "name": "docs-remote",
            "transport": "sse",
            "url": "https://mcp.example/sse",
            "headers": {"Authorization": "Bearer top-secret"},
        }
    )
    all_bindings = {app_id: True for app_id in MCP_SYNC_APPS}
    service.set_bindings(fetch["id"], all_bindings)
    service.set_bindings(remote["id"], {"claude": True, "opencode": True})
    result = service.sync_all()
    assert result["ok"] is True
    assert all(item["ok"] for item in result["results"].values())

    claude_data = read_json(home / ".claude.json")
    assert claude_data["permissions"] == {"keep": True}
    assert "existing" in claude_data["mcpServers"]
    fetch_entry = claude_data["mcpServers"]["fetch"]
    assert fetch_entry["command"] == "uvx"
    assert fetch_entry["env"] == {"DEBUG": "1", "GITHUB_TOKEN": "secret-token-123"}
    remote_entry = claude_data["mcpServers"]["docs-remote"]
    assert remote_entry["type"] == "sse"
    assert remote_entry["url"] == "https://mcp.example/sse"
    assert remote_entry["headers"] == {"Authorization": "Bearer top-secret"}

    gemini_data = read_json(home / ".gemini" / "settings.json")
    assert "fetch" in gemini_data["mcpServers"]
    pi_data = read_json(home / ".pi" / "agent" / "mcp.json")
    assert "fetch" in pi_data["mcpServers"]
    mcode_data = read_json(home / ".minimax" / "mcp.json")
    assert "fetch" in mcode_data["mcpServers"]

    opencode_data = read_json(home / ".config" / "opencode" / "opencode.json")
    oc_fetch = opencode_data["mcp"]["fetch"]
    assert oc_fetch["type"] == "local"
    assert oc_fetch["command"] == ["uvx", "mcp-server-fetch"]
    assert oc_fetch["environment"]["GITHUB_TOKEN"] == "secret-token-123"
    assert opencode_data["mcp"]["docs-remote"]["type"] == "remote"

    codex_doc = TomlDocument((home / ".codex" / "config.toml").read_text(encoding="utf-8"))
    assert codex_doc.get_value("mcp_servers.fetch", "command") == "uvx"
    assert codex_doc.get_value("mcp_servers.fetch", "args") == ["mcp-server-fetch"]
    assert codex_doc.get_value("mcp_servers.fetch.env", "GITHUB_TOKEN") == "secret-token-123"
    grok_doc = TomlDocument((home / ".grok" / "config.toml").read_text(encoding="utf-8"))
    assert grok_doc.get_value("mcp_servers.fetch", "command") == "uvx"

    yaml_text = (home / ".hermes" / "config.yaml").read_text(encoding="utf-8")
    yaml_section = parse_top_level_section(yaml_text, "mcp_servers")
    assert yaml_section["fetch"]["command"] == "uvx"
    assert yaml_section["fetch"]["env"]["GITHUB_TOKEN"] == "secret-token-123"

    # Re-sync is a no-op (no rewrite churn) for the JSON app.
    second = service.sync_app("claude")
    assert second["written"] is False

    # Disabling a binding removes only the managed server.
    service.set_bindings(fetch["id"], {"gemini": False, "codex": False})
    disabled = service.sync_server(fetch["id"])
    assert disabled["ok"] is True
    gemini_after = read_json(home / ".gemini" / "settings.json")
    assert "fetch" not in (gemini_after.get("mcpServers") or {})
    codex_after = TomlDocument(
        (home / ".codex" / "config.toml").read_text(encoding="utf-8")
    )
    assert "mcp_servers.fetch" not in codex_after.section_names()

    # Deleting removes it from every remaining app and saves existing entries.
    service.delete_server(fetch["id"])
    claude_after = read_json(home / ".claude.json")
    assert "fetch" not in claude_after["mcpServers"]
    assert "existing" in claude_after["mcpServers"]
    assert claude_after["permissions"] == {"keep": True}
    assert "fetch" not in read_json(home / ".pi" / "agent" / "mcp.json")["mcpServers"]

    # Sync error is recorded without aborting other apps when JSON is broken.
    bad_path = home / ".gemini" / "settings.json"
    bad_path.write_text("{broken json", encoding="utf-8")
    failed = service.sync_app("gemini")
    assert failed["ok"] is False
    assert "invalid JSON" in failed["error"]
    bindings_after = service.get_bindings(remote["id"])
    assert bindings_after["claude"]["enabled"] is True


def test_mcp_scan_import_and_test_server(tmp_path):
    store, vault, home, service = make_service(tmp_path)
    claude_path = home / ".claude.json"
    claude_path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "uno": {
                        "command": "uvx",
                        "args": ["uno-mcp"],
                        "env": {"API_TOKEN": "import-secret-value"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    scan = service.scan_app("claude")
    assert scan["managed"] == []
    assert scan["unmanaged"][0]["name"] == "uno"
    assert scan["unmanaged"][0]["config"]["env"]["API_TOKEN"] == "••••••"
    all_scan = service.scan_all()
    assert len(all_scan["apps"]) == 8

    imported = service.import_from_app("claude", ["uno"])
    assert imported["ok"] is True
    assert len(imported["created"]) == 1
    created = imported["created"][0]
    assert created["name"] == "uno"
    with store._lock:
        row = store._conn.execute(
            "SELECT config_json FROM mcp_servers WHERE id=?", (created["id"],)
        ).fetchone()
    assert "import-secret-value" not in row["config_json"]
    assert vault.get_secret(f"mcp/{created['id']}/env/API_TOKEN") == "import-secret-value"
    scan_after = service.scan_app("claude")
    assert "uno" in scan_after["managed"]
    assert scan_after["unmanaged"] == []
    assert "import-secret-value" in claude_path.read_text(encoding="utf-8")

    stdio = service.create_server(
        {
            "name": "missing-cmd",
            "transport": "stdio",
            "command": "definitely-not-a-real-command-xyz",
        }
    )
    tested = service.test_server(stdio["id"])
    assert tested["ok"] is False
    assert "not found" in tested["detail"]
    probed = service.test_server(
        stdio["id"], probe=lambda server, timeout: (True, "fake reachable")
    )
    assert probed["ok"] is True
    assert probed["detail"] == "fake reachable"
