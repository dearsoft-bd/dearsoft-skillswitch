from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.config_engine import IntentJournal, fingerprint  # noqa: E402
from dearsoft_skillsd.writers import (  # noqa: E402
    ClaudeCodeWriter,
    ExternalChangeError,
    FilePlan,
    NeedsRoutingError,
    ParseError,
    ProviderTarget,
    SwitchPlan,
    UnsupportedAppError,
    WriterError,
    execute_plan,
    get_writer,
)
from dearsoft_skillsd.writers.base import plan_file  # noqa: E402


def make_target(**overrides) -> ProviderTarget:
    base = {
        "app_id": "claude",
        "name": "Acme",
        "card_id": "claude:p1",
        "kind": "api_key",
        "base_url": "https://api.acme.test",
        "api_key": "sk-new",
        "default_model": "claude-sonnet-4-5",
    }
    base.update(overrides)
    return ProviderTarget(**base)


def make_writer(tmp_path: Path, settings_text: str | None = None):
    config_dir = tmp_path / ".claude"
    config_dir.mkdir(parents=True, exist_ok=True)
    settings = config_dir / "settings.json"
    if settings_text is not None:
        settings.write_text(settings_text, encoding="utf-8")
    writer = ClaudeCodeWriter(config_dir, backup_root=tmp_path / "backups")
    return writer, settings


# --------------------------------------------------------------- key fields


def test_switch_updates_only_key_fields_and_preserves_rest(tmp_path):
    original = (
        "{\n"
        "  // user comment\n"
        '  "permissions": {"allow_file_access": true},\n'
        '  "env": {\n'
        '    "ANTHROPIC_API_KEY": "old-key",\n'
        '    "ANTHROPIC_BASE_URL": "https://old.example",\n'
        '    "MY_CUSTOM_VAR": "keep-me"\n'
        "  },\n"
        '  "hooks": {"PreToolUse": ["x"]},\n'
        '  "enabledPlugins": {"a": true}\n'
        "}\n"
    )
    writer, settings = make_writer(tmp_path, original)
    target = make_target(settings={"model_mapping": {"haiku": "claude-haiku-4-5"}})

    plan = writer.plan(target)
    assert len(plan.files) == 1
    file_plan = plan.files[0]
    assert file_plan.changed is True
    expected = (
        "{\n"
        "  // user comment\n"
        '  "permissions": {"allow_file_access": true},\n'
        '  "env": {\n'
        '    "ANTHROPIC_API_KEY": "sk-new",\n'
        '    "ANTHROPIC_BASE_URL": "https://api.acme.test",\n'
        '    "MY_CUSTOM_VAR": "keep-me",\n'
        '    "ANTHROPIC_MODEL": "claude-sonnet-4-5",\n'
        '    "ANTHROPIC_DEFAULT_HAIKU_MODEL": "claude-haiku-4-5"\n'
        "  },\n"
        '  "hooks": {"PreToolUse": ["x"]},\n'
        '  "enabledPlugins": {"a": true}\n'
        "}\n"
    )
    assert file_plan.new_text == expected
    assert settings.read_text(encoding="utf-8") == original  # plan never writes
    assert plan.warnings == []


def test_official_restore_removes_managed_keys_and_keeps_custom_env(tmp_path):
    original = (
        "{\n"
        '  "env": {\n'
        '    "ANTHROPIC_API_KEY": "old",\n'
        '    "ANTHROPIC_BASE_URL": "https://old.example",\n'
        '    "CLAUDE_CODE_DISABLE_ARTIFACT": "1",\n'
        '    "MY_CUSTOM_VAR": "keep-me"\n'
        "  },\n"
        '  "permissions": {\n'
        '    "allow_file_access": true\n'
        "  }\n"
        "}\n"
    )
    writer, _ = make_writer(tmp_path, original)
    plan = writer.plan(ProviderTarget(app_id="claude", name="Claude Official", kind="official"))
    expected = (
        "{\n"
        '  "env": {\n'
        '    "MY_CUSTOM_VAR": "keep-me"\n'
        "  },\n"
        '  "permissions": {\n'
        '    "allow_file_access": true\n'
        "  }\n"
        "}\n"
    )
    assert plan.files[0].new_text == expected


def test_official_restore_removes_empty_env_object(tmp_path):
    original = (
        "{\n"
        '  "env": {\n'
        '    "ANTHROPIC_BASE_URL": "https://old.example",\n'
        '    "ANTHROPIC_API_KEY": "old"\n'
        "  },\n"
        '  "permissions": {\n'
        '    "allow_file_access": true\n'
        "  }\n"
        "}\n"
    )
    writer, _ = make_writer(tmp_path, original)
    plan = writer.plan(ProviderTarget(app_id="claude", name="Claude Official", kind="official"))
    expected = (
        "{\n"
        '  "permissions": {\n'
        '    "allow_file_access": true\n'
        "  }\n"
        "}\n"
    )
    assert plan.files[0].new_text == expected


def test_official_restore_without_config_file_is_noop(tmp_path):
    writer, settings = make_writer(tmp_path, None)
    plan = writer.plan(ProviderTarget(app_id="claude", name="Claude Official", kind="official"))
    assert plan.files == []
    assert "config_file_missing" in plan.warnings
    assert settings.exists() is False


def test_new_settings_file_is_created_with_pretty_env(tmp_path):
    writer, settings = make_writer(tmp_path, None)
    plan = writer.plan(make_target(default_model="claude-sonnet-4-5"))
    expected = json.dumps(
        {
            "env": {
                "ANTHROPIC_BASE_URL": "https://api.acme.test",
                "ANTHROPIC_API_KEY": "sk-new",
                "ANTHROPIC_MODEL": "claude-sonnet-4-5",
            }
        },
        indent=2,
        ensure_ascii=False,
    ) + "\n"
    assert plan.files[0].new_text == expected
    assert plan.files[0].original_exists is False

    result = execute_plan(plan, writer.backup_root, dry_run=False)
    assert result["ok"] is True
    assert settings.read_text(encoding="utf-8") == expected
    assert stat.S_IMODE(settings.stat().st_mode) == 0o600


def test_explicit_preset_env_and_auth_mode(tmp_path):
    original = (
        "{\n"
        '  "env": {\n'
        '    "ANTHROPIC_API_KEY": "old-key",\n'
        '    "CLAUDE_CODE_DISABLE_ARTIFACT": "1",\n'
        '    "MY_CUSTOM_VAR": "keep-me"\n'
        "  }\n"
        "}\n"
    )
    writer, _ = make_writer(tmp_path, original)
    target = make_target(
        api_key="sk-card",
        settings={
            "env": {
                "ANTHROPIC_AUTH_TOKEN": "preset-token",
                "ENABLE_TOOL_SEARCH": "true",
                "CUSTOM_FLAG": "1",
            },
            "auth_env": "ANTHROPIC_AUTH_TOKEN",
        },
    )
    plan = writer.plan(target)
    text = plan.files[0].new_text
    data = json.loads(text)
    env = data["env"]
    assert env["ANTHROPIC_AUTH_TOKEN"] == "sk-card"
    assert "ANTHROPIC_API_KEY" not in env
    assert "CLAUDE_CODE_DISABLE_ARTIFACT" not in env
    assert env["ENABLE_TOOL_SEARCH"] == "true"
    assert env["CUSTOM_FLAG"] == "1"
    assert env["MY_CUSTOM_VAR"] == "keep-me"
    assert env["ANTHROPIC_BASE_URL"] == "https://api.acme.test"
    assert env["ANTHROPIC_MODEL"] == "claude-sonnet-4-5"


def test_invalid_auth_env_rejected(tmp_path):
    writer, _ = make_writer(tmp_path, None)
    with pytest.raises(WriterError):
        writer.plan(make_target(settings={"auth_env": "BOGUS"}))


def test_needs_routing_for_non_anthropic_upstream(tmp_path):
    writer, _ = make_writer(tmp_path, "{}\n")
    with pytest.raises(NeedsRoutingError):
        writer.plan(make_target(settings={"upstream_format": "openai_chat"}))
    with pytest.raises(NeedsRoutingError):
        writer.plan(make_target(settings={"legacy_protocol": "openai-compatible"}))
    with pytest.raises(NeedsRoutingError):
        writer.plan(make_target(settings={"upstream_format": "gemini_native"}))
    # native Anthropic (new or legacy name) is allowed
    assert writer.plan(make_target(settings={"upstream_format": "anthropic_messages"})).files
    assert writer.plan(make_target(settings={"legacy_protocol": "anthropic-compatible"})).files


def test_parse_error_aborts_without_touching_file(tmp_path):
    original = "{ this is not valid json"
    writer, settings = make_writer(tmp_path, original)
    with pytest.raises(ParseError):
        writer.plan(make_target())
    assert settings.read_text(encoding="utf-8") == original

    writer2, settings2 = make_writer(tmp_path / "second", '{"env": ["not-an-object"]}\n')
    with pytest.raises(ParseError):
        writer2.plan(make_target())
    assert settings2.read_text(encoding="utf-8") == '{"env": ["not-an-object"]}\n'


def test_warnings_and_editor_view(tmp_path):
    writer, settings = make_writer(tmp_path, '{"env": {"MY_VAR": "1"}}\n')
    target = make_target(api_key=None, base_url=None, default_model=None)
    plan = writer.plan(target)
    assert "missing_credential" in plan.warnings
    assert "missing_base_url" in plan.warnings

    view = writer.editor_view(make_target(api_key="sk-secret"))
    assert view["app_id"] == "claude"
    assert view["path"] == str(settings)
    assert view["restart_required"] is False
    assert view["files"][0]["after"]
    assert "api_key" not in view["target"]
    assert "sk-secret" not in json.dumps(view["target"])

    no_content = writer.editor_view(target, include_content=False)
    assert no_content["files"][0]["before"] is None
    assert no_content["files"][0]["after"] is None

    same = writer.switch  # noqa: F841 - attribute present


def test_registry_get_writer(tmp_path):
    writer = get_writer("claude", tmp_path)
    assert isinstance(writer, ClaudeCodeWriter)
    with pytest.raises(UnsupportedAppError):
        get_writer("not-an-app", tmp_path)


# ------------------------------------------------------------ execute_plan


def test_execute_plan_backup_journal_and_second_switch_keeps_first_backup(tmp_path):
    original = '{\n  "env": {\n    "ANTHROPIC_API_KEY": "old-key"\n  }\n}\n'
    writer, settings = make_writer(tmp_path, original)
    journal = IntentJournal(tmp_path / "journal")
    target_a = make_target(api_key="sk-a")
    plan = writer.plan(target_a)

    result = execute_plan(
        plan,
        writer.backup_root,
        journal=journal,
        expected_fingerprints={str(settings): fingerprint(original)},
    )
    assert result["ok"] is True
    assert result["intent_id"] is not None
    assert result["changed_files"] == [str(settings)]
    record = journal.get(result["intent_id"])
    assert record["state"] == "done"
    assert record["app"] == "claude"
    assert len(result["backed_up"]) == 1
    backup_file = Path(result["backed_up"][0])
    assert backup_file.exists()
    assert backup_file.read_text(encoding="utf-8") == original
    assert json.loads(settings.read_text(encoding="utf-8"))["env"]["ANTHROPIC_API_KEY"] == "sk-a"

    # second switch: first-write backup must stay at the original content
    plan_b = writer.plan(make_target(card_id="claude:p2", api_key="sk-b"))
    second = execute_plan(plan_b, writer.backup_root, journal=journal)
    assert json.loads(settings.read_text(encoding="utf-8"))["env"]["ANTHROPIC_API_KEY"] == "sk-b"
    assert second["backed_up"] == [str(backup_file)]
    assert backup_file.read_text(encoding="utf-8") == original
    backups = list((tmp_path / "backups" / "live-first-write").glob("*.bak"))
    assert len(backups) == 1


def test_execute_plan_detects_external_change(tmp_path):
    original = '{\n  "env": {\n    "ANTHROPIC_API_KEY": "old"\n  }\n}\n'
    writer, settings = make_writer(tmp_path, original)
    plan = writer.plan(make_target(api_key="sk-a"))

    user_edit = '{\n  "env": {\n    "ANTHROPIC_API_KEY": "edited-by-user"\n  }\n}\n'
    settings.write_text(user_edit, encoding="utf-8")
    with pytest.raises(ExternalChangeError):
        execute_plan(
            plan,
            writer.backup_root,
            expected_fingerprints={str(settings): fingerprint(original)},
        )
    assert settings.read_text(encoding="utf-8") == user_edit
    assert not (tmp_path / "backups").exists()


def test_execute_plan_dry_run_writes_nothing(tmp_path):
    original = '{\n  "env": {\n    "ANTHROPIC_API_KEY": "old"\n  }\n}\n'
    writer, settings = make_writer(tmp_path, original)
    plan = writer.plan(make_target(api_key="sk-a"))
    result = execute_plan(plan, writer.backup_root, dry_run=True)
    assert result["dry_run"] is True
    assert result["changed_files"] == [str(settings)]
    assert result["backed_up"] == []
    assert result["intent_id"] is None
    assert settings.read_text(encoding="utf-8") == original
    assert not (tmp_path / "backups").exists()


def test_execute_plan_rolls_back_written_files_on_failure(tmp_path):
    first = tmp_path / "first.txt"
    first.write_text("before\n", encoding="utf-8")
    bad_target = tmp_path / "directory-as-file"
    bad_target.mkdir()
    target = ProviderTarget(app_id="claude", name="X", kind="api_key")
    plan = SwitchPlan(
        app_id="claude",
        target=target,
        files=[
            plan_file(first, "first", True, "before\n", "after\n"),
            FilePlan(
                path=bad_target,
                label="bad",
                original_exists=False,
                original_text=None,
                new_text="data\n",
                changed=True,
            ),
        ],
    )
    journal = IntentJournal(tmp_path / "journal")
    with pytest.raises(OSError):
        execute_plan(plan, tmp_path / "backups", journal=journal)
    assert first.read_text(encoding="utf-8") == "before\n"
    failed = journal.list("failed")
    assert len(failed) == 1
    assert "IsADirectoryError" in failed[0]["error"] or "Errno" in failed[0]["error"]


def test_execute_plan_noop_when_nothing_changed(tmp_path):
    original = (
        "{\n"
        '  "env": {\n'
        '    "ANTHROPIC_BASE_URL": "https://api.acme.test",\n'
        '    "ANTHROPIC_API_KEY": "sk-new",\n'
        '    "ANTHROPIC_MODEL": "claude-sonnet-4-5"\n'
        "  }\n"
        "}\n"
    )
    writer, settings = make_writer(tmp_path, original)
    plan = writer.plan(make_target())
    assert plan.files[0].changed is False
    assert "already_active" in plan.warnings
    result = execute_plan(plan, writer.backup_root)
    assert result["changed_files"] == []
    assert result["backed_up"] == []
    assert not (tmp_path / "backups").exists()
    assert settings.read_text(encoding="utf-8") == original


def test_writer_switch_method_reports_preview(tmp_path):
    writer, settings = make_writer(tmp_path, None)
    result = writer.switch(make_target())
    assert result["ok"] is True
    assert result["restart_required"] is False
    assert result["preview"]["changed_file_count"] == 1
    assert "sk-new" not in json.dumps(result["preview"])
    assert json.loads(settings.read_text(encoding="utf-8"))["env"]["ANTHROPIC_API_KEY"] == "sk-new"
