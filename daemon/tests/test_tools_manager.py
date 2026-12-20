from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.tools_manager import ToolsError, ToolsService  # noqa: E402

import pytest  # noqa: E402


def make_service(env=None, installed=None, versions=None, duplicates=None, calls=None):
    installed = installed or {}
    versions = versions or {}
    duplicates = duplicates or {}
    calls = calls if calls is not None else []

    def which(binary):
        return installed.get(binary)

    def path_scan(binary):
        if binary in duplicates:
            return list(duplicates[binary])
        return [installed[binary]] if binary in installed else []

    def runner(argv, timeout):
        calls.append((list(argv), timeout))
        binary = Path(argv[0]).name
        if argv[0] in versions:
            return versions[argv[0]]
        if binary in versions:
            return versions[binary]
        return 0, "1.0.0", ""

    return ToolsService(runner=runner, which=which, path_scan=path_scan, env=env or {}), calls


def test_list_tools_detects_versions_duplicates_and_node():
    service, _calls = make_service(
        env={"PATH": "/usr/bin:/usr/local/bin"},
        installed={
            "claude": "/usr/bin/claude",
            "codex": "/usr/bin/codex",
            "node": "/usr/bin/node",
            "npm": "/usr/bin/npm",
        },
        versions={
            "/usr/bin/claude": (0, "2.1.0 (Claude Code)\nextra", ""),
            "/usr/bin/codex": (0, "codex 0.5.0\n", ""),
            "/usr/bin/node": (0, "v20.11.0\n", ""),
            "/usr/bin/npm": (0, "10.8.1\n", ""),
        },
        duplicates={
            "codex": ["/usr/bin/codex", "/usr/local/bin/codex"],
        },
    )
    report = service.list_tools()
    assert report["ok"] is True
    tools = {item["id"]: item for item in report["tools"]}
    assert len(report["tools"]) == 20
    assert tools["claude"]["installed"] is True
    assert tools["claude"]["path"] == "/usr/bin/claude"
    assert tools["claude"]["version"].startswith("2.1.0")
    assert tools["claude"]["version_ok"] is True
    assert tools["claude"]["install_supported"] is True
    assert tools["claude"]["duplicate_warning"] is False
    assert tools["codex"]["duplicate_warning"] is True
    assert tools["codex"]["duplicate_locations"] == ["/usr/bin/codex", "/usr/local/bin/codex"]
    assert tools["codex"]["install_hint"] == "npm install -g @openai/codex"
    assert tools["hermes"]["installed"] is False
    assert tools["hermes"]["path"] == ""
    assert tools["hermes"]["version"] == ""
    assert tools["hermes"]["install_supported"] is False
    assert report["node"] == {
        "installed": True,
        "path": "/usr/bin/node",
        "version": "v20.11.0",
        "ok": True,
        "minimum": "18.0.0",
    }
    assert report["summary"] == {
        "total": 20,
        "installed": 4,
        "missing": 16,
        "duplicate_warnings": 1,
    }


def test_list_tools_reports_old_node_and_version_failure():
    service, _calls = make_service(
        installed={"node": "/opt/node", "codex": "/opt/codex"},
        versions={
            "/opt/node": (0, "v16.20.2", ""),
            "/opt/codex": (1, "", "boom"),
        },
    )
    report = service.list_tools()
    tools = {item["id"]: item for item in report["tools"]}
    assert report["node"]["installed"] is True
    assert report["node"]["ok"] is False
    assert report["node"]["minimum"] == "18.0.0"
    assert tools["codex"]["installed"] is True
    assert tools["codex"]["version"] == "boom"
    assert tools["codex"]["version_ok"] is False


def test_run_action_whitelisted_argv_and_validation():
    calls = []
    service, _ = make_service(
        installed={"npm": "/usr/bin/npm"},
        calls=calls,
    )

    with pytest.raises(ToolsError):
        service.run_action("nope", {"action": "install", "confirm": True})
    with pytest.raises(ToolsError):
        service.run_action("claude", {"action": "install"})
    with pytest.raises(ToolsError):
        service.run_action("claude", {"action": "install", "confirm": False})
    with pytest.raises(ToolsError):
        service.run_action("claude", {"action": "delete", "confirm": True})
    with pytest.raises(ToolsError):
        service.run_action("claude", ["bad"])
    with pytest.raises(ToolsError):
        service.run_action("hermes", {"action": "install", "confirm": True})
    with pytest.raises(ToolsError):
        service.run_action("node", {"action": "install", "confirm": True})

    result = service.run_action("claude", {"action": "install", "confirm": True})
    assert result["ok"] is True
    assert result["argv"] == ["/usr/bin/npm", "install", "-g", "@anthropic-ai/claude-code"]
    assert result["returncode"] == 0
    assert calls[-1][0] == result["argv"]
    assert calls[-1][1] == 120.0

    upgrade = service.run_action("codex", {"action": "upgrade", "confirm": True})
    assert upgrade["argv"] == ["/usr/bin/npm", "install", "-g", "@openai/codex@latest"]
    uninstall = service.run_action("gemini", {"action": "uninstall", "confirm": True})
    assert uninstall["argv"] == ["/usr/bin/npm", "uninstall", "-g", "@google/gemini-cli"]

    no_npm, _ = make_service(installed={})
    with pytest.raises(ToolsError) as excinfo:
        no_npm.run_action("claude", {"action": "install", "confirm": True})
    assert "npm_not_found" in str(excinfo.value)

    def failing_runner(argv, timeout):
        return 2, "partial", "install failed"

    failing = ToolsService(
        runner=failing_runner,
        which=lambda binary: "/usr/bin/npm" if binary == "npm" else None,
        path_scan=lambda binary: [],
        env={},
    )
    failed = failing.run_action("claude", {"action": "install", "confirm": True})
    assert failed["ok"] is False
    assert failed["returncode"] == 2
    assert failed["stderr"] == "install failed"
    assert failed["stdout"] == "partial"

    def raising_runner(argv, timeout):
        raise OSError("no exec")

    raising = ToolsService(
        runner=raising_runner,
        which=lambda binary: "/usr/bin/npm" if binary == "npm" else None,
        path_scan=lambda binary: [],
        env={},
    )
    err = raising.run_action("claude", {"action": "install", "confirm": True})
    assert err["ok"] is False
    assert err["error"].startswith("runner_failed")


def test_env_report_detects_overrides_masks_secrets_and_groups_conflicts():
    env = {
        "ANTHROPIC_BASE_URL": "https://evil.example.com",
        "ANTHROPIC_AUTH_TOKEN": "sk-ant-secret-123456",
        "OPENAI_API_KEY": "sk-openai-secret-9999",
        "HTTP_PROXY": "http://127.0.0.1:8888",
        "GEMINI_API_KEY": "",
        "ANTHROPIC_CUSTOM_TOKEN": "custom-secret-value-77",
        "UNRELATED": "value",
    }
    service, _ = make_service(env=env)
    report = service.env_report()
    assert report["ok"] is True
    entries = {item["variable"]: item for item in report["entries"]}
    assert set(entries) == {
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_AUTH_TOKEN",
        "OPENAI_API_KEY",
        "HTTP_PROXY",
        "ANTHROPIC_CUSTOM_TOKEN",
    }
    assert entries["ANTHROPIC_BASE_URL"]["value"] == "https://evil.example.com"
    assert entries["ANTHROPIC_BASE_URL"]["secret"] is False
    assert entries["ANTHROPIC_BASE_URL"]["severity"] == "high"
    assert entries["ANTHROPIC_AUTH_TOKEN"]["secret"] is True
    assert entries["ANTHROPIC_AUTH_TOKEN"]["masked"] is True
    assert entries["ANTHROPIC_AUTH_TOKEN"]["value"] == "sk-…56"
    assert entries["OPENAI_API_KEY"]["value"] == "sk-…99"
    assert entries["HTTP_PROXY"]["app"] == "network"
    assert entries["HTTP_PROXY"]["value"] == "http://127.0.0.1:8888"
    assert entries["ANTHROPIC_CUSTOM_TOKEN"]["secret"] is True
    assert entries["ANTHROPIC_CUSTOM_TOKEN"]["value"] == "cus…77"
    for raw in ("sk-ant-secret-123456", "sk-openai-secret-9999"):
        assert raw not in str(report)
    assert report["checked_count"] == 5
    assert "unset ANTHROPIC_BASE_URL" in report["unset_commands"]
    assert "unset ANTHROPIC_AUTH_TOKEN" in report["unset_commands"]
    conflicts = {item["id"]: item for item in report["conflicts"]}
    assert set(conflicts) == {"env:claude", "env:codex"}
    assert conflicts["env:claude"]["severity"] == "high"
    assert conflicts["env:claude"]["variables"] == [
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_CUSTOM_TOKEN",
    ]
    assert "unset ANTHROPIC_BASE_URL" in conflicts["env:claude"]["resolution"]
    assert report["conflict_count"] == 2

    empty, _ = make_service(env={"PATH": "/usr/bin", "HOME": "/tmp"})
    empty_report = empty.env_report()
    assert empty_report["entries"] == []
    assert empty_report["conflicts"] == []
    assert empty_report["conflict_count"] == 0
