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
from dearsoft_skillsd.config_engine import IntentJournal, loads_jsonc  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.writers import (  # noqa: E402
    CodeBuddyWriter,
    CopilotWriter,
    NeedsRoutingError,
    OpenCodeWriter,
    ParseError,
    PiWriter,
    ProviderTarget,
    QoderWriter,
    WorkBuddyWriter,
    WriterError,
    ZCodeWriter,
    additive_key,
    get_writer,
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


def official(app_id, card_id):
    return ProviderTarget(
        app_id=app_id, name="Official", kind="official", card_id=card_id, settings={}
    )


# ------------------------------------------------------------------ OpenCode


def test_opencode_switch_surgical_comment_preservation_and_remove(tmp_path):
    config_dir = tmp_path / ".config" / "opencode"
    config_dir.mkdir(parents=True)
    path = config_dir / "opencode.jsonc"
    path.write_text(
        "{\n"
        "  // my opencode\n"
        '  "model": "mine/model",\n'
        '  "provider": {\n'
        '    "mine": {\n'
        '      "npm": "@ai-sdk/openai-compatible",\n'
        '      "options": {"baseURL": "https://mine.example"},\n'
        '      "models": {"m": {"name": "M"}}\n'
        "    }\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    writer = OpenCodeWriter(config_dir, backup_root=tmp_path / "backups")
    target = ProviderTarget(
        app_id="opencode",
        name="Acme",
        card_id="opencode:card1",
        kind="api_key",
        base_url="https://acme.example/v1",
        api_key="sk-o",
        default_model="acme-1",
        settings={"upstream_format": "openai_chat"},
    )
    assert additive_key(target) == "opencode-card1"
    assert writer.config_path == path
    plan = writer.plan(target)
    assert plan.files[0].path == path
    assert plan.files[0].mode == 0o600
    assert plan.warnings == []
    result = writer.switch(target)
    assert result["ok"] is True
    raw = path.read_text(encoding="utf-8")
    assert "// my opencode" in raw
    assert "https://mine.example" in raw
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    data = loads_jsonc(raw)
    assert data["model"] == "mine/model"
    assert "mine" in data["provider"]
    assert data["provider"]["opencode-card1"] == {
        "npm": "@ai-sdk/openai-compatible",
        "name": "Acme",
        "options": {
            "baseURL": "https://acme.example/v1",
            "apiKey": "sk-o",
        },
        "models": {"acme-1": {"name": "acme-1"}},
    }
    assert writer.plan(target).warnings == ["already_active"]

    official_target = official("opencode", "opencode:card1")
    remove_plan = writer.plan(official_target)
    assert remove_plan.files[0].changed is True
    writer.switch(official_target)
    data = loads_jsonc(path.read_text(encoding="utf-8"))
    assert set(data["provider"].keys()) == {"mine"}
    assert "// my opencode" in path.read_text(encoding="utf-8")

    no_active = writer.plan(
        ProviderTarget(app_id="opencode", name="Official", kind="official")
    )
    assert no_active.files == []
    assert no_active.warnings == ["no_active_card"]

    with pytest.raises(WriterError):
        writer.plan(
            ProviderTarget(
                app_id="opencode",
                name="NoURL",
                card_id="opencode:card2",
                kind="api_key",
                api_key="k",
                default_model="m",
            )
        )
    bad = config_dir / "opencode.json"
    bad.write_text('{"provider": "oops"}\n', encoding="utf-8")
    path.unlink()
    bad_writer = OpenCodeWriter(config_dir, backup_root=tmp_path / "backups")
    with pytest.raises(ParseError):
        bad_writer.plan(target)


# ------------------------------------------------------------------------ Pi


def test_pi_switch_and_official_remove(tmp_path):
    config_dir = tmp_path / ".pi" / "agent"
    config_dir.mkdir(parents=True)
    path = config_dir / "models.json"
    path.write_text(
        "{\n"
        '  "providers": {\n'
        '    "other": {"name": "Other", "baseUrl": "https://other.example", '
        '"api": "openai-completions", "models": [{"id": "x"}]}\n'
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    writer = PiWriter(config_dir, backup_root=tmp_path / "backups")
    target = ProviderTarget(
        app_id="pi",
        name="DeepSeek",
        card_id="pi:card1",
        kind="api_key",
        base_url="https://api.deepseek.com",
        api_key="sk-ds",
        default_model="deepseek-chat",
        settings={"upstream_format": "openai_chat"},
    )
    plan = writer.plan(target)
    assert plan.files[0].mode == 0o600
    result = writer.switch(target)
    assert result["ok"] is True
    data = loads_jsonc(path.read_text(encoding="utf-8"))
    assert set(data["providers"].keys()) == {"other", "pi-card1"}
    assert data["providers"]["other"]["baseUrl"] == "https://other.example"
    assert data["providers"]["pi-card1"] == {
        "name": "DeepSeek",
        "baseUrl": "https://api.deepseek.com",
        "api": "openai-completions",
        "apiKey": "sk-ds",
        "models": [{"id": "deepseek-chat"}],
    }
    assert writer.plan(target).warnings == ["already_active"]
    writer.switch(official("pi", "pi:card1"))
    data = loads_jsonc(path.read_text(encoding="utf-8"))
    assert set(data["providers"].keys()) == {"other"}

    no_model = ProviderTarget(
        app_id="pi", name="X", card_id="pi:card2", kind="api_key",
        base_url="https://x.example", api_key="k", settings={"upstream_format": "openai_chat"},
    )
    with pytest.raises(WriterError):
        writer.plan(no_model)
    with pytest.raises(WriterError):
        writer.plan(
            ProviderTarget(
                app_id="pi", name="X", card_id="pi:card3", kind="api_key",
                api_key="k", default_model="m",
                settings={"upstream_format": "openai_chat"},
            )
        )
    path.write_text('{"providers": []}\n', encoding="utf-8")
    with pytest.raises(ParseError):
        writer.plan(target)
    assert isinstance(get_writer("pi", config_dir, tmp_path / "backups"), PiWriter)


# ------------------------------------------------------------------- Copilot


def test_copilot_providers_and_models_arrays(tmp_path):
    config_dir = tmp_path / ".copilot"
    config_dir.mkdir(parents=True)
    path = config_dir / "providers.json"
    path.write_text(
        "{\n"
        '  "providers": [{"name": "other", "type": "openai", "wireApi": "completions", '
        '"baseUrl": "https://other.example", "apiKey": "ok"}],\n'
        '  "models": [{"id": "o1", "provider": "other"}]\n'
        "}\n",
        encoding="utf-8",
    )
    writer = CopilotWriter(config_dir, backup_root=tmp_path / "backups")
    target = ProviderTarget(
        app_id="copilot",
        name="DeepSeek",
        card_id="copilot:card1",
        kind="api_key",
        base_url="https://api.deepseek.com/v1",
        api_key="sk-c",
        settings={
            "upstream_format": "openai_responses",
            "models": [
                {
                    "id": "deepseek-chat",
                    "name": "DeepSeek Chat",
                    "maxContextWindowTokens": 128000,
                    "maxOutputTokens": 8192,
                }
            ],
        },
    )
    writer.switch(target)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert [p["name"] for p in data["providers"]] == ["other", "copilot-card1"]
    assert data["providers"][1] == {
        "name": "copilot-card1",
        "type": "openai",
        "wireApi": "responses",
        "baseUrl": "https://api.deepseek.com/v1",
        "apiKey": "sk-c",
    }
    assert data["models"][0] == {"id": "o1", "provider": "other"}
    assert data["models"][1] == {
        "id": "deepseek-chat",
        "provider": "copilot-card1",
        "name": "DeepSeek Chat",
        "maxContextWindowTokens": 128000,
        "maxOutputTokens": 8192,
    }
    assert writer.plan(target).warnings == ["already_active"]
    writer.switch(official("copilot", "copilot:card1"))
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {
        "providers": [
            {
                "name": "other",
                "type": "openai",
                "wireApi": "completions",
                "baseUrl": "https://other.example",
                "apiKey": "ok",
            }
        ],
        "models": [{"id": "o1", "provider": "other"}],
    }
    assert writer.plan(official("copilot", "copilot:card1")).warnings == ["already_active"]

    with pytest.raises(WriterError):
        writer.plan(
            ProviderTarget(
                app_id="copilot", name="NoModel", card_id="copilot:card2",
                kind="api_key", base_url="https://x.example", api_key="k",
                settings={"upstream_format": "openai_chat"},
            )
        )
    with pytest.raises(NeedsRoutingError):
        writer.plan(
            ProviderTarget(
                app_id="copilot", name="Gem", card_id="copilot:card3", kind="api_key",
                base_url="https://g.example", api_key="k", default_model="gemini-2.5-pro",
                settings={"upstream_format": "gemini_native"},
            )
        )
    path.write_text("[]\n", encoding="utf-8")
    with pytest.raises(ParseError):
        writer.plan(target)
    assert isinstance(get_writer("copilot", config_dir, tmp_path / "backups"), CopilotWriter)


def test_copilot_creates_missing_file(tmp_path):
    config_dir = tmp_path / ".copilot"
    config_dir.mkdir(parents=True)
    writer = CopilotWriter(config_dir, backup_root=tmp_path / "backups")
    target = ProviderTarget(
        app_id="copilot", name="Anthropic", card_id="copilot:c1", kind="api_key",
        base_url="https://api.anthropic.com", api_key="sk-a", default_model="claude-sonnet-5",
        settings={"upstream_format": "anthropic_messages"},
    )
    plan = writer.plan(target)
    assert plan.warnings == []
    writer.switch(target)
    data = json.loads((config_dir / "providers.json").read_text(encoding="utf-8"))
    assert data["providers"][0] == {
        "name": "copilot-c1",
        "type": "anthropic",
        "baseUrl": "https://api.anthropic.com",
        "apiKey": "sk-a",
    }
    assert data["models"] == [{"id": "claude-sonnet-5", "provider": "copilot-c1"}]


# ------------------------------------------------------------------ CodeBuddy


def test_codebuddy_models_array_add_update_remove(tmp_path):
    config_dir = tmp_path / ".codebuddy"
    config_dir.mkdir(parents=True)
    path = config_dir / "models.json"
    path.write_text(
        "{\n"
        '  "models": [{"id": "deepseek-flash", "name": "DeepSeek Flash", '
        '"url": "https://api.deepseek.com/v1/chat/completions"}],\n'
        '  "availableModels": ["deepseek-flash"]\n'
        "}\n",
        encoding="utf-8",
    )
    writer = CodeBuddyWriter(config_dir, backup_root=tmp_path / "backups")
    target = ProviderTarget(
        app_id="codebuddy",
        name="Acme",
        card_id="codebuddy:c1",
        kind="api_key",
        base_url="https://acme.example/v1/chat/completions",
        api_key="sk-cb",
        settings={"vendor": "Acme", "maxInputTokens": 128000, "supportsToolCall": True},
    )
    plan = writer.plan(target)
    assert plan.files[0].mode == 0o600
    writer.switch(target)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["models"][0]["id"] == "deepseek-flash"
    assert data["models"][1] == {
        "id": "codebuddy-c1",
        "name": "Acme",
        "vendor": "Acme",
        "url": "https://acme.example/v1/chat/completions",
        "apiKey": "sk-cb",
        "maxInputTokens": 128000,
        "supportsToolCall": True,
    }
    assert data["availableModels"] == ["deepseek-flash", "codebuddy-c1"]
    assert writer.plan(target).warnings == ["already_active"]

    updated = ProviderTarget(
        app_id="codebuddy", name="Acme 2", card_id="codebuddy:c1", kind="api_key",
        base_url="https://acme2.example/v1/chat/completions", api_key="sk-2",
        settings={"vendor": "Acme"},
    )
    writer.switch(updated)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert len(data["models"]) == 2
    assert data["models"][1]["name"] == "Acme 2"
    assert data["models"][1]["apiKey"] == "sk-2"

    writer.switch(official("codebuddy", "codebuddy:c1"))
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {
        "models": [
            {
                "id": "deepseek-flash",
                "name": "DeepSeek Flash",
                "url": "https://api.deepseek.com/v1/chat/completions",
            }
        ],
        "availableModels": ["deepseek-flash"],
    }

    with pytest.raises(WriterError):
        writer.plan(
            ProviderTarget(
                app_id="codebuddy", name="NoURL", card_id="codebuddy:c2", kind="api_key",
                api_key="k",
            )
        )
    path.write_text("{\n  // comments rejected\n  \"models\": []\n}\n", encoding="utf-8")
    with pytest.raises(ParseError):
        writer.plan(target)
    assert isinstance(get_writer("codebuddy", config_dir, tmp_path / "backups"), CodeBuddyWriter)


# ------------------------------------------------------------------ WorkBuddy


def test_workbuddy_expands_models_owner_and_conflicts(tmp_path):
    config_dir = tmp_path / ".workbuddy"
    config_dir.mkdir(parents=True)
    path = config_dir / "models.json"
    path.write_text(
        "{\n"
        '  "models": [{"id": "mine", "name": "Mine", "url": "https://mine.example"}],\n'
        '  "availableModels": ["mine"]\n'
        "}\n",
        encoding="utf-8",
    )
    writer = WorkBuddyWriter(config_dir, backup_root=tmp_path / "backups")
    target = ProviderTarget(
        app_id="workbuddy",
        name="DeepSeek",
        card_id="workbuddy:c1",
        kind="api_key",
        base_url="https://api.deepseek.com/v1/chat/completions",
        api_key="sk-wb",
        settings={
            "vendor": "DeepSeek",
            "models": [
                {"id": "deepseek-chat", "name": "DeepSeek Chat", "supportsToolCall": True},
                {"id": "deepseek-reasoner", "supportsReasoning": True},
            ],
        },
    )
    assert writer.restart_required is False
    plan = writer.plan(target)
    assert plan.files[0].mode == 0o600
    writer.switch(target)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["models"][0] == {"id": "mine", "name": "Mine", "url": "https://mine.example"}
    assert data["models"][1] == {
        "id": "deepseek-chat",
        "name": "DeepSeek Chat",
        "supportsToolCall": True,
        "vendor": "DeepSeek",
        "url": "https://api.deepseek.com/v1/chat/completions",
        "apiKey": "sk-wb",
        "ccSwitchProviderId": "workbuddy-c1",
    }
    assert data["models"][2] == {
        "id": "deepseek-reasoner",
        "supportsReasoning": True,
        "vendor": "DeepSeek",
        "name": "DeepSeek",
        "url": "https://api.deepseek.com/v1/chat/completions",
        "apiKey": "sk-wb",
        "ccSwitchProviderId": "workbuddy-c1",
    }
    assert data["availableModels"] == ["mine", "deepseek-chat", "deepseek-reasoner"]

    trimmed = ProviderTarget(
        app_id="workbuddy", name="DeepSeek", card_id="workbuddy:c1", kind="api_key",
        base_url="https://api.deepseek.com/v1/chat/completions", api_key="sk-wb2",
        settings={"vendor": "DeepSeek", "models": [{"id": "deepseek-chat"}]},
    )
    writer.switch(trimmed)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert [m["id"] for m in data["models"]] == ["mine", "deepseek-chat"]
    assert data["models"][1]["apiKey"] == "sk-wb2"
    assert data["availableModels"] == ["mine", "deepseek-chat"]

    conflict = ProviderTarget(
        app_id="workbuddy", name="Other", card_id="workbuddy:c2", kind="api_key",
        base_url="https://other.example", api_key="k",
        settings={"models": [{"id": "mine"}]},
    )
    with pytest.raises(WriterError):
        writer.plan(conflict)

    writer.switch(official("workbuddy", "workbuddy:c1"))
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["models"] == [{"id": "mine", "name": "Mine", "url": "https://mine.example"}]
    assert data["availableModels"] == ["mine"]

    # Legacy top-level array is accepted and normalised to an object on write.
    path.write_text('[{"id": "legacy"}]\n', encoding="utf-8")
    writer.switch(
        ProviderTarget(
            app_id="workbuddy", name="New", card_id="workbuddy:c3", kind="api_key",
            base_url="https://new.example", api_key="k", default_model="new-model",
        )
    )
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["models"][0] == {"id": "legacy"}
    assert data["models"][1]["id"] == "new-model"
    assert data["models"][1]["ccSwitchProviderId"] == "workbuddy-c3"

    with pytest.raises(WriterError):
        writer.plan(
            ProviderTarget(
                app_id="workbuddy", name="NoModel", card_id="workbuddy:c4", kind="api_key",
                base_url="https://x.example", api_key="k",
            )
        )
    with pytest.raises(WriterError):
        writer.plan(
            ProviderTarget(
                app_id="workbuddy", name="NoURL", card_id="workbuddy:c5", kind="api_key",
                api_key="k", default_model="m",
            )
        )
    path.write_text('"bad"\n', encoding="utf-8")
    with pytest.raises(ParseError):
        writer.plan(target)
    assert isinstance(get_writer("workbuddy", config_dir, tmp_path / "backups"), WorkBuddyWriter)


# ---------------------------------------------------------------------- Qoder


def test_qoder_provider_default_model_and_official_reset(tmp_path):
    config_dir = tmp_path / ".qoder"
    config_dir.mkdir(parents=True)
    path = config_dir / "settings.json"
    path.write_text(
        "{\n"
        "  // qoder settings\n"
        '  "privacy": {"usageStatisticsEnabled": true},\n'
        '  "providers": {"other": {"model": "native", "apiKey": "untouched"}},\n'
        '  "model": {"name": "auto", "reasoningEffort": "high"}\n'
        "}\n",
        encoding="utf-8",
    )
    writer = QoderWriter(config_dir, backup_root=tmp_path / "backups")
    target = ProviderTarget(
        app_id="qoder",
        name="Example",
        card_id="qoder:c1",
        kind="api_key",
        base_url="https://example.test/v1",
        api_key="sk-q",
        default_model="vendor/model-one",
        settings={
            "upstream_format": "openai_responses",
            "models": [
                {
                    "id": "vendor/model-one",
                    "displayName": "Model One",
                    "contextWindow": 128000,
                    "maxOutputTokens": 8192,
                }
            ],
        },
    )
    plan = writer.plan(target)
    assert plan.files[0].mode == 0o600
    writer.switch(target)
    raw = path.read_text(encoding="utf-8")
    assert "// qoder settings" in raw
    data = loads_jsonc(raw)
    assert data["privacy"] == {"usageStatisticsEnabled": True}
    assert data["providers"]["other"] == {"model": "native", "apiKey": "untouched"}
    assert data["providers"]["qoder-c1"] == {
        "displayName": "Example",
        "type": "openai-compatible",
        "protocol": "openai-responses",
        "authType": "bearer",
        "baseUrl": "https://example.test/v1",
        "apiKey": "sk-q",
        "model": "vendor/model-one",
        "models": [
            {
                "model": "vendor/model-one",
                "displayName": "Model One",
                "contextWindow": 128000,
                "maxOutputTokens": 8192,
            }
        ],
    }
    assert data["model"]["name"] == "qoder-c1/vendor/model-one"
    assert data["model"]["reasoningEffort"] == "high"
    assert writer.plan(target).warnings == ["already_active"]

    writer.switch(official("qoder", "qoder:c1"))
    data = loads_jsonc(path.read_text(encoding="utf-8"))
    assert "qoder-c1" not in data["providers"]
    assert "other" in data["providers"]
    assert data["model"]["name"] == "auto"
    assert data["model"]["reasoningEffort"] == "high"
    assert "// qoder settings" in path.read_text(encoding="utf-8")
    assert writer.plan(official("qoder", "qoder:c1")).warnings == ["already_active"]

    with pytest.raises(NeedsRoutingError):
        writer.plan(
            ProviderTarget(
                app_id="qoder", name="Gem", card_id="qoder:c2", kind="api_key",
                base_url="https://g.example", api_key="k", default_model="gemini-2.5-pro",
                settings={"upstream_format": "gemini_native"},
            )
        )
    with pytest.raises(WriterError):
        writer.plan(
            ProviderTarget(
                app_id="qoder", name="NoModel", card_id="qoder:c3", kind="api_key",
                base_url="https://x.example", api_key="k",
            )
        )
    with pytest.raises(WriterError):
        writer.plan(
            ProviderTarget(
                app_id="qoder", name="NoURL", card_id="qoder:c4", kind="api_key",
                api_key="k", default_model="m",
            )
        )
    path.write_text('{"providers": []}\n', encoding="utf-8")
    with pytest.raises(ParseError):
        writer.plan(target)
    assert isinstance(get_writer("qoder", config_dir, tmp_path / "backups"), QoderWriter)


def test_qoder_creates_missing_settings(tmp_path):
    config_dir = tmp_path / ".qoder"
    config_dir.mkdir(parents=True)
    writer = QoderWriter(config_dir, backup_root=tmp_path / "backups")
    target = ProviderTarget(
        app_id="qoder", name="Anthropic", card_id="qoder:c1", kind="api_key",
        base_url="https://api.anthropic.com", api_key="sk-a", default_model="claude-sonnet-5",
        settings={"upstream_format": "anthropic_messages"},
    )
    writer.switch(target)
    data = json.loads((config_dir / "settings.json").read_text(encoding="utf-8"))
    assert data["providers"]["qoder-c1"]["protocol"] == "anthropic"
    assert data["providers"]["qoder-c1"]["authType"] == "api-key"
    assert data["model"] == {"name": "qoder-c1/claude-sonnet-5"}


# ---------------------------------------------------------------------- ZCode


def test_zcode_rule_upsert_and_official_cleanup(tmp_path):
    config_dir = tmp_path / ".zcode"
    (config_dir / "v2").mkdir(parents=True)
    path = config_dir / "v2" / "provider_config.json"
    original = {
        "schemaVersion": 1,
        "config": {
            "providerConfigRules": {
                "providerRules": [
                    {"providerId": "keep-me", "config": {"group": "standard-personal"}}
                ]
            },
            "modelConfigRules": {
                "providerModelRules": [
                    {"providerId": "zcode-c1", "modelId": "m1", "config": {}},
                    {"providerId": "other", "modelId": "x", "config": {}},
                ],
                "manualProviderModelRules": [],
            },
            "providerOrder": ["zcode-c1", "keep-me"],
            "defaultModelSelection": {"providerId": "zcode-c1", "modelId": "m1"},
        },
    }
    path.write_text(json.dumps(original, indent=2) + "\n", encoding="utf-8")
    writer = ZCodeWriter(config_dir, backup_root=tmp_path / "backups")
    target = ProviderTarget(
        app_id="zcode", name="Example", card_id="zcode:c1", kind="api_key",
        base_url="https://example.test/anthropic", api_key="sk-z", default_model="m1",
        settings={"upstream_format": "anthropic_messages"},
    )
    plan = writer.plan(target)
    assert plan.files[0].mode == 0o600
    writer.switch(target)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["schemaVersion"] == 1
    rules = data["config"]["providerConfigRules"]["providerRules"]
    assert [r["providerId"] for r in rules] == ["keep-me", "zcode-c1"]
    assert rules[1] == {
        "providerId": "zcode-c1",
        "providerName": "Example",
        "enabled": True,
        "config": {
            "group": "standard-personal",
            "access": {"type": "api-key", "apiKey": "sk-z"},
            "personalModelIds": ["m1"],
            "modelOrder": ["m1"],
            "api": {"type": "anthropic-messages", "baseUrl": "https://example.test/anthropic"},
        },
    }
    assert writer.plan(target).warnings == ["already_active"]

    writer.switch(official("zcode", "zcode:c1"))
    data = json.loads(path.read_text(encoding="utf-8"))
    assert [r["providerId"] for r in data["config"]["providerConfigRules"]["providerRules"]] == [
        "keep-me"
    ]
    assert data["config"]["modelConfigRules"]["providerModelRules"] == [
        {"providerId": "other", "modelId": "x", "config": {}}
    ]
    assert data["config"]["providerOrder"] == ["keep-me"]
    assert "defaultModelSelection" not in data["config"]
    assert writer.plan(official("zcode", "zcode:c1")).warnings == ["already_active"]

    with pytest.raises(WriterError):
        writer.plan(
            ProviderTarget(
                app_id="zcode", name="NoURL", card_id="zcode:c2", kind="api_key",
                api_key="k", default_model="m",
            )
        )
    with pytest.raises(NeedsRoutingError):
        writer.plan(
            ProviderTarget(
                app_id="zcode", name="Gem", card_id="zcode:c3", kind="api_key",
                base_url="https://g.example", api_key="k", default_model="gemini-2.5-pro",
                settings={"upstream_format": "gemini_native"},
            )
        )
    path.write_text('{"schemaVersion": 2, "config": {}}\n', encoding="utf-8")
    with pytest.raises(ParseError):
        writer.plan(target)
    assert isinstance(get_writer("zcode", config_dir, tmp_path / "backups"), ZCodeWriter)


def test_zcode_creates_missing_file_and_official_missing(tmp_path):
    config_dir = tmp_path / ".zcode"
    config_dir.mkdir(parents=True)
    writer = ZCodeWriter(config_dir, backup_root=tmp_path / "backups")
    official_target = official("zcode", "zcode:c9")
    missing = writer.plan(official_target)
    assert missing.files == []
    assert missing.warnings == ["config_file_missing"]
    target = ProviderTarget(
        app_id="zcode", name="OpenAI", card_id="zcode:c1", kind="api_key",
        base_url="https://api.openai.com/v1", api_key="sk-o", default_model="gpt-5",
        settings={"upstream_format": "openai_responses"},
    )
    writer.switch(target)
    data = json.loads((config_dir / "v2" / "provider_config.json").read_text(encoding="utf-8"))
    assert data["schemaVersion"] == 1
    assert data["config"]["modelConfigRules"] == {
        "providerModelRules": [],
        "manualProviderModelRules": [],
    }
    rule = data["config"]["providerConfigRules"]["providerRules"][0]
    assert rule["config"]["api"] == {
        "type": "openai-responses",
        "baseUrl": "https://api.openai.com/v1",
    }


# ------------------------------------------------------- service integration


def test_switch_service_additive_switch_and_official_removal(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    home = tmp_path / "home"
    (home / ".config" / "opencode").mkdir(parents=True)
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
    card_a = cards.create_card(
        "opencode",
        {
            "name": "A",
            "base_url": "https://a.example/v1",
            "api_key": "sk-a",
            "default_model": "a-1",
        },
    )
    card_b = cards.create_card(
        "opencode",
        {
            "name": "B",
            "base_url": "https://b.example/v1",
            "api_key": "sk-b",
            "default_model": "b-1",
        },
    )
    result_a = service.switch("opencode", card_a["id"])
    assert result_a["ok"] is True
    assert result_a["state"]["active_card_id"] == card_a["id"]
    config_path = home / ".config" / "opencode" / "opencode.json"
    data = json.loads(config_path.read_text(encoding="utf-8"))
    assert set(data["provider"].keys()) == {card_a["id"]}
    assert data["provider"][card_a["id"]]["options"]["apiKey"] == "sk-a"

    result_b = service.switch("opencode", card_b["id"])
    assert result_b["state"]["active_card_id"] == card_b["id"]
    data = json.loads(config_path.read_text(encoding="utf-8"))
    assert set(data["provider"].keys()) == {card_a["id"], card_b["id"]}

    status = service.status("opencode")
    assert status["config_path"] == str(config_path)
    assert status["supported_writer"] is True
    assert status["active_card"]["id"] == card_b["id"]

    removed = service.switch_official("opencode")
    assert removed["ok"] is True
    assert removed["state"]["active_card_id"] is None
    data = json.loads(config_path.read_text(encoding="utf-8"))
    assert set(data["provider"].keys()) == {card_a["id"]}
    assert cards.delete_card(card_b["id"]) is True
