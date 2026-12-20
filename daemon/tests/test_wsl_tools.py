from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.tools_routes import handle as tools_handle  # noqa: E402
from dearsoft_skillsd.m3_routes import handle as m3_handle  # noqa: E402
from dearsoft_skillsd.wsl_tools import WSLError, WSLService  # noqa: E402

WSL_EXE = "C:\\Windows\\System32\\wsl.exe"


class FakeHandler:
    def __init__(self, body=None, authed=True):
        self.body = body if body is not None else {}
        self.authed = authed
        self.sent = []

    def _auth(self):
        if not self.authed:
            self._send(401, {"error": "missing_bearer"})
            return None
        return "sess_test"

    def _body(self):
        return self.body

    def _send(self, code, payload):
        self.sent.append((code, payload))


class FakeDaemon:
    def __init__(self, service):
        self._wsl_service = service


class FakeRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, timeout):
        self.calls.append((argv, timeout))
        if argv[1:] == ["-l", "-q"]:
            return 0, "Ubuntu\x00\r\nDebian\nUbuntu\nbad/name\n", ""
        if argv[1:5] == ["-d", "Ubuntu", "--", "sh"]:
            return (
                0,
                "claude|/home/u/.npm-global/bin/claude\n"
                "codex|/usr/local/bin/codex\n"
                "unknown|/usr/bin/unknown\n",
                "",
            )
        if argv[1:4] == ["-d", "Debian", "--"]:
            return 1, "", "no npm found"
        if len(argv) > 4 and argv[4] == "npm":
            if "--fail" in " ".join(argv):
                return 2, "", "npm error"
            return 0, "added 1 package\n", ""
        return 0, "", ""


def make_service(runner=None, platform="win32", env=None):
    return WSLService(
        runner=runner if runner is not None else FakeRunner(),
        platform=platform,
        env={"WSL_EXE": WSL_EXE, "PATH": "/nonexistent"} if env is None else env,
    )


def test_non_windows_and_missing_wsl_are_reported():
    linux = make_service(platform="linux")
    result = linux.list_distros()
    assert result == {"ok": True, "available": False, "reason": "not_windows", "distros": []}
    for call in (
        lambda: linux.distro_tools("Ubuntu"),
        lambda: linux.run_action("Ubuntu", {"tool_id": "claude", "action": "install", "confirm": True}),
    ):
        try:
            call()
            raise AssertionError("expected WSLError")
        except WSLError as exc:
            assert str(exc) == "not_windows"

    missing = make_service(env={"PATH": "/nonexistent", "WSL_EXE": ""})
    missing_result = missing.list_distros()
    assert missing_result["available"] is False
    assert missing_result["reason"] == "wsl_not_found"
    assert missing_result["distros"] == []


def test_list_distros_and_detect_tools_inside_wsl():
    runner = FakeRunner()
    service = make_service(runner)
    listing = service.list_distros()
    assert listing["ok"] is True
    assert listing["available"] is True
    assert [item["name"] for item in listing["distros"]] == ["Ubuntu", "Debian"]
    assert listing["distros"][0]["default"] is True
    assert listing["distros"][1]["default"] is False

    tools = service.distro_tools("Ubuntu")
    assert tools["ok"] is True
    assert tools["distro"] == "Ubuntu"
    assert tools["installed_count"] == 2
    assert tools["total"] == 20
    by_id = {item["id"]: item for item in tools["tools"]}
    assert by_id["claude"]["installed"] is True
    assert by_id["claude"]["path"] == "/home/u/.npm-global/bin/claude"
    assert by_id["claude"]["install_supported"] is True
    assert by_id["codex"]["installed"] is True
    assert by_id["node"]["installed"] is False
    assert by_id["grokbuild"]["install_supported"] is False
    detect_argv = runner.calls[-1][0]
    assert detect_argv[:5] == [WSL_EXE, "-d", "Ubuntu", "--", "sh"]
    assert detect_argv[5] == "-lc"
    assert "claude" in detect_argv[6]
    assert "codex" in detect_argv[6]

    failed_exec = service.distro_tools("Debian")
    assert failed_exec["ok"] is False
    assert failed_exec["error"] == "wsl_exec_failed"
    assert "no npm found" in failed_exec["detail"]
    assert failed_exec["tools"] == []

    for bad in ("Ubuntu;rm -rf /", "../Ubuntu", "", None):
        try:
            service.distro_tools(bad)
            raise AssertionError("expected WSLError")
        except WSLError as exc:
            assert str(exc) == "invalid_distro"
    try:
        service.distro_tools("Arch")
        raise AssertionError("expected WSLError")
    except WSLError as exc:
        assert str(exc) == "unknown_distro"


def test_run_action_uses_argv_only_and_validates():
    runner = FakeRunner()
    service = make_service(runner)
    result = service.run_action(
        "Ubuntu", {"tool_id": "claude", "action": "install", "confirm": True}
    )
    assert result["ok"] is True
    assert result["distro"] == "Ubuntu"
    assert result["tool_id"] == "claude"
    assert result["action"] == "install"
    assert result["argv"] == [
        WSL_EXE,
        "-d",
        "Ubuntu",
        "--",
        "npm",
        "install",
        "-g",
        "@anthropic-ai/claude-code",
    ]
    assert "sh" not in result["argv"]
    assert "added 1 package" in result["stdout"]

    upgrade = service.run_action(
        "Ubuntu", {"tool_id": "codex", "action": "upgrade", "confirm": True}
    )
    assert upgrade["argv"][-1] == "@openai/codex@latest"
    uninstall = service.run_action(
        "Ubuntu", {"tool_id": "codex", "action": "uninstall", "confirm": True}
    )
    assert uninstall["argv"][-3:] == ["uninstall", "-g", "@openai/codex"]

    invalid_bodies = [
        ({"tool_id": "claude", "action": "install"}, "confirmation_required"),
        ({"tool_id": "nope", "action": "install", "confirm": True}, "unknown tool"),
        ({"tool_id": "claude", "action": "delete", "confirm": True}, "action must be install, upgrade or uninstall"),
        ({"tool_id": "grokbuild", "action": "install", "confirm": True}, "install_not_supported"),
        ({"tool_id": "node", "action": "uninstall", "confirm": True}, "uninstall_not_supported"),
    ]
    for body, message in invalid_bodies:
        try:
            service.run_action("Ubuntu", body)
            raise AssertionError("expected WSLError")
        except WSLError as exc:
            assert str(exc) == message

    broken = WSLService(
        runner=lambda argv, timeout: (0, "Ubuntu\n", "")
        if argv[1:] == ["-l", "-q"]
        else (2, "", "npm error"),
        platform="win32",
        env={"WSL_EXE": WSL_EXE},
    )
    failed = broken.run_action(
        "Ubuntu", {"tool_id": "claude", "action": "install", "confirm": True}
    )
    assert failed["ok"] is False
    assert failed["returncode"] == 2
    assert failed["stderr"] == "npm error"


def test_wsl_routes_auth_delegation_and_errors():
    service = make_service(FakeRunner())
    daemon = FakeDaemon(service)

    unauth = FakeHandler(authed=False)
    assert tools_handle(daemon, unauth, "GET", "/api/tools/wsl") is True
    assert unauth.sent[-1][0] == 401

    distros = FakeHandler()
    assert m3_handle(daemon, distros, "GET", "/api/tools/wsl") is True
    code, payload = distros.sent[-1]
    assert code == 200
    assert payload["available"] is True
    assert [item["name"] for item in payload["distros"]] == ["Ubuntu", "Debian"]

    tools = FakeHandler()
    assert tools_handle(daemon, tools, "GET", "/api/tools/wsl/Ubuntu") is True
    assert tools.sent[-1][0] == 200
    assert tools.sent[-1][1]["installed_count"] == 2

    unknown = FakeHandler()
    assert tools_handle(daemon, unknown, "GET", "/api/tools/wsl/Arch") is True
    assert unknown.sent[-1][0] == 404
    assert unknown.sent[-1][1]["error"] == "unknown_distro"

    invalid = FakeHandler()
    assert tools_handle(daemon, invalid, "GET", "/api/tools/wsl/bad%2Fname") is True
    assert invalid.sent[-1][0] == 400

    action = FakeHandler(
        body={"tool_id": "claude", "action": "install", "confirm": True}
    )
    assert m3_handle(daemon, action, "POST", "/api/tools/wsl/Ubuntu/action") is True
    assert action.sent[-1][0] == 200
    assert action.sent[-1][1]["ok"] is True
    assert action.sent[-1][1]["argv"][4] == "npm"

    bad_action = FakeHandler(body={"tool_id": "claude", "action": "install"})
    assert tools_handle(daemon, bad_action, "POST", "/api/tools/wsl/Ubuntu/action") is True
    assert bad_action.sent[-1][0] == 400
    assert bad_action.sent[-1][1]["error"] == "confirmation_required"

    assert tools_handle(daemon, FakeHandler(), "POST", "/api/tools/wsl") is False
    assert m3_handle(daemon, FakeHandler(), "GET", "/api/tools/wsl/zzz/extra") is False
