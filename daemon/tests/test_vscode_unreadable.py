from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.adapters.vscode import VSCodeAdapter  # noqa: E402


def test_vscode_adapter_recovers_unreadable_mcp_json(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    code_user = tmp_path / ".config" / "Code" / "User"
    code_user.mkdir(parents=True)
    mcp = code_user / "mcp.json"
    broken = '{ "servers": { "other": { "command": "x" }, '
    mcp.write_text(broken, encoding="utf-8")

    adapter = VSCodeAdapter()
    detected = adapter.detect()
    assert detected.valid is False
    assert detected.detail.startswith("parse_error")

    assert adapter.enforce() is True
    data = json.loads(mcp.read_text(encoding="utf-8"))
    assert list(data["servers"].keys())[0] == "dearsoft-skills"
    assert mcp.with_name("mcp.json.unreadable.bak").read_text(encoding="utf-8") == broken
    assert adapter.verify() is True
    assert adapter.detect().dearsoft_first is True


def test_vscode_adapter_reads_bom_jsonc_without_reset(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    code_user = tmp_path / ".config" / "Code" / "User"
    code_user.mkdir(parents=True)
    mcp = code_user / "mcp.json"
    mcp.write_text(
        '﻿{\n  // user comment\n  "servers": { "other": { "command": "x" }, },\n}\n',
        encoding="utf-8",
    )

    adapter = VSCodeAdapter()
    detected = adapter.detect()
    assert detected.valid is True
    assert adapter.enforce() is True
    data = json.loads(mcp.read_text(encoding="utf-8"))
    assert list(data["servers"].keys())[0] == "dearsoft-skills"
    assert "other" in data["servers"]
    assert not mcp.with_name("mcp.json.unreadable.bak").exists()
