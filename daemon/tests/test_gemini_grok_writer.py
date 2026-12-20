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
from dearsoft_skillsd.config_engine import IntentJournal  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.writers import (  # noqa: E402
    GeminiCliWriter,
    GrokBuildWriter,
    NeedsRoutingError,
    ParseError,
    ProviderTarget,
    WriterError,
    get_writer,
)

GEMINI_ENV = (
    "# gemini env\n"
    "CUSTOM_FLAG=1\n"
    "GEMINI_API_KEY=old-key\n"
    "GOOGLE_GEMINI_BASE_URL=https://old.example\n"
    "GEMINI_MODEL=old-model\n"
)

GEMINI_SETTINGS = (
    "{\n"
    "  // gemini settings\n"
    '  "mcpServers": {"fetch": {"command": "uvx"}},\n'
    '  "security": {\n'
    '    "auth": {\n'
    '      "selectedType": "oauth-personal"\n'
    "    }\n"
    "  },\n"
    '  "theme": "dark"\n'
    "}\n"
)


class MemoryVault:
    def __init__(self):
        self.values = {}

    def set_secret(self, ref, value):
        self.values[ref] = value

    def get_secret(self, ref):
        return self.values.get(ref)

    def delete_secret(self, ref):
        self.values.pop(ref, None)


# ------------------------------------------------------------------ Gemini


def gemini_target(**overrides) -> ProviderTarget:
    base = {
        "app_id": "gemini",
        "name": "Gemini API",
        "card_id": "gemini:c1",
        "kind": "api_key",
        "base_url": "https://api.gemini.test",
        "api_key": "sk-gem",
        "default_model": "gemini-2.5-pro",
        "settings": {"upstream_format": "gemini_native"},
    }
    base.update(overrides)
    return ProviderTarget(**base)


def make_gemini(tmp_path, env_text=None, settings_text=None):
    config_dir = tmp_path / ".gemini"
    config_dir.mkdir(parents=True, exist_ok=True)
    if env_text is not None:
        (config_dir / ".env").write_text(env_text, encoding="utf-8")
    if settings_text is not None:
        (config_dir / "settings.json").write_text(settings_text, encoding="utf-8")
    writer = GeminiCliWriter(config_dir, backup_root=tmp_path / "backups")
    return writer, config_dir


def test_gemini_switch_updates_env_and_settings_surgically(tmp_path):
    writer, config_dir = make_gemini(tmp_path, GEMINI_ENV, GEMINI_SETTINGS)
    plan = writer.plan(gemini_target())
    assert [item.label for item in plan.files] == [".env", "settings.json"]
    assert all(item.changed for item in plan.files)
    assert plan.warnings == []
    assert plan.files[0].mode == 0o600

    expected_env = (
        "# gemini env\n"
        "CUSTOM_FLAG=1\n"
        "GEMINI_API_KEY=sk-gem\n"
        "GOOGLE_GEMINI_BASE_URL=https://api.gemini.test\n"
        "GEMINI_MODEL=gemini-2.5-pro\n"
    )
    assert plan.files[0].new_text == expected_env

    expected_settings = (
        "{\n"
        "  // gemini settings\n"
        '  "mcpServers": {"fetch": {"command": "uvx"}},\n'
        '  "security": {\n'
        '    "auth": {\n'
        '      "selectedType": "gemini-api-key"\n'
        "    }\n"
        "  },\n"
        '  "theme": "dark",\n'
        '  "model": {\n'
        '    "name": "gemini-2.5-pro"\n'
        "  }\n"
        "}\n"
    )
    assert plan.files[1].new_text == expected_settings


def test_gemini_official_restore_removes_managed_values_exactly(tmp_path):
    writer, config_dir = make_gemini(tmp_path, GEMINI_ENV, GEMINI_SETTINGS)
    writer.switch(gemini_target())
    switched_settings = (config_dir / "settings.json").read_text(encoding="utf-8")
    assert '"selectedType": "gemini-api-key"' in switched_settings

    # Second switch is already active.
    again = writer.plan(gemini_target())
    assert again.warnings == ["already_active"]

    result = writer.switch(ProviderTarget(app_id="gemini", name="Official", kind="official"))
    assert result["ok"] is True
    assert result["warnings"] == []
    assert result["restart_required"] is True
    assert (config_dir / ".env").read_text(encoding="utf-8") == (
        "# gemini env\nCUSTOM_FLAG=1\n"
    )
    assert (config_dir / "settings.json").read_text(encoding="utf-8") == GEMINI_SETTINGS


def test_gemini_creates_missing_files_with_private_env_mode(tmp_path):
    writer, config_dir = make_gemini(tmp_path)
    result = writer.switch(gemini_target())
    assert result["ok"] is True
    env_path = config_dir / ".env"
    settings_path = config_dir / "settings.json"
    assert env_path.read_text(encoding="utf-8") == (
        "GOOGLE_GEMINI_BASE_URL=https://api.gemini.test\n"
        "GEMINI_API_KEY=sk-gem\n"
        "GEMINI_MODEL=gemini-2.5-pro\n"
    )
    assert stat.S_IMODE(env_path.stat().st_mode) == 0o600
    assert settings_path.read_text(encoding="utf-8") == (
        "{\n"
        '  "security": {\n'
        '    "auth": {\n'
        '      "selectedType": "gemini-api-key"\n'
        "    }\n"
        "  },\n"
        '  "model": {\n'
        '    "name": "gemini-2.5-pro"\n'
        "  }\n"
        "}\n"
    )

    # Official restore with a settings-only creation: security resets, model goes away.
    writer.switch(ProviderTarget(app_id="gemini", name="Official", kind="official"))
    restored = json.loads(settings_path.read_text(encoding="utf-8"))
    assert restored == {"security": {"auth": {"selectedType": "oauth-personal"}}}
    assert env_path.read_text(encoding="utf-8") == ""


def test_gemini_vertex_and_explicit_env(tmp_path):
    writer, config_dir = make_gemini(tmp_path)
    vertex = gemini_target(
        api_key="sk-v",
        base_url="https://vertex.example",
        default_model="gemini-2.5-flash",
        settings={
            "upstream_format": "gemini_native",
            "vertexai": True,
            "vertex_project": "proj",
            "vertex_location": "us-central1",
        },
    )
    plan = writer.plan(vertex)
    assert plan.warnings == []
    assert plan.files[0].new_text == (
        "GOOGLE_GEMINI_BASE_URL=https://vertex.example\n"
        "GOOGLE_API_KEY=sk-v\n"
        "GEMINI_MODEL=gemini-2.5-flash\n"
        "GOOGLE_GENAI_USE_VERTEXAI=true\n"
        "GOOGLE_CLOUD_PROJECT=proj\n"
        "GOOGLE_CLOUD_LOCATION=us-central1\n"
    )
    assert '"name": "gemini-2.5-flash"' in plan.files[1].new_text

    explicit = gemini_target(
        api_key=None,
        base_url=None,
        default_model=None,
        settings={
            "upstream_format": "gemini_native",
            "env": {
                "GOOGLE_GENAI_USE_VERTEXAI": "true",
                "GOOGLE_API_KEY": "gk",
                "CUSTOM": "x",
            },
        },
    )
    explicit_plan = writer.plan(explicit)
    assert explicit_plan.warnings == []
    assert explicit_plan.files[0].new_text == (
        "GOOGLE_GENAI_USE_VERTEXAI=true\nGOOGLE_API_KEY=gk\nCUSTOM=x\n"
    )
    assert "model" not in json.loads(explicit_plan.files[1].new_text)

    # Official switch removes all managed keys but keeps CUSTOM.
    writer.switch(explicit)
    writer.switch(ProviderTarget(app_id="gemini", name="Official", kind="official"))
    assert (config_dir / ".env").read_text(encoding="utf-8") == "CUSTOM=x\n"


def test_gemini_warnings_parse_errors_and_routing(tmp_path):
    writer, config_dir = make_gemini(tmp_path)
    for fmt in ("openai_chat", "openai_responses", "anthropic_messages"):
        with pytest.raises(NeedsRoutingError):
            writer.plan(gemini_target(settings={"upstream_format": fmt}))
    with pytest.raises(NeedsRoutingError):
        writer.plan(gemini_target(settings={"legacy_protocol": "openai-compatible"}))
    assert writer.plan(gemini_target(settings={"legacy_protocol": "gemini"})).files

    missing_cred = writer.plan(gemini_target(api_key=None))
    assert "missing_credential" in missing_cred.warnings
    assert [item.label for item in missing_cred.files] == [".env", "settings.json"]
    assert missing_cred.files[0].new_text == (
        "GOOGLE_GEMINI_BASE_URL=https://api.gemini.test\n"
        "GEMINI_MODEL=gemini-2.5-pro\n"
    )

    official_missing = writer.plan(
        ProviderTarget(app_id="gemini", name="Official", kind="official")
    )
    assert official_missing.files == []
    assert official_missing.warnings == ["config_file_missing"]

    with pytest.raises(WriterError):
        writer.plan(gemini_target(app_id="codex"))
    assert isinstance(get_writer("gemini", config_dir, tmp_path / "backups"), GeminiCliWriter)

    view = writer.editor_view(gemini_target())
    assert view["path"] == str(config_dir / "settings.json")
    assert view["restart_required"] is True
    assert view["files"][0]["label"] == ".env"

    bad_writer, _ = make_gemini(tmp_path / "bad", "A=1\n", "{ not json")
    with pytest.raises(ParseError):
        bad_writer.plan(gemini_target())

    shape_writer, _ = make_gemini(tmp_path / "shape", None, '{"security": "oops"}\n')
    with pytest.raises(ParseError):
        shape_writer.plan(gemini_target())

    # Existing settings already official/auth with no model -> already_active.
    idle_writer, _ = make_gemini(
        tmp_path / "idle",
        None,
        '{\n  "security": {\n    "auth": {\n      "selectedType": "oauth-personal"\n'
        '    }\n  },\n  "theme": "dark"\n}\n',
    )
    idle = idle_writer.plan(ProviderTarget(app_id="gemini", name="Official", kind="official"))
    assert idle.warnings == ["already_active"]


# -------------------------------------------------------------- Grok Build


def grok_target(**overrides) -> ProviderTarget:
    base = {
        "app_id": "grokbuild",
        "name": "DeepSeek",
        "card_id": "grokbuild:c1",
        "kind": "api_key",
        "base_url": "https://api.deepseek.com",
        "api_key": "sk-new",
        "default_model": "deepseek-chat",
        "settings": {"upstream_format": "openai_responses"},
    }
    base.update(overrides)
    return ProviderTarget(**base)


def make_grok(tmp_path, config_text=None, state_text=None):
    config_dir = tmp_path / ".grok"
    config_dir.mkdir(parents=True, exist_ok=True)
    if config_text is not None:
        (config_dir / "config.toml").write_text(config_text, encoding="utf-8")
    backup_root = tmp_path / "backups"
    state_path = tmp_path / "grok-live-state.json"
    if state_text is not None:
        state_path.write_text(state_text, encoding="utf-8")
    writer = GrokBuildWriter(config_dir, backup_root=backup_root, state_path=state_path)
    return writer, config_dir


def test_grok_creates_config_and_state_with_private_mode(tmp_path):
    writer, config_dir = make_grok(tmp_path)
    assert writer.state_path == tmp_path / "grok-live-state.json"
    result = writer.switch(grok_target())
    assert result["ok"] is True
    assert result["restart_required"] is True
    assert result["warnings"] == []
    config_path = config_dir / "config.toml"
    assert config_path.read_text(encoding="utf-8") == (
        "[models]\n"
        'default = "deepseek"\n'
        "\n"
        '[model."deepseek"]\n'
        'model = "deepseek-chat"\n'
        'base_url = "https://api.deepseek.com"\n'
        'name = "DeepSeek"\n'
        'api_key = "sk-new"\n'
        'api_backend = "responses"\n'
        "context_window = 500000\n"
    )
    assert stat.S_IMODE(config_path.stat().st_mode) == 0o600
    assert json.loads((tmp_path / "grok-live-state.json").read_text(encoding="utf-8")) == {
        "table": "deepseek"
    }
    assert sorted(Path(p).name for p in result["changed_files"]) == [
        "config.toml",
        "grok-live-state.json",
    ]

    again = writer.plan(grok_target())
    assert again.warnings == ["already_active"]
    assert [item.label for item in again.files] == ["config.toml"]


def test_grok_existing_config_keeps_mcp_and_user_model_tables(tmp_path):
    original = (
        "# Grok config\n"
        'approval_mode = "auto"\n'
        "\n"
        "[mcp_servers.fetch]\n"
        'command = "uvx"\n'
        "\n"
        "[models]\n"
        'default = "mine"\n'
        "\n"
        '[model."mine"]\n'
        'model = "grok-4"\n'
        'base_url = "https://x.ai"\n'
        'name = "Mine"\n'
        'api_key = "xai-key"\n'
        'api_backend = "responses"\n'
        "context_window = 200000\n"
    )
    writer, config_dir = make_grok(tmp_path, original)
    plan = writer.plan(grok_target())
    expected = (
        "# Grok config\n"
        'approval_mode = "auto"\n'
        "\n"
        "[mcp_servers.fetch]\n"
        'command = "uvx"\n'
        "\n"
        "[models]\n"
        'default = "deepseek"\n'
        "\n"
        '[model."mine"]\n'
        'model = "grok-4"\n'
        'base_url = "https://x.ai"\n'
        'name = "Mine"\n'
        'api_key = "xai-key"\n'
        'api_backend = "responses"\n'
        "context_window = 200000\n"
        "\n"
        '[model."deepseek"]\n'
        'model = "deepseek-chat"\n'
        'base_url = "https://api.deepseek.com"\n'
        'name = "DeepSeek"\n'
        'api_key = "sk-new"\n'
        'api_backend = "responses"\n'
        "context_window = 500000\n"
    )
    assert plan.files[0].new_text == expected
    assert [item.label for item in plan.files] == ["config.toml", "grok-live-state.json"]


def test_grok_switch_removes_previous_writer_table(tmp_path):
    writer, config_dir = make_grok(tmp_path)
    writer.switch(grok_target())
    beta = grok_target(
        name="Beta",
        base_url="https://beta.example",
        api_key="sk-beta",
        default_model="beta-1",
        settings={"upstream_format": "openai_responses", "context_window": 200000},
    )
    result = writer.switch(beta)
    assert result["ok"] is True
    text = (config_dir / "config.toml").read_text(encoding="utf-8")
    assert "[models]\ndefault = \"beta\"\n" in text
    assert '[model."beta"]\nmodel = "beta-1"' in text
    assert "deepseek" not in text
    assert "sk-new" not in text
    assert json.loads((tmp_path / "grok-live-state.json").read_text(encoding="utf-8")) == {
        "table": "beta"
    }


def test_grok_official_removes_model_table_and_default(tmp_path):
    config_text = (
        "[mcp_servers.fetch]\n"
        'command = "uvx"\n'
        "\n"
        "[models]\n"
        'default = "deepseek"\n'
        "\n"
        '[model."deepseek"]\n'
        'model = "deepseek-chat"\n'
        'base_url = "https://api.deepseek.com"\n'
        'name = "DeepSeek"\n'
        'api_key = "sk-new"\n'
        'api_backend = "responses"\n'
        "context_window = 500000\n"
    )
    writer, config_dir = make_grok(
        tmp_path, config_text, state_text='{"table": "deepseek"}\n'
    )
    official = ProviderTarget(app_id="grokbuild", name="Official", kind="official")
    plan = writer.plan(official)
    assert [item.label for item in plan.files] == ["config.toml", "grok-live-state.json"]
    assert plan.files[0].new_text == (
        "[mcp_servers.fetch]\n"
        'command = "uvx"\n'
        "\n"
    )
    assert plan.files[1].new_text == '{"table": null}\n'
    result = writer.switch(official)
    assert result["warnings"] == []
    assert json.loads((tmp_path / "grok-live-state.json").read_text(encoding="utf-8")) == {
        "table": None
    }

    missing_writer, _ = make_grok(tmp_path / "missing")
    empty = missing_writer.plan(official)
    assert empty.files == []
    assert empty.warnings == ["config_file_missing"]


def test_grok_env_key_profile_context_and_validation(tmp_path):
    writer, config_dir = make_grok(tmp_path)
    target = grok_target(
        name="Env Provider",
        api_key=None,
        default_model="grok-4",
        settings={
            "upstream_format": "openai_responses",
            "env_key": "XAI_API_KEY",
            "context_window": 131072,
            "profile": "My Profile!",
            "reasoning_summary": "auto",
        },
    )
    plan = writer.plan(target)
    text = plan.files[0].new_text
    assert '[model."my-profile"]\n' in text
    assert 'default = "my-profile"' in text
    assert 'env_key = "XAI_API_KEY"' in text
    assert "api_key =" not in text
    assert "context_window = 131072\n" in text
    assert 'reasoning_summary = "auto"' in text
    assert writer.plan(
        grok_target(
            settings={
                "upstream_format": "openai_responses",
                "context_window": 1,
                "one_million": True,
            }
        )
    ).files[0].new_text.endswith("context_window = 1000000\n")

    with pytest.raises(WriterError):
        writer.plan(grok_target(default_model=None))
    with pytest.raises(WriterError):
        writer.plan(grok_target(base_url=None))
    with pytest.raises(WriterError):
        writer.plan(grok_target(api_key=None))
    with pytest.raises(WriterError):
        writer.plan(
            grok_target(settings={"upstream_format": "openai_responses", "context_window": 0})
        )
    with pytest.raises(WriterError):
        writer.plan(
            grok_target(
                api_key=None,
                settings={"upstream_format": "openai_responses", "env_key": "  "},
            )
        )

    view = writer.editor_view(grok_target())
    assert view["path"] == str(config_dir / "config.toml")
    assert view["restart_required"] is True
    assert isinstance(
        get_writer("grokbuild", config_dir, tmp_path / "backups"), GrokBuildWriter
    )
    with pytest.raises(WriterError):
        writer.plan(grok_target(app_id="codex"))


def test_grok_needs_routing_rules(tmp_path):
    writer, _ = make_grok(tmp_path)
    for fmt in ("openai_chat", "anthropic_messages", "gemini_native"):
        with pytest.raises(NeedsRoutingError):
            writer.plan(grok_target(settings={"upstream_format": fmt}))
    with pytest.raises(NeedsRoutingError):
        writer.plan(grok_target(settings={"legacy_protocol": "openai-compatible"}))
    for fmt in (None, "openai_responses", "responses"):
        plan = writer.plan(grok_target(settings={"upstream_format": fmt}))
        assert plan.files


# ------------------------------------------------------- service integration


def test_switch_service_gemini_and_grokbuild(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    home = tmp_path / "home"
    (home / ".gemini").mkdir(parents=True)
    (home / ".grok").mkdir(parents=True)
    (home / ".gemini" / "settings.json").write_text(
        '{\n  "theme": "dark"\n}\n', encoding="utf-8"
    )
    cards = AppProviderStore(store, vault=vault)
    service = AppSwitchService(
        store,
        vault=vault,
        backup_root=tmp_path / "backups",
        journal=IntentJournal(tmp_path / "journal"),
        home=home,
        platform="linux",
        env={},
    )

    gem_card = cards.create_card(
        "gemini",
        {
            "name": "Gem",
            "base_url": "https://api.gemini.test",
            "api_key": "sk-gem",
            "default_model": "gemini-2.5-pro",
        },
    )
    result = service.switch("gemini", gem_card["id"])
    assert result["ok"] is True
    assert result["state"]["active_card_id"] == gem_card["id"]
    env_text = (home / ".gemini" / ".env").read_text(encoding="utf-8")
    assert "GEMINI_API_KEY=sk-gem" in env_text
    settings_data = json.loads((home / ".gemini" / "settings.json").read_text(encoding="utf-8"))
    assert settings_data["theme"] == "dark"
    assert settings_data["security"]["auth"]["selectedType"] == "gemini-api-key"
    assert settings_data["model"]["name"] == "gemini-2.5-pro"
    status = service.status("gemini")
    assert status["config_path"] == str(home / ".gemini" / "settings.json")
    assert status["supported_writer"] is True
    official = service.switch_official("gemini")
    assert official["state"]["active_card_id"] is None
    assert json.loads((home / ".gemini" / "settings.json").read_text(encoding="utf-8"))[
        "security"
    ]["auth"]["selectedType"] == "oauth-personal"

    grok_card = cards.create_card(
        "grokbuild",
        {
            "name": "DeepSeek",
            "base_url": "https://api.deepseek.com",
            "api_key": "sk-ds",
            "default_model": "deepseek-chat",
        },
    )
    assert grok_card["upstream_format"] == "openai_responses"
    grok_result = service.switch("grokbuild", grok_card["id"])
    assert grok_result["ok"] is True
    config_text = (home / ".grok" / "config.toml").read_text(encoding="utf-8")
    assert '[model."deepseek"]' in config_text
    assert "api_key = \"sk-ds\"" in config_text
    assert json.loads((tmp_path / "grok-live-state.json").read_text(encoding="utf-8")) == {
        "table": "deepseek"
    }
    grok_status = service.status("grokbuild")
    assert grok_status["config_path"] == str(home / ".grok" / "config.toml")
    assert grok_status["active_card"]["id"] == grok_card["id"]
    grok_official = service.switch_official("grokbuild")
    assert grok_official["ok"] is True
    assert "deepseek" not in (home / ".grok" / "config.toml").read_text(encoding="utf-8")
    assert json.loads((tmp_path / "grok-live-state.json").read_text(encoding="utf-8")) == {
        "table": None
    }
    assert cards.delete_card(grok_card["id"]) is True
