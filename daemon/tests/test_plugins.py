from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.plugins import (  # noqa: E402
    PLUGIN_APPS,
    PluginError,
    PluginService,
    _default_runner,
)


class FakeRunner:
    def __init__(self):
        self.calls = []
        self.fail = False

    def __call__(self, command, timeout):
        self.calls.append({"command": list(command), "timeout": timeout})
        if "list" in command:
            if command[0] == "claude":
                return {
                    "returncode": 0,
                    "stdout": json.dumps(
                        [
                            {
                                "id": "plugin-one",
                                "name": "Plugin One",
                                "version": "1.2.0",
                                "description": "Useful plugin",
                                "enabled": True,
                            }
                        ]
                    ),
                    "stderr": "",
                }
            return {"returncode": 0, "stdout": "[]", "stderr": ""}
        if self.fail:
            return {"returncode": 2, "stdout": "", "stderr": "boom"}
        return {"returncode": 0, "stdout": "done", "stderr": ""}


def test_plugin_commands_and_validation():
    service = PluginService()
    assert set(PLUGIN_APPS) == {
        "claude",
        "codex",
        "grokbuild",
        "openclaw",
        "pi",
        "mcode",
        "agy",
    }
    assert service.build_list_command("claude") == [
        "claude",
        "plugin",
        "list",
        "--json",
    ]
    assert service.build_list_command("openclaw") == [
        "openclaw",
        "plugins",
        "list",
        "--json",
    ]
    assert service.build_action_command("codex", "install", "my-plugin") == [
        "codex",
        "plugin",
        "install",
        "my-plugin",
    ]
    with pytest.raises(PluginError):
        service.build_action_command("claude", "rm", "x")
    with pytest.raises(PluginError):
        service.build_action_command("claude", "install", "--force")
    with pytest.raises(PluginError):
        service.build_action_command("claude", "install", "")
    with pytest.raises(PluginError):
        service.build_list_command("nope")


def test_parse_plugins_variants():
    parsed = PluginService.parse_plugins(
        json.dumps(
            {
                "plugins": [
                    {"id": "a", "name": "Alpha", "status": "enabled", "version": "1"},
                    {"name": "Beta", "enabled": False, "description": "B"},
                    "gamma",
                    {"version": "no-id"},
                ]
            }
        ),
        app_id="claude",
    )
    assert [item["id"] for item in parsed] == ["a", "Beta", "gamma"]
    assert parsed[0]["enabled"] is True
    assert parsed[1]["enabled"] is False
    assert parsed[1]["app_id"] == "claude"
    assert parsed[2]["status"] == "enabled"
    assert PluginService.parse_plugins("", app_id="claude") == []
    lines = PluginService.parse_plugins("one\ntwo\n", app_id="codex")
    assert [item["id"] for item in lines] == ["one", "two"]


def test_list_plugins_actions_and_cli_status():
    runner = FakeRunner()
    service = PluginService(
        runner=runner,
        which=lambda binary: "/usr/bin/claude" if binary == "claude" else None,
        timeout=30.0,
    )
    listed = service.list_plugins("claude")
    assert listed["ok"] is True
    assert listed["app_id"] == "claude"
    assert listed["plugins"][0]["id"] == "plugin-one"
    assert listed["plugins"][0]["version"] == "1.2.0"
    assert runner.calls[0]["command"] == ["claude", "plugin", "list", "--json"]
    assert runner.calls[0]["timeout"] == 30.0

    status = service.cli_status()
    by_app = {item["app_id"]: item for item in status}
    assert by_app["claude"]["installed"] is True
    assert by_app["claude"]["path"] == "/usr/bin/claude"
    assert by_app["codex"]["installed"] is False

    all_listed = service.list_all()
    assert len(all_listed["apps"]) == 7
    assert all_listed["apps"][0]["app_id"] == "claude"
    assert all_listed["apps"][0]["cli_installed"] is True
    assert all_listed["apps"][1]["cli_installed"] is False

    installed = service.run_action("claude", "install", "plugin-two")
    assert installed["ok"] is True
    assert installed["target"] == "plugin-two"
    assert runner.calls[-1]["command"] == ["claude", "plugin", "install", "plugin-two"]

    runner.fail = True
    failed = service.run_action("claude", "disable", "plugin-one")
    assert failed["ok"] is False
    assert failed["returncode"] == 2
    assert "boom" in failed["stderr"]
    with pytest.raises(PluginError):
        service.run_action("claude", "bad", "x")
    with pytest.raises(PluginError):
        service.run_action("claude", "install", "-x")


def test_cli_missing_and_default_runner():
    service = PluginService(
        runner=lambda command, timeout: {"returncode": 127, "stdout": "", "stderr": "cli_not_found", "error": "cli_not_found"},
        which=lambda binary: None,
    )
    missing = service.list_plugins("codex")
    assert missing["ok"] is False
    assert missing["error"] == "cli_not_found"
    action = service.run_action("codex", "enable", "p1")
    assert action["ok"] is False
    assert action["error"] == "cli_not_found"

    result = _default_runner(["definitely-not-a-real-binary-xyz"], 1.0)
    assert result["returncode"] == 127
    assert result["error"] == "cli_not_found"
