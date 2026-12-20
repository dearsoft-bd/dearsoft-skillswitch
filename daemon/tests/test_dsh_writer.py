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
    DshWriter,
    NeedsRoutingError,
    ParseError,
    ProviderTarget,
    WriterError,
    get_writer,
)
from dearsoft_skillsd.writers import yaml_lite  # noqa: E402

WEB_ORIGINAL = (
    "# web profile\n"
    "- id: other-plugin\n"
    "  config:\n"
    "    enabled: true\n"
    "- id: llm-pi-ai\n"
    "  config:\n"
    "    timeout: 30\n"
    "    providers:\n"
    "      old:\n"
    "        displayName: Old\n"
    "        baseURL: https://old.example\n"
    "        api: openai-completions\n"
    "        apiKeyEnv: OLD_KEY\n"
    "        models:\n"
    "          - id: old-model\n"
)

CREDENTIALS_ORIGINAL = (
    "version: 1\n"
    "refs:\n"
    "  OLD_KEY: old-secret\n"
    "records:\n"
    "  deepseek-account-platform/default: {}\n"
)

EXPECTED_NODE = {
    "displayName": "DeepSeek",
    "baseURL": "https://api.deepseek.com",
    "api": "openai-completions",
    "apiKeyEnv": "CC_SWITCH_DSH_DSH_C1",
    "models": [
        {
            "id": "deepseek-chat",
            "name": "DeepSeek Chat",
            "contextWindow": 128000,
            "maxTokens": 8192,
            "input": ["text", "image"],
            "reasoningEfforts": {
                "off": None,
                "low": "low",
                "medium": "medium",
                "high": "high",
            },
        }
    ],
}


class MemoryVault:
    def __init__(self):
        self.values = {}

    def set_secret(self, ref, value):
        self.values[ref] = value

    def get_secret(self, ref):
        return self.values.get(ref)

    def delete_secret(self, ref):
        self.values.pop(ref, None)


def make_dsh(tmp_path, web=WEB_ORIGINAL, credentials=CREDENTIALS_ORIGINAL, headless="[]\n"):
    config_dir = tmp_path / ".dsh"
    web_path = config_dir / "profiles" / "web" / "cordis.patch.yml"
    if web is not None:
        web_path.parent.mkdir(parents=True, exist_ok=True)
        web_path.write_text(web, encoding="utf-8")
    if headless is not None:
        headless_path = config_dir / "profiles" / "headless" / "cordis.patch.yml"
        headless_path.parent.mkdir(parents=True, exist_ok=True)
        headless_path.write_text(headless, encoding="utf-8")
    creds = config_dir / ".credentials.yaml"
    if credentials is not None:
        creds.parent.mkdir(parents=True, exist_ok=True)
        creds.write_text(credentials, encoding="utf-8")
    writer = DshWriter(config_dir, backup_root=tmp_path / "backups")
    return writer, config_dir


def dsh_target(**overrides):
    base = {
        "app_id": "dsh",
        "name": "DeepSeek",
        "card_id": "dsh:c1",
        "kind": "api_key",
        "base_url": "https://api.deepseek.com",
        "api_key": "sk-dsh",
        "default_model": "deepseek-chat",
        "settings": {
            "upstream_format": "openai_chat",
            "models": [
                {
                    "id": "deepseek-chat",
                    "name": "DeepSeek Chat",
                    "context_window": 128000,
                    "max_output_tokens": 8192,
                    "input": ["text", "image"],
                    "reasoning": True,
                }
            ],
        },
    }
    base.update(overrides)
    return ProviderTarget(**base)


def official(card_id="dsh:c1"):
    return ProviderTarget(
        app_id="dsh", name="Official", kind="official", card_id=card_id, settings={}
    )


def test_dsh_switch_updates_profiles_and_credentials(tmp_path):
    writer, config_dir = make_dsh(tmp_path)
    plan = writer.plan(dsh_target())
    labels = [item.label for item in plan.files]
    assert labels == [
        ".credentials.yaml",
        "profiles/web/cordis.patch.yml",
        "profiles/desktop/cordis.patch.yml",
        "profiles/headless/cordis.patch.yml",
    ]
    assert all(item.mode == 0o600 for item in plan.files)
    assert plan.warnings == []

    result = writer.switch(dsh_target())
    assert result["ok"] is True
    assert result["restart_required"] is True
    assert result["warnings"] == []

    creds_path = config_dir / ".credentials.yaml"
    assert stat.S_IMODE(creds_path.stat().st_mode) == 0o600
    creds = yaml_lite.parse_yaml(creds_path.read_text(encoding="utf-8"))
    assert creds["version"] == 1
    assert creds["refs"] == {
        "OLD_KEY": "old-secret",
        "CC_SWITCH_DSH_DSH_C1": "sk-dsh",
    }
    assert creds["records"] == {"deepseek-account-platform/default": {}}

    web_path = config_dir / "profiles" / "web" / "cordis.patch.yml"
    assert stat.S_IMODE(web_path.stat().st_mode) == 0o600
    web = yaml_lite.parse_yaml(web_path.read_text(encoding="utf-8"))
    assert web[0] == {"id": "other-plugin", "config": {"enabled": True}}
    assert web[1]["id"] == "llm-pi-ai"
    assert web[1]["config"]["timeout"] == 30
    assert set(web[1]["config"]["providers"].keys()) == {"old", "dsh-c1"}
    assert web[1]["config"]["providers"]["old"]["apiKeyEnv"] == "OLD_KEY"
    assert web[1]["config"]["providers"]["dsh-c1"] == EXPECTED_NODE

    desktop_path = config_dir / "profiles" / "desktop" / "cordis.patch.yml"
    assert desktop_path.exists()
    desktop = yaml_lite.parse_yaml(desktop_path.read_text(encoding="utf-8"))
    assert desktop == [
        {"id": "llm-pi-ai", "config": {"providers": {"dsh-c1": EXPECTED_NODE}}}
    ]
    headless_path = config_dir / "profiles" / "headless" / "cordis.patch.yml"
    headless = yaml_lite.parse_yaml(headless_path.read_text(encoding="utf-8"))
    assert headless[0]["config"]["providers"]["dsh-c1"] == EXPECTED_NODE
    assert not (config_dir / "profiles" / "acp").exists()

    assert writer.plan(dsh_target()).warnings == ["already_active"]
    assert stat.S_IMODE(web_path.stat().st_mode) == 0o600


def test_dsh_official_remove_keeps_other_entries_and_credentials(tmp_path):
    writer, config_dir = make_dsh(tmp_path)
    writer.switch(dsh_target())
    result = writer.switch(official())
    assert result["warnings"] == []

    web = yaml_lite.parse_yaml(
        (config_dir / "profiles" / "web" / "cordis.patch.yml").read_text(encoding="utf-8")
    )
    assert web[0] == {"id": "other-plugin", "config": {"enabled": True}}
    assert web[1]["config"]["timeout"] == 30
    assert set(web[1]["config"]["providers"].keys()) == {"old"}
    desktop = yaml_lite.parse_yaml(
        (config_dir / "profiles" / "desktop" / "cordis.patch.yml").read_text(encoding="utf-8")
    )
    assert set(desktop[0]["config"]["providers"].keys()) == set()
    headless = yaml_lite.parse_yaml(
        (config_dir / "profiles" / "headless" / "cordis.patch.yml").read_text(encoding="utf-8")
    )
    assert set(headless[0]["config"]["providers"].keys()) == set()
    creds = yaml_lite.parse_yaml(
        (config_dir / ".credentials.yaml").read_text(encoding="utf-8")
    )
    assert creds["refs"]["CC_SWITCH_DSH_DSH_C1"] == "sk-dsh"

    again = writer.plan(official())
    assert again.warnings == ["already_active"]


def test_dsh_shadow_routing_errors_and_parse_errors(tmp_path):
    writer, config_dir = make_dsh(tmp_path)
    writer.config_dir = config_dir
    # Home-level llm-pi-ai config shadows profile providers.
    home_patch = config_dir / "cordis.patch.yml"
    home_patch.write_text(
        "- id: llm-pi-ai\n  config:\n    providers: {}\n", encoding="utf-8"
    )
    with pytest.raises(WriterError):
        writer.plan(dsh_target())

    shadow_writer, shadow_dir = make_dsh(tmp_path / "null-shadow")
    (shadow_dir / "cordis.patch.yml").write_text(
        "- id: llm-pi-ai\n  config: null\n", encoding="utf-8"
    )
    assert shadow_writer.plan(dsh_target()).files

    bad_profile_writer, _ = make_dsh(
        tmp_path / "bad-profile", web="id: not-a-sequence\n", headless=None
    )
    with pytest.raises(ParseError):
        bad_profile_writer.plan(dsh_target())
    bad_creds_writer, _ = make_dsh(
        tmp_path / "bad-creds", credentials="version: 2\nrefs: {}\n"
    )
    with pytest.raises(ParseError):
        bad_creds_writer.plan(dsh_target())

    base_dir = tmp_path / "no-errors" / ".dsh"
    base_dir.mkdir(parents=True)
    fresh = DshWriter(base_dir, backup_root=tmp_path / "backups")
    with pytest.raises(WriterError):
        fresh.plan(
            dsh_target(
                default_model=None,
                settings={"upstream_format": "openai_chat"},
            )
        )
    with pytest.raises(WriterError):
        fresh.plan(dsh_target(api_key=None))
    with pytest.raises(WriterError):
        fresh.plan(dsh_target(base_url=None))
    with pytest.raises(NeedsRoutingError):
        fresh.plan(dsh_target(settings={"upstream_format": "gemini_native"}))
    with pytest.raises(NeedsRoutingError):
        fresh.plan(dsh_target(settings={"upstream_format": "openai_chat", "api": "bogus"}))
    with pytest.raises(WriterError):
        fresh.plan(dsh_target(app_id="kimi"))
    assert isinstance(get_writer("dsh", base_dir, tmp_path / "backups"), DshWriter)
    view = fresh.editor_view(dsh_target())
    assert view["path"] == str(base_dir / "profiles" / "web" / "cordis.patch.yml")
    assert view["restart_required"] is True

    missing_profile_writer, _ = make_dsh(
        tmp_path / "no-profiles", web=None, headless=None, credentials=None
    )
    missing = missing_profile_writer.plan(official())
    assert missing.files == []
    assert missing.warnings == ["config_file_missing"]


def test_switch_service_dsh_profiles_and_official(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    home = tmp_path / "home"
    (home / ".dsh" / "profiles" / "web").mkdir(parents=True)
    (home / ".dsh" / "profiles" / "web" / "cordis.patch.yml").write_text(
        "[]\n", encoding="utf-8"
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
    card = cards.create_card(
        "dsh",
        {
            "name": "DeepSeek",
            "base_url": "https://api.deepseek.com",
            "api_key": "sk-dsh",
            "default_model": "deepseek-chat",
        },
    )
    result = service.switch("dsh", card["id"])
    assert result["ok"] is True
    assert result["state"]["active_card_id"] == card["id"]
    web_path = home / ".dsh" / "profiles" / "web" / "cordis.patch.yml"
    web = yaml_lite.parse_yaml(web_path.read_text(encoding="utf-8"))
    providers = web[0]["config"]["providers"]
    assert set(providers.keys()) == {card["id"]}
    assert providers[card["id"]]["models"] == [{"id": "deepseek-chat"}]
    creds = yaml_lite.parse_yaml(
        (home / ".dsh" / ".credentials.yaml").read_text(encoding="utf-8")
    )
    ref = providers[card["id"]]["apiKeyEnv"]
    assert creds["refs"][ref] == "sk-dsh"

    status = service.status("dsh")
    assert status["config_path"] == str(web_path)
    assert status["supported_writer"] is True
    assert status["active_card"]["id"] == card["id"]

    removed = service.switch_official("dsh")
    assert removed["ok"] is True
    assert removed["state"]["active_card_id"] is None
    web = yaml_lite.parse_yaml(web_path.read_text(encoding="utf-8"))
    assert card["id"] not in web[0]["config"]["providers"]
    assert cards.delete_card(card["id"]) is True
