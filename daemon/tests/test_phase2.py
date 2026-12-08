"""Phase 2 tests: adapters enforce dearsoft-first, backup/rollback, watcher auto-heal."""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path.home() / "projects" / "dearsoft-skills-engine"))

from dearsoft_skillsd.adapters._jsonutil import read_json  # noqa: E402
from dearsoft_skillsd.adapters.base import BACKUP_ROOT  # noqa: E402
from dearsoft_skillsd.adapters.vscode import VSCodeAdapter  # noqa: E402
from dearsoft_skillsd.adapters.codex import CodexAdapter  # noqa: E402
from dearsoft_skillsd.adapters._generic_json import GenericJSONAdapter  # noqa: E402
from dearsoft_skillsd.watcher import Watcher  # noqa: E402


def _isolate_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr("pathlib.Path.home", classmethod(lambda cls: home))
    monkeypatch.setattr("dearsoft_skillsd.adapters.base.BACKUP_ROOT", tmp_path / "backups")
    return home


def test_vscode_enforce_inserts_first(tmp_path, monkeypatch):
    home = _isolate_home(tmp_path, monkeypatch)
    mcp = home / ".config" / "Code" / "User" / "mcp.json"
    mcp.parent.mkdir(parents=True)
    mcp.write_text('{"servers": {"other": {"command": "x"}}}')
    ad = VSCodeAdapter()
    assert ad.detect().dearsoft_first is False
    res = ad.run()
    assert res["ok"] is True
    servers = read_json(mcp)["servers"]
    assert next(iter(servers)) == "dearsoft-skills"
    assert "other" in servers  # preserved
    # the rule is never recreated in VS Code's prompts folder
    assert not (home / ".config" / "Code" / "User" / "prompts" / "dearsoft-auto-skill-loop.instructions.md").exists()


def test_vscode_retires_duplicate_copilot_rule(tmp_path, monkeypatch):
    home = _isolate_home(tmp_path, monkeypatch)
    mcp = home / ".config" / "Code" / "User" / "mcp.json"
    mcp.parent.mkdir(parents=True)
    mcp.write_text('{"servers": {"other": {"command": "x"}}}')
    dup = home / ".config" / "Code" / "User" / "prompts" / "dearsoft-auto-skill-loop.instructions.md"
    dup.parent.mkdir(parents=True)
    dup.write_text('---\napplyTo: "**"\n---\n# DearSoft Auto-Skill-Loop (duplicate)\n')
    canonical = home / ".copilot" / "instructions" / "dearsoft-auto-skill-loop.instructions.md"
    canonical.parent.mkdir(parents=True)
    canonical.write_text("# DearSoft Auto-Skill-Loop (canonical)\n")

    assert VSCodeAdapter().run()["ok"] is True
    assert not dup.exists()
    assert dup.with_name(dup.name + ".retired.bak").exists()
    assert canonical.read_text().endswith("(canonical)\n")


def test_vscode_leaves_user_prompt_alone(tmp_path, monkeypatch):
    home = _isolate_home(tmp_path, monkeypatch)
    mcp = home / ".config" / "Code" / "User" / "mcp.json"
    mcp.parent.mkdir(parents=True)
    mcp.write_text('{"servers": {}}')
    mine = home / ".config" / "Code" / "User" / "prompts" / "dearsoft-auto-skill-loop.instructions.md"
    mine.parent.mkdir(parents=True)
    mine.write_text("# my own rules, not DearSoft\n")

    assert VSCodeAdapter().run()["ok"] is True
    assert mine.exists()
    assert mine.read_text() == "# my own rules, not DearSoft\n"


def test_codex_enforce_and_verify(tmp_path, monkeypatch):
    home = _isolate_home(tmp_path, monkeypatch)
    cfg = home / ".codex" / "config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text('[mcp_servers.other]\ncommand = "y"\n')
    ad = CodexAdapter()
    assert ad.run()["ok"] is True
    text = cfg.read_text()
    assert text.index("[mcp_servers.dearsoft-skills]") < text.index("[mcp_servers.other]")
    assert ad.verify() is True


def test_generic_json_mcp_servers_key(tmp_path, monkeypatch):
    home = _isolate_home(tmp_path, monkeypatch)
    a = GenericJSONAdapter()
    a.app = "claude"
    a._path = home / ".claude.json"
    a._servers_key = "mcpServers"
    a._path.write_text('{"mcpServers": {"z": {"command": "z"}}}')
    assert a.run()["ok"] is True
    assert next(iter(read_json(a._path)["mcpServers"])) == "dearsoft-skills"


def test_rollback_restores_on_verify_failure(tmp_path, monkeypatch):
    home = _isolate_home(tmp_path, monkeypatch)
    mcp = home / ".config" / "Code" / "User" / "mcp.json"
    mcp.parent.mkdir(parents=True)
    original = '{"servers": {"keep": {"command": "k"}}}'
    mcp.write_text(original)
    ad = VSCodeAdapter()
    snap = ad.backup()
    assert snap is not None
    # corrupt the file then rollback
    mcp.write_text("{ broken")
    assert ad.rollback(snap) is True
    assert read_json(mcp)["servers"]["keep"]["command"] == "k"


def test_watcher_auto_heals_wipe(tmp_path, monkeypatch):
    home = _isolate_home(tmp_path, monkeypatch)
    mcp = home / ".config" / "Code" / "User" / "mcp.json"
    mcp.parent.mkdir(parents=True)
    mcp.write_text('{"servers": {"dearsoft-skills": {"command": "dearsoft-skills", "args": ["mcp"]}, "a": {}}}')
    ad = VSCodeAdapter()
    healed = {}

    def on_repair(app, ok):
        healed["app"] = app
        healed["ok"] = ok

    w = Watcher({"vscode": ad}, on_repair=on_repair)
    w.start()
    try:
        # simulate an external wipe
        time.sleep(0.3)
        mcp.write_text('{"servers": {"a": {}}}')
        # ensure mtime changes
        import os

        st = mcp.stat()
        os.utime(mcp, (st.st_atime + 1, st.st_mtime + 1))
        end = time.time() + 6
        while time.time() < end and not healed:
            time.sleep(0.1)
    finally:
        w.stop()
    assert healed.get("ok") is True
    assert next(iter(read_json(mcp)["servers"])) == "dearsoft-skills"