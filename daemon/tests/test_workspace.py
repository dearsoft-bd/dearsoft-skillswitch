from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.workspace import (  # noqa: E402
    WORKSPACE_FILENAMES,
    WorkspaceService,
)
from dearsoft_skillsd.writers.yaml_lite import parse_top_level_section  # noqa: E402


def make_service(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    service = WorkspaceService(
        store,
        home=home,
        env={},
        clock=lambda: 1775044800.0,  # 2026-04-01 UTC
    )
    return service, home


def test_workspace_files_list_read_write(tmp_path):
    service, home = make_service(tmp_path)
    assert WORKSPACE_FILENAMES == (
        "AGENTS.md",
        "SOUL.md",
        "USER.md",
        "IDENTITY.md",
        "TOOLS.md",
        "MEMORY.md",
        "HEARTBEAT.md",
        "BOOTSTRAP.md",
        "BOOT.md",
    )
    listed = service.list_workspace()
    assert listed["app_id"] == "openclaw"
    assert len(listed["files"]) == 9
    assert listed["workspace_dir"] == str(home / ".openclaw" / "workspace")
    assert all(item["exists"] is False for item in listed["files"])
    assert listed["files"][0]["description"] == "Agents definition and configuration"

    missing = service.get_workspace_file("AGENTS.md")
    assert missing["exists"] is False
    assert missing["content"] == ""
    with pytest.raises(ValueError):
        service.get_workspace_file("../secret.md")
    with pytest.raises(ValueError):
        service.get_workspace_file("notes.md")
    with pytest.raises(ValueError):
        service.write_workspace_file("bad/path.md", "x")
    with pytest.raises(ValueError):
        service.write_workspace_file("SOUL.md", 123)

    written = service.write_workspace_file("AGENTS.md", "# Agents\nBe helpful.\n")
    assert written["ok"] is True
    assert written["created"] is True
    path = home / ".openclaw" / "workspace" / "AGENTS.md"
    assert path.read_text(encoding="utf-8") == "# Agents\nBe helpful.\n"
    read_back = service.get_workspace_file("AGENTS.md")
    assert read_back["exists"] is True
    assert "Be helpful" in read_back["content"]

    listed = service.list_workspace()
    agents = next(item for item in listed["files"] if item["filename"] == "AGENTS.md")
    assert agents["exists"] is True
    assert agents["size_bytes"] > 0

    updated = service.write_workspace_file("AGENTS.md", "Updated")
    assert updated["created"] is False
    assert service.get_workspace_file("AGENTS.md")["content"] == "Updated"


def test_daily_memory_list_search_delete(tmp_path):
    service, home = make_service(tmp_path)
    initial = service.list_daily_memory()
    assert initial["files"] == []
    assert initial["today"] == "2026-04-01"

    with pytest.raises(ValueError):
        service.write_daily_memory("notes.md", "x")
    with pytest.raises(ValueError):
        service.write_daily_memory("2026-13-40.md", "x")
    with pytest.raises(ValueError):
        service.write_daily_memory("2026-04-01.md", ["not", "text"])
    with pytest.raises(ValueError):
        service.get_daily_memory("../2026-04-01.md")

    first = service.write_daily_memory(
        "2026-04-01.md", "# Notes\nLearned alpha beta today\nSecond line\n"
    )
    assert first["ok"] is True
    assert first["date"] == "2026-04-01"
    assert first["created"] is True
    service.write_daily_memory("2026-03-31.md", "Older alpha note")
    (home / ".openclaw" / "workspace" / "memory" / "random.md").write_text(
        "ignore me", encoding="utf-8"
    )

    listed = service.list_daily_memory()
    assert [item["filename"] for item in listed["files"]] == [
        "2026-04-01.md",
        "2026-03-31.md",
    ]
    assert listed["files"][0]["date"] == "2026-04-01"
    assert "Learned alpha beta" in listed["files"][0]["preview"]
    assert listed["files"][0]["size_bytes"] > 0

    content = service.get_daily_memory("2026-04-01.md")
    assert content["exists"] is True
    assert "Second line" in content["content"]
    missing = service.get_daily_memory("2026-04-02.md")
    assert missing["exists"] is False
    assert missing["content"] == ""

    search = service.search_daily_memory("alpha")
    assert [item["filename"] for item in search["results"]] == [
        "2026-04-01.md",
        "2026-03-31.md",
    ]
    assert search["results"][0]["match_count"] == 1
    assert "alpha" in search["results"][0]["snippet"]
    assert search["results"][1]["match_count"] == 1

    date_search = service.search_daily_memory("2026-03-31")
    assert len(date_search["results"]) == 1
    assert date_search["results"][0]["filename"] == "2026-03-31.md"
    assert date_search["results"][0]["match_count"] == 0
    assert service.search_daily_memory("")["results"] == []
    assert service.search_daily_memory("no-such-term")["results"] == []

    deleted = service.delete_daily_memory("2026-03-31.md")
    assert deleted["deleted"] is True
    deleted_again = service.delete_daily_memory("2026-03-31.md")
    assert deleted_again["deleted"] is False
    assert [item["filename"] for item in service.list_daily_memory()["files"]] == [
        "2026-04-01.md"
    ]


def test_hermes_memory_read_write_limits_and_toggle(tmp_path):
    service, home = make_service(tmp_path)
    initial = service.get_hermes_memory()
    assert initial["config_dir"] == str(home / ".hermes")
    memory = initial["files"]["memory"]
    user = initial["files"]["user"]
    assert memory["filename"] == "MEMORY.md"
    assert memory["exists"] is False
    assert memory["content"] == ""
    assert memory["char_limit"] == 2200
    assert memory["enabled"] is True
    assert user["filename"] == "USER.md"
    assert user["char_limit"] == 1375

    hermes_dir = home / ".hermes"
    hermes_dir.mkdir(parents=True, exist_ok=True)
    (hermes_dir / "config.yaml").write_text(
        "model:\n  default: anthropic/claude-opus-4-8\nmemory:\n  memory_char_limit: 1000\n  extra_key: keep\ncustom_providers:\n  - name: openrouter\n    base_url: https://openrouter.ai/api/v1\n",
        encoding="utf-8",
    )

    updated = service.update_hermes_memory(
        "memory", {"content": "Remember alpha", "limit": 3000, "enabled": False}
    )
    assert updated["ok"] is True
    assert updated["content"] == "Remember alpha"
    assert updated["chars"] == len("Remember alpha")
    assert updated["char_limit"] == 3000
    assert updated["enabled"] is False
    assert (hermes_dir / "memories" / "MEMORY.md").read_text(encoding="utf-8") == "Remember alpha"

    one = service.get_hermes_memory("memory")
    assert one["content"] == "Remember alpha"
    assert one["char_limit"] == 3000
    assert one["enabled"] is False

    service.update_hermes_memory("user", {"content": "User profile", "enabled": False, "limit": 1500})
    user_one = service.get_hermes_memory("user")
    assert user_one["content"] == "User profile"
    assert user_one["enabled"] is False
    assert user_one["char_limit"] == 1500

    config_text = (hermes_dir / "config.yaml").read_text(encoding="utf-8")
    assert "default: anthropic/claude-opus-4-8" in config_text
    assert "openrouter" in config_text
    section = parse_top_level_section(config_text, "memory")
    assert section["memory_char_limit"] == 3000
    assert section["memory_enabled"] is False
    assert section["user_char_limit"] == 1500
    assert section["user_profile_enabled"] is False
    assert section["extra_key"] == "keep"

    # Enabling again flips only the flag.
    service.update_hermes_memory("memory", {"enabled": True})
    assert service.get_hermes_memory("memory")["enabled"] is True

    # Validation happens before content writes.
    with pytest.raises(ValueError):
        service.update_hermes_memory("user", {"content": "SHOULD NOT WRITE", "enabled": "no"})
    assert service.get_hermes_memory("user")["content"] == "User profile"
    with pytest.raises(ValueError):
        service.update_hermes_memory("user", {"limit": 0})
    with pytest.raises(ValueError):
        service.update_hermes_memory("user", {"unknown": True})
    with pytest.raises(ValueError):
        service.update_hermes_memory("nope", {"content": "x"})
    with pytest.raises(ValueError):
        service.update_hermes_memory("user", {})
    with pytest.raises(ValueError):
        service.update_hermes_memory("user", {"content": 5})

    service.update_hermes_memory("memory", {"content": "x" * 3500})
    over = service.get_hermes_memory("memory")
    assert over["over_limit"] is True
    assert over["chars"] == 3500
