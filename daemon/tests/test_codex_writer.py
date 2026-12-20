from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore  # noqa: E402
from dearsoft_skillsd.app_switching import AppSwitchService  # noqa: E402
from dearsoft_skillsd.config_engine import IntentJournal, TomlDocument, fingerprint  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.writers import (  # noqa: E402
    CodexWriter,
    NeedsRoutingError,
    ProviderTarget,
    WriterError,
    build_model_catalog,
    execute_plan,
    get_writer,
)
from dearsoft_skillsd.writers.base import plan_file  # noqa: E402


class MemoryVault:
    def __init__(self):
        self.values = {}

    def set_secret(self, ref, value):
        self.values[ref] = value

    def get_secret(self, ref):
        return self.values.get(ref)

    def delete_secret(self, ref):
        self.values.pop(ref, None)


def make_target(**overrides) -> ProviderTarget:
    base = {
        "app_id": "codex",
        "name": "DeepSeek",
        "card_id": "codex:c1",
        "kind": "api_key",
        "base_url": "https://api.deepseek.com",
        "api_key": "sk-new",
        "default_model": "deepseek-chat",
        "settings": {"reasoning_effort": "high", "upstream_format": "openai_responses"},
    }
    base.update(overrides)
    return ProviderTarget(**base)


def make_writer(tmp_path, config_text=None, auth_text=None, stash_text=None):
    config_dir = tmp_path / ".codex"
    config_dir.mkdir(parents=True, exist_ok=True)
    if config_text is not None:
        (config_dir / "config.toml").write_text(config_text, encoding="utf-8")
    if auth_text is not None:
        (config_dir / "auth.json").write_text(auth_text, encoding="utf-8")
    backup_root = tmp_path / "backups"
    stash_path = tmp_path / "codex-login-stash.json"
    if stash_text is not None:
        stash_path.write_text(stash_text, encoding="utf-8")
    writer = CodexWriter(config_dir, backup_root=backup_root, stash_path=stash_path)
    return writer, config_dir


def test_switch_updates_key_fields_and_preserves_mcp_comments(tmp_path):
    original = (
        "# Codex config\n"
        'model_provider = "openai"\n'
        'model = "gpt-5"\n'
        'approval_policy = "on-request"\n'
        "\n"
        "[mcp_servers.fetch]\n"
        'command = "uvx"\n'
        'args = ["mcp-server-fetch"]\n'
        "\n"
        "[model_providers.custom]\n"
        'name = "old"\n'
        'base_url = "https://old.example"\n'
        'wire_api = "responses"\n'
        'experimental_bearer_token = "old-key"\n'
    )
    writer, config_dir = make_writer(tmp_path, original)
    plan = writer.plan(make_target())
    assert len(plan.files) == 1
    assert plan.files[0].label == "config.toml"
    expected = (
        "# Codex config\n"
        'model_provider = "custom"\n'
        'model = "deepseek-chat"\n'
        'approval_policy = "on-request"\n'
        'model_reasoning_effort = "high"\n'
        "\n"
        "[mcp_servers.fetch]\n"
        'command = "uvx"\n'
        'args = ["mcp-server-fetch"]\n'
        "\n"
        "[model_providers.custom]\n"
        'name = "DeepSeek"\n'
        'base_url = "https://api.deepseek.com"\n'
        'wire_api = "responses"\n'
        'experimental_bearer_token = "sk-new"\n'
    )
    assert plan.files[0].new_text == expected
    assert (config_dir / "config.toml").read_text(encoding="utf-8") == original
    assert plan.warnings == []
    assert writer.restart_required is True


def test_new_config_file_created(tmp_path):
    writer, config_dir = make_writer(tmp_path, None)
    target = make_target(
        name="OpenAI Compat",
        base_url="https://api.example/v1",
        api_key="sk-test",
        default_model="gpt-5",
        settings={"reasoning_effort": "medium", "upstream_format": "openai_responses"},
    )
    plan = writer.plan(target)
    expected = (
        'model_provider = "custom"\n'
        'model = "gpt-5"\n'
        'model_reasoning_effort = "medium"\n'
        "\n"
        "[model_providers.custom]\n"
        'name = "OpenAI Compat"\n'
        'base_url = "https://api.example/v1"\n'
        'wire_api = "responses"\n'
        'experimental_bearer_token = "sk-test"\n'
    )
    assert plan.files[0].new_text == expected
    assert plan.files[0].original_exists is False

    result = execute_plan(plan, writer.backup_root)
    assert result["ok"] is True
    path = config_dir / "config.toml"
    assert path.read_text(encoding="utf-8") == expected
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_context_window_and_one_million_toggle(tmp_path):
    writer, config_dir = make_writer(tmp_path, 'model_provider = "openai"\nmodel = "gpt-5"\n')
    target = make_target(
        default_model="gpt-5",
        settings={"upstream_format": "openai_responses", "one_million": True},
    )
    plan = writer.plan(target)
    document = TomlDocument(plan.files[0].new_text)
    assert document.get_value(None, "model_context_window") == 1000000
    assert document.get_value(None, "model_auto_compact_token_limit") == 900000
    assert document.get_value("model_providers.custom", "experimental_bearer_token") == "sk-new"

    explicit = make_target(
        default_model="gpt-5",
        settings={
            "upstream_format": "openai_responses",
            "context_window": 200000,
            "auto_compact_token_limit": 150000,
        },
    )
    doc2 = TomlDocument(writer.plan(explicit).files[0].new_text)
    assert doc2.get_value(None, "model_context_window") == 200000
    assert doc2.get_value(None, "model_auto_compact_token_limit") == 150000

    # switching to a provider without context settings removes the managed keys
    config_dir.joinpath("config.toml").write_text(plan.files[0].new_text, encoding="utf-8")
    plain = make_target(
        default_model="gpt-5",
        settings={"upstream_format": "openai_responses"},
    )
    doc3 = TomlDocument(writer.plan(plain).files[0].new_text)
    assert doc3.get_value(None, "model_context_window") is None
    assert doc3.get_value(None, "model_auto_compact_token_limit") is None


def test_model_catalog_generation_from_mappings(tmp_path):
    mappings = [
        {
            "role": "main",
            "display_name": "DeepSeek Flash",
            "requested_model": "deepseek-flash",
            "supports_1m": False,
            "extras": {"context_window": 1048576, "reasoning_levels": ["low", "high"]},
        },
        {
            "role": "haiku",
            "display_name": "DeepSeek Lite",
            "requested_model": "deepseek-lite",
            "supports_1m": True,
            "extras": {},
        },
    ]
    catalog = build_model_catalog(mappings)
    assert [model["slug"] for model in catalog["models"]] == ["deepseek-flash", "deepseek-lite"]
    first, second = catalog["models"]
    assert first["display_name"] == "DeepSeek Flash"
    assert first["context_window"] == 1048576
    assert first["max_context_window"] == 1048576
    assert first["supported_reasoning_levels"] == [
        {"effort": "low", "description": "low"},
        {"effort": "high", "description": "high"},
    ]
    assert first["priority"] == 1
    assert first["visibility"] == "list"
    assert first["supported_in_api"] is True
    assert second["context_window"] == 1000000
    assert second["max_context_window"] == 1000000
    assert second["auto_compact_token_limit"] == 900000
    assert second["priority"] == 2

    writer, config_dir = make_writer(tmp_path, 'model_provider = "openai"\nmodel = "gpt-5"\n')
    target = make_target(
        default_model=None,
        settings={"upstream_format": "openai_responses", "model_mappings": mappings},
    )
    plan = writer.plan(target)
    labels = [item.label for item in plan.files]
    assert labels == ["config.toml", "dearsoft-model-catalog.json"]
    config_plan, catalog_plan = plan.files
    doc = TomlDocument(config_plan.new_text)
    assert doc.get_value(None, "model") == "deepseek-flash"
    assert doc.get_value(None, "model_catalog_json") == str(writer.catalog_path)
    assert json.loads(catalog_plan.new_text) == catalog

    result = execute_plan(plan, writer.backup_root)
    assert result["ok"] is True
    catalog_path = config_dir / "dearsoft-model-catalog.json"
    assert json.loads(catalog_path.read_text(encoding="utf-8")) == catalog
    assert str(catalog_path) in (config_dir / "config.toml").read_text(encoding="utf-8")

    no_mapping_target = make_target(
        default_model="gpt-5",
        settings={"upstream_format": "openai_responses"},
    )
    plan2 = writer.plan(no_mapping_target)
    assert [item.label for item in plan2.files] == ["config.toml"]
    assert TomlDocument(plan2.files[0].new_text).get_value(None, "model_catalog_json") is None
    assert catalog_path.exists()  # generated file is left in place


def test_auth_json_stash_delete_and_restore(tmp_path):
    original_config = (
        "# keep\n"
        'model_provider = "openai"\n'
        'model = "gpt-5"\n'
        'approval_policy = "on-request"\n'
        "\n"
        "[mcp_servers.fetch]\n"
        'command = "uvx"\n'
    )
    official_auth = '{"OPENAI_API_KEY": "official-login-cache"}\n'
    writer, config_dir = make_writer(tmp_path, original_config, auth_text=official_auth)
    journal = IntentJournal(tmp_path / "journal")
    target = make_target(
        name="Beta",
        base_url="https://beta.example",
        api_key="sk-beta",
        default_model="gpt-5",
        settings={"upstream_format": "openai_responses"},
    )
    plan = writer.plan(target)
    assert [item.label for item in plan.files] == [
        "config.toml",
        "codex-login-stash.json",
        "auth.json",
    ]
    stash_plan = next(item for item in plan.files if item.label == "codex-login-stash.json")
    auth_plan = next(item for item in plan.files if item.label == "auth.json")
    assert stash_plan.new_text == official_auth
    assert auth_plan.new_text is None

    result = execute_plan(
        plan,
        writer.backup_root,
        journal=journal,
        expected_fingerprints={str(config_dir / "config.toml"): fingerprint(original_config)},
    )
    assert result["ok"] is True
    assert not (config_dir / "auth.json").exists()
    stash_path = tmp_path / "codex-login-stash.json"
    assert stash_path.read_text(encoding="utf-8") == official_auth
    assert stat.S_IMODE(stash_path.stat().st_mode) == 0o600
    config_text = (config_dir / "config.toml").read_text(encoding="utf-8")
    doc = TomlDocument(config_text)
    assert doc.get_value(None, "model_provider") == "custom"
    assert doc.get_value("model_providers.custom", "base_url") == "https://beta.example"
    assert doc.get_value("model_providers.custom", "experimental_bearer_token") == "sk-beta"
    assert "experimental_bearer_token" not in (config_dir / "auth.json").read_text() if (config_dir / "auth.json").exists() else True
    assert "official-login-cache" not in config_text

    # switch back to official: config cleaned and auth.json restored from stash
    official = writer.plan(ProviderTarget(app_id="codex", name="OpenAI Official", kind="official"))
    labels = [item.label for item in official.files]
    assert "auth.json" in labels
    auth_restore = next(item for item in official.files if item.label == "auth.json")
    assert auth_restore.new_text == official_auth
    execute_plan(official, writer.backup_root, journal=journal)
    assert (config_dir / "auth.json").read_text(encoding="utf-8") == official_auth
    restored = (config_dir / "config.toml").read_text(encoding="utf-8")
    assert "model_provider" not in restored
    assert "model_providers.custom" not in restored
    assert "approval_policy" in restored
    assert "[mcp_servers.fetch]" in restored
    assert restored == (
        "# keep\n"
        'approval_policy = "on-request"\n'
        "\n"
        "[mcp_servers.fetch]\n"
        'command = "uvx"\n'
        "\n"
    )


def test_keep_official_login_preserves_auth_json(tmp_path):
    writer, config_dir = make_writer(
        tmp_path,
        'model_provider = "openai"\nmodel = "gpt-5"\n',
        auth_text='{"token": "official"}\n',
    )
    target = make_target(
        settings={"upstream_format": "openai_responses", "keep_official_login": True}
    )
    plan = writer.plan(target)
    assert [item.label for item in plan.files] == ["config.toml"]
    execute_plan(plan, writer.backup_root)
    assert (config_dir / "auth.json").read_text(encoding="utf-8") == '{"token": "official"}\n'
    assert not (tmp_path / "codex-login-stash.json").exists()
    assert "sk-new" in (config_dir / "config.toml").read_text(encoding="utf-8")


def test_official_restore_keeps_other_provider_tables(tmp_path):
    original = (
        'model_provider = "openai"\n'
        'model = "gpt-5"\n'
        "\n"
        "[mcp_servers.fetch]\n"
        'command = "uvx"\n'
        "\n"
        "[model_providers.other]\n"
        'name = "other"\n'
        'base_url = "https://other.example"\n'
        "\n"
        "[model_providers.custom]\n"
        'name = "old"\n'
        'base_url = "https://old.example"\n'
        'wire_api = "responses"\n'
        'experimental_bearer_token = "old"\n'
    )
    writer, _ = make_writer(tmp_path, original)
    plan = writer.plan(ProviderTarget(app_id="codex", name="OpenAI Official", kind="official"))
    text = plan.files[0].new_text
    assert "[mcp_servers.fetch]" in text
    assert "[model_providers.other]" in text
    assert 'base_url = "https://other.example"' in text
    assert "model_providers.custom" not in text
    assert "experimental_bearer_token" not in text
    assert "model_provider =" not in text
    assert 'model = "gpt-5"' not in text


def test_official_without_stash_leaves_auth_untouched(tmp_path):
    writer, config_dir = make_writer(
        tmp_path,
        'model_provider = "custom"\nmodel = "gpt-5"\n',
        auth_text='{"token": "official"}\n',
    )
    plan = writer.plan(ProviderTarget(app_id="codex", name="OpenAI Official", kind="official"))
    assert [item.label for item in plan.files] == ["config.toml"]
    execute_plan(plan, writer.backup_root)
    assert (config_dir / "auth.json").read_text(encoding="utf-8") == '{"token": "official"}\n'


def test_needs_routing_for_non_responses_upstream(tmp_path):
    writer, _ = make_writer(tmp_path, "{}\n".replace("{}\n", ""))
    for fmt in ("openai_chat", "anthropic_messages", "gemini_native"):
        with pytest.raises(NeedsRoutingError):
            writer.plan(make_target(settings={"upstream_format": fmt}))
    with pytest.raises(NeedsRoutingError):
        writer.plan(make_target(settings={"legacy_protocol": "openai-compatible"}))
    with pytest.raises(NeedsRoutingError):
        writer.plan(make_target(settings={"legacy_protocol": "anthropic-compatible"}))
    assert writer.plan(make_target(settings={"upstream_format": "openai_responses"})).files
    assert writer.plan(make_target(settings={"upstream_format": "responses"})).files
    assert writer.plan(make_target(settings={})).files


def test_warnings_editor_view_and_already_active(tmp_path):
    writer, config_dir = make_writer(tmp_path, None)
    bare = make_target(
        base_url=None,
        api_key=None,
        default_model=None,
        settings={"upstream_format": "openai_responses"},
    )
    plan = writer.plan(bare)
    assert "missing_base_url" in plan.warnings
    assert "missing_credential" in plan.warnings
    assert "missing_model" in plan.warnings

    view = writer.editor_view(make_target())
    assert view["app_id"] == "codex"
    assert view["path"] == str(config_dir / "config.toml")
    assert view["restart_required"] is True
    assert view["files"][0]["after"]
    assert "api_key" not in view["target"]

    target = make_target()
    writer.switch(target)
    again = writer.plan(target)
    assert all(not item.changed for item in again.files)
    assert "already_active" in again.warnings

    with pytest.raises(WriterError):
        writer.plan(ProviderTarget(app_id="claude", name="X"))


def test_codex_service_integration_with_catalog(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    home = tmp_path / "home"
    (home / ".codex").mkdir(parents=True)
    config_path = home / ".codex" / "config.toml"
    config_path.write_text('model_provider = "openai"\nmodel = "gpt-5"\n', encoding="utf-8")
    (home / ".codex" / "auth.json").write_text('{"token": "official"}\n', encoding="utf-8")

    cards = AppProviderStore(store, vault=vault)
    card = cards.create_card(
        "codex",
        {
            "name": "DeepSeek",
            "base_url": "https://api.deepseek.com",
            "api_key": "sk-new",
            "default_model": "deepseek-chat",
            "settings": {"reasoning_effort": "high"},
            "model_mappings": [
                {
                    "role": "main",
                    "display_name": "DeepSeek Flash",
                    "requested_model": "deepseek-flash",
                    "extras": {"context_window": 131072},
                }
            ],
        },
    )
    assert card["upstream_format"] == "openai_responses"

    service = AppSwitchService(
        store,
        vault=vault,
        backup_root=tmp_path / "backups",
        journal=IntentJournal(tmp_path / "journal"),
        home=home,
        platform="linux",
        env={},
    )
    view = service.editor_view("codex", card["id"])
    assert view["path"] == str(config_path)
    assert any(item["label"] == "dearsoft-model-catalog.json" for item in view["files"])

    result = service.switch("codex", card["id"])
    assert result["ok"] is True
    assert result["restart_required"] is True
    assert result["state"]["active_card_id"] == card["id"]
    assert not (home / ".codex" / "auth.json").exists()
    assert (tmp_path / "codex-login-stash.json").read_text(encoding="utf-8") == '{"token": "official"}\n'
    catalog_path = home / ".codex" / "dearsoft-model-catalog.json"
    assert json.loads(catalog_path.read_text(encoding="utf-8"))["models"][0]["slug"] == "deepseek-flash"
    doc = TomlDocument(config_path.read_text(encoding="utf-8"))
    assert doc.get_value(None, "model_provider") == "custom"
    assert doc.get_value(None, "model") == "deepseek-chat"
    assert doc.get_value(None, "model_catalog_json") == str(catalog_path)
    assert doc.get_value("model_providers.custom", "experimental_bearer_token") == "sk-new"

    status = service.status("codex")
    assert status["config_path"] == str(config_path)
    assert status["supported_writer"] is True

    official = service.switch_official("codex")
    assert official["state"]["active_card_id"] is None
    assert (home / ".codex" / "auth.json").read_text(encoding="utf-8") == '{"token": "official"}\n'
