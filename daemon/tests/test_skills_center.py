from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.skills_center import (  # noqa: E402
    SKILL_APPS,
    SkillsCenterService,
)
from dearsoft_skillsd.store import Store  # noqa: E402


def make_service(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    service = SkillsCenterService(
        store,
        home=home,
        platform="linux",
        env={},
        backup_root=tmp_path / "backups",
    )
    return store, home, service


def write_skill(root: Path, dir_name: str, name: str, description: str, extra: str = ""):
    skill_dir = root / dir_name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n# {name}\n",
        encoding="utf-8",
    )
    if extra:
        (skill_dir / "helper.py").write_text(extra, encoding="utf-8")
    return skill_dir


def test_skills_targets_settings_and_discovery(tmp_path):
    store, home, service = make_service(tmp_path)
    targets = {item["app_id"]: item for item in service.targets()}
    assert len(targets) == len(SKILL_APPS) == 17
    assert targets["claude"]["path"] == str(home / ".claude" / "skills")
    assert targets["agy"]["path"] == str(
        home / ".gemini" / "antigravity" / "skills"
    )
    settings = service.get_settings()
    assert settings["master_location"] == "center"
    assert settings["sync_method"] == "auto"
    assert settings["master_root"] == str(
        home / ".dearsoft-skills-center" / "skills"
    )
    updated = service.update_settings({"master_location": "agents"})
    assert updated["master_root"] == str(home / ".agents" / "skills")
    with pytest.raises(ValueError):
        service.update_settings({"master_location": "elsewhere"})
    with pytest.raises(ValueError):
        service.update_settings({"sync_method": "hardlink"})
    with pytest.raises(ValueError):
        service.update_settings({"nope": True})
    service.update_settings({"master_location": "center", "sync_method": "auto"})

    claude_root = home / ".claude" / "skills"
    write_skill(claude_root, "alpha", "Alpha Skill", "Does alpha", "print('a')\n")
    write_skill(claude_root, "beta", "Beta Skill", "Does beta")
    discovered = service.discover_local("claude")
    names = [item["dir_name"] for item in discovered["apps"]["claude"]["skills"]]
    assert names == ["alpha", "beta"]
    alpha = discovered["apps"]["claude"]["skills"][0]
    assert alpha["name"] == "Alpha Skill"
    assert alpha["description"] == "Does alpha"
    assert alpha["registered"] is False
    assert alpha["content_hash"]
    with pytest.raises(ValueError):
        service.discover_local("claude-desktop")


def test_skills_import_sync_copy_disable_and_uninstall_restore(tmp_path):
    store, home, service = make_service(tmp_path)
    claude_root = home / ".claude" / "skills"
    write_skill(claude_root, "alpha", "Alpha Skill", "Does alpha", "print('a')\n")

    imported = service.import_local("claude", ["alpha"])
    assert imported["ok"] is True
    assert len(imported["created"]) == 1
    skill = imported["created"][0]
    skill_id = skill["id"]
    assert skill["dir_name"] == "alpha"
    assert skill["name"] == "Alpha Skill"
    master_path = Path(skill["master_path"])
    assert master_path.is_dir()
    assert (master_path / "SKILL.md").is_file()
    assert (master_path / "helper.py").read_text(encoding="utf-8") == "print('a')\n"
    bindings = service.get_bindings(skill_id)
    assert bindings["claude"]["enabled"] is True
    target = claude_root / "alpha"
    assert target.is_symlink()
    assert os.path.realpath(target) == os.path.realpath(master_path)
    assert (target / "SKILL.md").is_file()
    backups = service.list_backups()
    assert len(backups) == 1
    assert backups[0]["app_id"] == "claude"
    assert backups[0]["skill_name"] == "alpha"

    again = service.import_local("claude", ["alpha"])
    assert again["created"] == []
    assert again["skipped"][0]["reason"] == "already_registered"
    discovered = service.discover_local("claude")["apps"]["claude"]["skills"]
    assert discovered[0]["registered"] is True

    # Copy mode + second app binding.
    service.update_settings({"sync_method": "copy"})
    service.set_bindings(skill_id, {"codex": True})
    synced = service.sync_skill(skill_id)
    assert synced["ok"] is True
    assert "codex" in synced["results"]
    codex_target = home / ".codex" / "skills" / "alpha"
    assert codex_target.is_dir() and not codex_target.is_symlink()
    assert (codex_target / "helper.py").read_text(encoding="utf-8") == "print('a')\n"
    # Claude switched from symlink to copy under copy mode.
    assert target.is_dir() and not target.is_symlink()

    service.set_bindings(skill_id, {"codex": False})
    removed = service.sync_skill(skill_id)
    assert removed["ok"] is True
    assert not codex_target.exists()

    # Uninstall backs up master + enabled app target and removes everything.
    uninstalled = service.uninstall_skill(skill_id)
    assert uninstalled["ok"] is True
    assert not master_path.exists()
    assert not target.exists()
    with pytest.raises(KeyError):
        service.get_skill(skill_id)
    backups = service.list_backups()
    claude_backups = [item for item in backups if item["app_id"] == "claude"]
    assert claude_backups
    restored = service.restore_backup(claude_backups[0]["id"])
    assert restored["ok"] is True
    assert target.is_dir()
    assert "Alpha Skill" in (target / "SKILL.md").read_text(encoding="utf-8")
    with pytest.raises(KeyError):
        service.restore_backup("sb-missing")


def test_skills_name_collision_and_missing_md(tmp_path):
    store, home, service = make_service(tmp_path)
    src = write_skill(tmp_path / "src", "custom", "My Skill", "Desc")
    first = service.create_skill_from_dir(src)
    second = service.create_skill_from_dir(src)
    assert first["dir_name"] == "custom"
    assert second["dir_name"] == "custom-2"
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ValueError):
        service.create_skill_from_dir(empty)
    with pytest.raises(ValueError):
        service.set_bindings(first["id"], {"claude-desktop": True})
