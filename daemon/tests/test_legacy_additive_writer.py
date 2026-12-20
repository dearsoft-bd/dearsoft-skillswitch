from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.config_engine import TomlDocument  # noqa: E402
from dearsoft_skillsd.writers import (  # noqa: E402
    HermesWriter,
    KimiWriter,
    McodeWriter,
    NeedsRoutingError,
    OmpWriter,
    OpenClawWriter,
    ParseError,
    ProviderTarget,
    WriterError,
    get_writer,
)
from dearsoft_skillsd.writers import json5_lite, yaml_lite  # noqa: E402


def official(app_id, card_id):
    return ProviderTarget(
        app_id=app_id, name="Official", kind="official", card_id=card_id, settings={}
    )


# ------------------------------------------------------------------ OpenClaw


def test_openclaw_switch_json5_upsert_default_and_official_remove(tmp_path):
    config_dir = tmp_path / ".openclaw"
    config_dir.mkdir(parents=True)
    path = config_dir / "openclaw.json"
    path.write_text(
        "{\n"
        "  // openclaw config\n"
        "  theme: 'dark',\n"
        "  models: {\n"
        "    mode: 'merge',\n"
        "    providers: {\n"
        "      other: {\n"
        "        baseUrl: 'https://other.example',\n"
        "        api: 'openai-completions',\n"
        "        models: [{ id: 'o1' }],\n"
        "      },\n"
        "    },\n"
        "  },\n"
        "  agents: { defaults: { model: { primary: 'other/o1', fallbacks: ['other/o2'] } } },\n"
        "}\n",
        encoding="utf-8",
    )
    writer = OpenClawWriter(config_dir, backup_root=tmp_path / "backups")
    target = ProviderTarget(
        app_id="openclaw",
        name="DeepSeek",
        card_id="openclaw:c1",
        kind="api_key",
        base_url="https://api.deepseek.com",
        api_key="sk-oc",
        default_model="deepseek-chat",
        settings={"upstream_format": "openai_chat"},
    )
    plan = writer.plan(target)
    assert plan.files[0].mode == 0o600
    assert plan.warnings == []
    writer.switch(target)
    data = json5_lite.loads(path.read_text(encoding="utf-8"))
    assert data["theme"] == "dark"
    assert data["models"]["providers"]["other"]["baseUrl"] == "https://other.example"
    assert data["models"]["providers"]["openclaw-c1"] == {
        "baseUrl": "https://api.deepseek.com",
        "apiKey": "sk-oc",
        "api": "openai-completions",
        "models": [{"id": "deepseek-chat"}],
    }
    assert data["agents"]["defaults"]["model"] == {
        "primary": "openclaw-c1/deepseek-chat",
        "fallbacks": ["other/o2"],
    }
    assert writer.plan(target).warnings == ["already_active"]

    writer.switch(official("openclaw", "openclaw:c1"))
    data = json5_lite.loads(path.read_text(encoding="utf-8"))
    assert set(data["models"]["providers"].keys()) == {"other"}
    assert data["agents"]["defaults"]["model"] == {"fallbacks": ["other/o2"]}
    assert writer.plan(official("openclaw", "openclaw:c1")).warnings == ["already_active"]

    with pytest.raises(WriterError):
        writer.plan(
            ProviderTarget(
                app_id="openclaw", name="NoModel", card_id="openclaw:c2",
                kind="api_key", base_url="https://x.example", api_key="k",
                settings={"upstream_format": "openai_chat"},
            )
        )
    with pytest.raises(NeedsRoutingError):
        writer.plan(
            ProviderTarget(
                app_id="openclaw", name="BadApi", card_id="openclaw:c3",
                kind="api_key", base_url="https://x.example", api_key="k",
                default_model="m", settings={"api": "bogus"},
            )
        )
    path.write_text("[1, 2]\n", encoding="utf-8")
    with pytest.raises(ParseError):
        writer.plan(target)
    assert isinstance(get_writer("openclaw", config_dir, tmp_path / "backups"), OpenClawWriter)


# -------------------------------------------------------------------- Hermes


def test_hermes_switch_sections_and_official_restore(tmp_path):
    config_dir = tmp_path / ".hermes"
    config_dir.mkdir(parents=True)
    path = config_dir / "config.yaml"
    path.write_text(
        "# hermes config\n"
        "model:\n"
        '  default: "old"\n'
        "  provider: other\n"
        "  base_url: https://old.example\n"
        "\n"
        "agent:\n"
        "  max_turns: 50\n"
        "\n"
        "custom_providers:\n"
        "  - name: other\n"
        "    base_url: https://other.example\n"
        "    api_key: other-key\n"
        "    models:\n"
        "      m1:\n"
        "        context_length: 1000\n",
        encoding="utf-8",
    )
    writer = HermesWriter(config_dir, backup_root=tmp_path / "backups")
    target = ProviderTarget(
        app_id="hermes",
        name="DeepSeek",
        card_id="hermes:c1",
        kind="api_key",
        base_url="https://api.deepseek.com/v1",
        api_key="sk-h",
        default_model="deepseek-chat",
        settings={
            "upstream_format": "anthropic_messages",
            "models": [
                {
                    "id": "deepseek-chat",
                    "name": "DeepSeek Chat",
                    "context_length": 128000,
                    "supports_vision": True,
                }
            ],
        },
    )
    plan = writer.plan(target)
    assert plan.files[0].mode == 0o600
    assert plan.warnings == []
    writer.switch(target)
    raw = path.read_text(encoding="utf-8")
    assert raw.startswith("# hermes config\n")
    data = yaml_lite.parse_yaml(raw)
    assert data["agent"] == {"max_turns": 50}
    assert data["model"] == {
        "default": "deepseek-chat",
        "provider": "hermes-c1",
        "base_url": "https://old.example",
    }
    assert [p["name"] for p in data["custom_providers"]] == ["other", "hermes-c1"]
    assert data["custom_providers"][0] == {
        "name": "other",
        "base_url": "https://other.example",
        "api_key": "other-key",
        "models": {"m1": {"context_length": 1000}},
    }
    assert data["custom_providers"][1] == {
        "name": "hermes-c1",
        "base_url": "https://api.deepseek.com/v1",
        "api_mode": "anthropic_messages",
        "api_key": "sk-h",
        "models": {
            "deepseek-chat": {"context_length": 128000, "supports_vision": True}
        },
        "model": "deepseek-chat",
    }
    assert writer.plan(target).warnings == ["already_active"]

    updated = ProviderTarget(
        app_id="hermes", name="DeepSeek", card_id="hermes:c1", kind="api_key",
        base_url="https://api.deepseek.com/v2", api_key="sk-h2",
        default_model="deepseek-reasoner",
        settings={"upstream_format": "openai_chat"},
    )
    writer.switch(updated)
    data = yaml_lite.parse_yaml(path.read_text(encoding="utf-8"))
    assert [p["name"] for p in data["custom_providers"]] == ["other", "hermes-c1"]
    entry = data["custom_providers"][1]
    assert entry["api_mode"] == "chat_completions"
    assert entry["model"] == "deepseek-reasoner"
    assert data["model"]["default"] == "deepseek-reasoner"

    writer.switch(official("hermes", "hermes:c1"))
    data = yaml_lite.parse_yaml(path.read_text(encoding="utf-8"))
    assert [p["name"] for p in data["custom_providers"]] == ["other"]
    assert data["model"] == {"base_url": "https://old.example"}
    assert data["agent"] == {"max_turns": 50}
    assert writer.plan(official("hermes", "hermes:c1")).warnings == ["already_active"]

    with pytest.raises(NeedsRoutingError):
        writer.plan(
            ProviderTarget(
                app_id="hermes", name="Gem", card_id="hermes:c2", kind="api_key",
                base_url="https://g.example", api_key="k", default_model="m",
                settings={"upstream_format": "gemini_native"},
            )
        )
    with pytest.raises(WriterError):
        writer.plan(
            ProviderTarget(
                app_id="hermes", name="BadMode", card_id="hermes:c3", kind="api_key",
                base_url="https://x.example", api_key="k", default_model="m",
                settings={"upstream_format": "openai_chat", "api_mode": "bogus"},
            )
        )
    path.write_text("custom_providers: [broken\n", encoding="utf-8")
    with pytest.raises(ParseError):
        writer.plan(target)
    assert isinstance(get_writer("hermes", config_dir, tmp_path / "backups"), HermesWriter)


# --------------------------------------------------------------- MiniMax Code


def test_mcode_switch_and_selected_default_guard(tmp_path):
    config_dir = tmp_path / ".minimax"
    config_dir.mkdir(parents=True)
    path = config_dir / "config.yaml"
    path.write_text(
        "# mcode config\n"
        "defaultModel: minimax/MiniMax-M3\n"
        "minimax_api:\n"
        "  apiKey: keep-secret\n"
        "custom_provider:\n"
        "  existing:\n"
        "    name: Keep\n"
        "    kind: custom\n"
        "    api: anthropic-messages\n"
        "    options:\n"
        "      baseURL: https://keep.example\n"
        "      apiKey: keep\n"
        "    models:\n"
        "      m: {}\n",
        encoding="utf-8",
    )
    writer = McodeWriter(config_dir, backup_root=tmp_path / "backups")
    target = ProviderTarget(
        app_id="mcode",
        name="DeepSeek",
        card_id="mcode:c1",
        kind="api_key",
        base_url="https://api.deepseek.com/anthropic",
        api_key="sk-m",
        default_model="deepseek-flash",
        settings={
            "upstream_format": "anthropic_messages",
            "models": [
                {
                    "id": "deepseek-flash",
                    "name": "DeepSeek Flash",
                    "reasoning": True,
                    "limit": {"context": 128000, "output": 8192},
                }
            ],
        },
    )
    plan = writer.plan(target)
    assert plan.files[0].mode == 0o600
    writer.switch(target)
    raw = path.read_text(encoding="utf-8")
    assert raw.startswith("# mcode config\n")
    data = yaml_lite.parse_yaml(raw)
    assert data["defaultModel"] == "minimax/MiniMax-M3"
    assert data["minimax_api"] == {"apiKey": "keep-secret"}
    assert data["custom_provider"]["existing"]["name"] == "Keep"
    assert data["custom_provider"]["mcode-c1"] == {
        "name": "DeepSeek",
        "kind": "custom",
        "enabled": True,
        "api": "anthropic-messages",
        "options": {
            "baseURL": "https://api.deepseek.com/anthropic",
            "apiKey": "sk-m",
        },
        "models": {
            "deepseek-flash": {
                "name": "DeepSeek Flash",
                "reasoning": True,
                "limit": {"context": 128000, "output": 8192},
            }
        },
    }
    assert writer.plan(target).warnings == ["already_active"]

    writer.switch(official("mcode", "mcode:c1"))
    data = yaml_lite.parse_yaml(path.read_text(encoding="utf-8"))
    assert list(data["custom_provider"].keys()) == ["existing"]
    assert writer.plan(official("mcode", "mcode:c1")).warnings == ["already_active"]

    guard_dir = tmp_path / "guard" / ".minimax"
    guard_dir.mkdir(parents=True)
    (guard_dir / "config.yaml").write_text(
        "defaultModel: custom_provider:mcode-c1/m\n"
        "custom_provider:\n"
        "  mcode-c1:\n"
        "    models:\n"
        "      m: {}\n",
        encoding="utf-8",
    )
    guard_writer = McodeWriter(guard_dir, backup_root=tmp_path / "backups")
    with pytest.raises(WriterError):
        guard_writer.plan(official("mcode", "mcode:c1"))

    with pytest.raises(WriterError):
        writer.plan(
            ProviderTarget(
                app_id="mcode", name="NoModel", card_id="mcode:c2", kind="api_key",
                base_url="https://x.example", api_key="k",
                settings={"upstream_format": "anthropic_messages"},
            )
        )
    with pytest.raises(NeedsRoutingError):
        writer.plan(
            ProviderTarget(
                app_id="mcode", name="Gem", card_id="mcode:c3", kind="api_key",
                base_url="https://g.example", api_key="k", default_model="m",
                settings={"upstream_format": "gemini_native"},
            )
        )
    path.write_text("custom_provider:\n  bad: [unterminated\n", encoding="utf-8")
    with pytest.raises(ParseError):
        writer.plan(target)
    assert isinstance(get_writer("mcode", config_dir, tmp_path / "backups"), McodeWriter)


# ----------------------------------------------------------------- Oh My Pi


def test_omp_switch_preserves_header_footer_and_remove(tmp_path):
    config_dir = tmp_path / ".omp" / "agent"
    config_dir.mkdir(parents=True)
    path = config_dir / "models.yml"
    path.write_text(
        "# user header\n"
        "notes: 'verbatim'\n"
        "providers:\n"
        "  other:\n"
        "    baseUrl: https://other.example # keep\n"
        "    apiKey: other-key\n"
        "    api: openai-completions\n"
        "    models:\n"
        "      - id: o1\n"
        "\n"
        "# user footer\n",
        encoding="utf-8",
    )
    writer = OmpWriter(config_dir, backup_root=tmp_path / "backups")
    target = ProviderTarget(
        app_id="omp", name="DeepSeek", card_id="omp:c1", kind="api_key",
        base_url="https://api.deepseek.com/v1", api_key="sk-o",
        default_model="deepseek-chat", settings={"upstream_format": "openai_chat"},
    )
    plan = writer.plan(target)
    assert plan.files[0].mode == 0o600
    writer.switch(target)
    raw = path.read_text(encoding="utf-8")
    assert raw.startswith("# user header\nnotes: 'verbatim'\n")
    assert raw.endswith("\n# user footer\n")
    data = yaml_lite.parse_yaml(raw)
    assert data["notes"] == "verbatim"
    assert set(data["providers"].keys()) == {"other", "omp-c1"}
    assert data["providers"]["other"]["baseUrl"] == "https://other.example"
    assert data["providers"]["other"]["models"] == [{"id": "o1"}]
    assert data["providers"]["omp-c1"] == {
        "baseUrl": "https://api.deepseek.com/v1",
        "apiKey": "sk-o",
        "api": "openai-completions",
        "models": [{"id": "deepseek-chat"}],
    }
    assert writer.plan(target).warnings == ["already_active"]

    writer.switch(official("omp", "omp:c1"))
    raw = path.read_text(encoding="utf-8")
    assert raw.startswith("# user header\nnotes: 'verbatim'\n")
    assert raw.endswith("\n# user footer\n")
    data = yaml_lite.parse_yaml(raw)
    assert set(data["providers"].keys()) == {"other"}
    assert writer.plan(official("omp", "omp:c1")).warnings == ["already_active"]

    with pytest.raises(WriterError):
        writer.plan(
            ProviderTarget(
                app_id="omp", name="NoKey", card_id="omp:c2", kind="api_key",
                base_url="https://x.example", default_model="m",
                settings={"upstream_format": "openai_chat"},
            )
        )
    with pytest.raises(WriterError):
        writer.plan(
            ProviderTarget(
                app_id="omp", name="NoModel", card_id="omp:c3", kind="api_key",
                base_url="https://x.example", api_key="k",
                settings={"upstream_format": "openai_chat"},
            )
        )
    path.write_text("providers: [broken\n", encoding="utf-8")
    with pytest.raises(ParseError):
        writer.plan(target)
    assert isinstance(get_writer("omp", config_dir, tmp_path / "backups"), OmpWriter)

    # Existing models.yaml wins over creating models.yml.
    yaml_dir = tmp_path / "yaml" / ".omp" / "agent"
    yaml_dir.mkdir(parents=True)
    (yaml_dir / "models.yaml").write_text("providers:\n  other: {}\n", encoding="utf-8")
    yaml_writer = OmpWriter(yaml_dir, backup_root=tmp_path / "backups")
    assert yaml_writer.config_path == yaml_dir / "models.yaml"


# ------------------------------------------------------------------ Kimi Code


def test_kimi_switch_toml_and_official_cleanup(tmp_path):
    config_dir = tmp_path / ".kimi-code"
    config_dir.mkdir(parents=True)
    path = config_dir / "config.toml"
    path.write_text(
        "# kimi config\n"
        'default_model = "other-model"\n'
        "\n"
        '[providers."other"]\n'
        'type = "openai"\n'
        'base_url = "https://other.example"\n'
        'api_key = "other-key"\n'
        "\n"
        '[models."other-model"]\n'
        'provider = "other"\n'
        'model = "other-model"\n'
        "max_context_size = 128000\n",
        encoding="utf-8",
    )
    writer = KimiWriter(config_dir, backup_root=tmp_path / "backups")
    target = ProviderTarget(
        app_id="kimi",
        name="DeepSeek",
        card_id="kimi:c1",
        kind="api_key",
        base_url="https://api.deepseek.com/v1",
        api_key="sk-k",
        default_model="deepseek-chat",
        settings={
            "upstream_format": "openai_chat",
            "models": [
                {
                    "id": "deepseek-chat",
                    "name": "DeepSeek Chat",
                    "context_window": 200000,
                    "capabilities": ["tool_use", "thinking"],
                }
            ],
        },
    )
    plan = writer.plan(target)
    assert plan.files[0].mode == 0o600
    assert plan.warnings == []
    writer.switch(target)
    raw = path.read_text(encoding="utf-8")
    assert raw.startswith("# kimi config\n")
    assert 'default_model = "deepseek-chat"' in raw
    assert '[providers."kimi-c1"]' in raw
    assert '[providers."other"]' in raw
    assert '[models."other-model"]' in raw
    assert '[models."deepseek-chat"]' in raw
    assert 'provider = "kimi-c1"' in raw
    assert 'model = "deepseek-chat"' in raw
    assert "max_context_size = 200000" in raw
    assert 'display_name = "DeepSeek Chat"' in raw
    assert 'capabilities = ["tool_use", "thinking"]' in raw
    assert 'api_key = "sk-k"' in raw
    assert 'api_key = "other-key"' in raw
    assert writer.plan(target).warnings == ["already_active"]

    writer.switch(official("kimi", "kimi:c1"))
    raw = path.read_text(encoding="utf-8")
    assert '[providers."kimi-c1"]' not in raw
    assert '[models."deepseek-chat"]' not in raw
    assert 'default_model = "other-model"' in raw
    assert '[providers."other"]' in raw
    assert '[models."other-model"]' in raw
    assert writer.plan(official("kimi", "kimi:c1")).warnings == ["already_active"]
    document = TomlDocument(raw)
    assert document.get_value(None, "default_model") == "other-model"
    assert document.get_value('providers."other"', "api_key") == "other-key"

    with pytest.raises(WriterError):
        writer.plan(
            ProviderTarget(
                app_id="kimi", name="NoModel", card_id="kimi:c2", kind="api_key",
                base_url="https://x.example", api_key="k",
                settings={"upstream_format": "openai_chat"},
            )
        )
    with pytest.raises(WriterError):
        writer.plan(
            ProviderTarget(
                app_id="kimi", name="NoKey", card_id="kimi:c3", kind="api_key",
                base_url="https://x.example", default_model="m",
                settings={"upstream_format": "openai_chat"},
            )
        )
    with pytest.raises(NeedsRoutingError):
        writer.plan(
            ProviderTarget(
                app_id="kimi", name="BadType", card_id="kimi:c4", kind="api_key",
                base_url="https://x.example", api_key="k", default_model="m",
                settings={"type": "bogus"},
            )
        )
    assert isinstance(get_writer("kimi", config_dir, tmp_path / "backups"), KimiWriter)


# ------------------------------------------------------------ helper parsers


def test_json5_and_yaml_lite_edge_cases():
    assert json5_lite.loads("{a: 1, b: 'x', c: [true, null,], /* c */ d: 0x10}")
    parsed = json5_lite.loads(
        "{ // comment\n a: 'it\\'s', b: \"q\", c: .5, d: 10., e: [1,2,], }"
    )
    assert parsed == {"a": "it's", "b": "q", "c": 0.5, "d": 10.0, "e": [1, 2]}
    with pytest.raises(ValueError):
        json5_lite.loads("{broken")

    yaml = (
        "root:\n"
        "- name: one\n"
        "  nested:\n"
        "    key: 1\n"
        "  list:\n"
        "    - a\n"
        "    - b\n"
        "- name: two\n"
        "flow: {a: 1, b: [x, y]}\n"
    )
    data = yaml_lite.parse_yaml(yaml)
    assert data == {
        "root": [
            {"name": "one", "nested": {"key": 1}, "list": ["a", "b"]},
            {"name": "two"},
        ],
        "flow": {"a": 1, "b": ["x", "y"]},
    }
    dumped = yaml_lite.dump_yaml(data)
    assert yaml_lite.parse_yaml(dumped) == data
    with pytest.raises(yaml_lite.YamlLiteError):
        yaml_lite.parse_yaml("a:\n\tb: 1\n")
    with pytest.raises(yaml_lite.YamlLiteError):
        yaml_lite.parse_yaml("a: &anchor\n")
