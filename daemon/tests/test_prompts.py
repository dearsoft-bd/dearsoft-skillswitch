from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.prompts import (  # noqa: E402
    PROMPT_APPS,
    PromptService,
)
from dearsoft_skillsd.store import Store  # noqa: E402


def make_service(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    service = PromptService(
        store,
        home=home,
        platform="linux",
        env={},
        backup_root=tmp_path / "backups",
    )
    return store, home, service


def test_prompt_targets_and_validation(tmp_path):
    store, home, service = make_service(tmp_path)
    targets = {item["app_id"]: item for item in service.targets()}
    assert len(PROMPT_APPS) == len(targets) == 17
    assert "claude-desktop" not in targets
    assert targets["claude"]["path"] == str(home / ".claude" / "CLAUDE.md")
    assert targets["codex"]["path"] == str(home / ".codex" / "AGENTS.md")
    assert targets["gemini"]["path"] == str(home / ".gemini" / "GEMINI.md")
    assert targets["hermes"]["path"] == str(home / ".hermes" / "SOUL.md")
    assert targets["agy"]["path"] == str(home / ".gemini" / "AGENTS.md")
    assert targets["claude"]["exists"] is False

    with pytest.raises(ValueError):
        service.create_prompt({"app_id": "claude-desktop", "name": "x", "content": "y"})
    with pytest.raises(ValueError):
        service.create_prompt({"app_id": "claude", "name": "", "content": "y"})
    with pytest.raises(ValueError):
        service.create_prompt({"app_id": "claude", "name": "x", "content": 123})
    with pytest.raises(ValueError):
        service.current("nope")
    with pytest.raises(ValueError):
        service.import_current("claude")


def test_prompt_enable_switch_update_disable_and_modify(tmp_path):
    store, home, service = make_service(tmp_path)
    first = service.create_prompt(
        {
            "app_id": "claude",
            "name": "Main rules",
            "description": "Primary",
            "content": "# Rules\nBe concise.",
        }
    )
    second = service.create_prompt(
        {"app_id": "claude", "name": "Alt rules", "content": "Alt content"}
    )
    assert first["enabled"] is False
    assert [item["id"] for item in service.list_prompts(app_id="claude")] == [
        second["id"],
        first["id"],
    ]
    assert [item["id"] for item in service.list_prompts(query="alt")] == [second["id"]]

    path = home / ".claude" / "CLAUDE.md"
    enabled = service.enable_prompt(first["id"])
    assert enabled["ok"] is True
    assert enabled["backed_up"] is False
    assert enabled["previous_existed"] is False
    assert path.read_text(encoding="utf-8") == "# Rules\nBe concise."
    assert service.get_prompt(first["id"])["enabled"] is True
    current = service.current("claude")
    assert current["exists"] is True
    assert current["matches_managed"] is True
    assert current["managed_prompt_id"] == first["id"]

    # Enabling another prompt replaces the previous active one.
    service.enable_prompt(second["id"])
    assert service.get_prompt(first["id"])["enabled"] is False
    assert service.get_prompt(second["id"])["enabled"] is True
    assert path.read_text(encoding="utf-8") == "Alt content"

    disabled = service.disable_prompt(second["id"])
    assert disabled["removed_file"] is True
    assert path.exists() is False
    assert service.snapshot_for_app("claude") == {}

    # If the user modified the file externally, disable keeps the file.
    service.enable_prompt(first["id"])
    path.write_text("user edited", encoding="utf-8")
    modified = service.disable_prompt(first["id"])
    assert modified["removed_file"] is False
    assert modified["file_modified"] is True
    assert path.read_text(encoding="utf-8") == "user edited"

    # Re-enable backs up the existing file, then content updates rewrite it.
    again = service.enable_prompt(first["id"])
    assert again["backed_up"] is True
    assert again["previous_existed"] is True
    assert path.read_text(encoding="utf-8") == "# Rules\nBe concise."
    updated = service.update_prompt(
        first["id"], {"content": "# Rules v2\nUpdated."}
    )
    assert updated["enabled"] is True
    assert path.read_text(encoding="utf-8") == "# Rules v2\nUpdated."

    deleted = service.delete_prompt(first["id"])
    assert deleted["id"] == first["id"]
    assert deleted["disabled"]["removed_file"] is True
    assert path.exists() is False
    with pytest.raises(KeyError):
        service.get_prompt(first["id"])


def test_prompt_import_current_and_copy_across_apps(tmp_path):
    store, home, service = make_service(tmp_path)
    codex_path = home / ".codex" / "AGENTS.md"
    codex_path.parent.mkdir(parents=True, exist_ok=True)
    codex_path.write_text("Existing codex instructions\n", encoding="utf-8")

    current = service.current("codex")
    assert current["exists"] is True
    assert current["content"] == "Existing codex instructions\n"
    imported = service.import_current("codex", "Imported codex")
    assert imported["ok"] is True
    prompt = imported["prompt"]
    assert prompt["app_id"] == "codex"
    assert prompt["name"] == "Imported codex"
    assert prompt["source"] == "imported"
    assert prompt["enabled"] is False
    assert prompt["content"] == "Existing codex instructions\n"

    source = service.create_prompt(
        {"app_id": "claude", "name": "Shared", "content": "Shared prompt"}
    )
    copied = service.copy_prompt(source["id"], ["gemini", "hermes", "claude"])
    assert copied["skipped"] == ["claude"]
    assert [item["app_id"] for item in copied["created"]] == ["gemini", "hermes"]
    assert all(item["source"] == "copy" for item in copied["created"])
    assert all(item["content"] == "Shared prompt" for item in copied["created"])
    with pytest.raises(ValueError):
        service.copy_prompt(source["id"], ["claude-desktop"])
    with pytest.raises(ValueError):
        service.copy_prompt(source["id"], [])
