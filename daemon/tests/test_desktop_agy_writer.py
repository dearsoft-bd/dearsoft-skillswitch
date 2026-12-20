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
    AgyWriter,
    ClaudeDesktopWriter,
    NeedsRoutingError,
    ParseError,
    ProviderTarget,
    WriterError,
    get_writer,
    is_safe_model_id,
)
from dearsoft_skillsd.writers.claude_desktop import (  # noqa: E402
    MANAGED_PROFILE_KEYS,
    PROFILE_ID,
    PROFILE_NAME,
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


# --------------------------------------------------------- Claude Desktop


NORMAL_ORIGINAL = (
    "{\n"
    '  "theme": "dark",\n'
    '  "deploymentMode": "1p"\n'
    "}\n"
)

THREEP_ORIGINAL = (
    "{\n"
    '  "deploymentMode": "1p",\n'
    '  "enterpriseConfig": {\n'
    '    "inferenceGatewayBaseUrl": "https://legacy.example",\n'
    '    "disableDeploymentModeChooser": true,\n'
    '    "keep": 1\n'
    "  }\n"
    "}\n"
)

PROFILE_ORIGINAL = (
    "{\n"
    '  "autoMode": true,\n'
    '  "inferenceProvider": "old",\n'
    '  "inferenceGatewayApiKey": "old-key"\n'
    "}\n"
)

META_ORIGINAL = (
    "{\n"
    '  "entries": [\n'
    '    {"id": "other-profile", "name": "Other"}\n'
    "  ],\n"
    '  "appliedId": "other-profile"\n'
    "}\n"
)


def desktop_target(**overrides) -> ProviderTarget:
    base = {
        "app_id": "claude-desktop",
        "name": "Acme",
        "card_id": "claude-desktop:c1",
        "kind": "api_key",
        "base_url": "https://api.acme.test",
        "api_key": "sk-desk",
        "default_model": "claude-sonnet-5",
        "settings": {
            "upstream_format": "anthropic_messages",
            "claude_desktop_models": [
                "claude-sonnet-5",
                {
                    "name": "claude-opus-5",
                    "label_override": "Opus 1M",
                    "supports_1m": True,
                },
            ],
        },
    }
    base.update(overrides)
    return ProviderTarget(**base)


def make_desktop(tmp_path, normal=NORMAL_ORIGINAL, threep=THREEP_ORIGINAL,
                 profile=PROFILE_ORIGINAL, meta=META_ORIGINAL):
    root = tmp_path / ".config"
    config_dir = root / "Claude-3p"
    config_dir.mkdir(parents=True, exist_ok=True)
    normal_dir = root / "Claude"
    library = config_dir / "configLibrary"
    paths = [
        (normal_dir / "claude_desktop_config.json", normal),
        (config_dir / "claude_desktop_config.json", threep),
        (library / f"{PROFILE_ID}.json", profile),
        (library / "_meta.json", meta),
    ]
    for path, text in paths:
        if text is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    writer = ClaudeDesktopWriter(config_dir, backup_root=tmp_path / "backups")
    return writer, config_dir


def test_desktop_switch_writes_four_files_and_preserves_user_fields(tmp_path):
    writer, config_dir = make_desktop(tmp_path)
    target = desktop_target()
    plan = writer.plan(target)
    assert [item.label for item in plan.files] == [
        "Claude/claude_desktop_config.json",
        "Claude-3p/claude_desktop_config.json",
        f"{PROFILE_ID}.json",
        "_meta.json",
    ]
    assert all(item.changed for item in plan.files)
    assert plan.warnings == []
    profile_plan = plan.files[2]
    assert profile_plan.mode == 0o600

    result = writer.switch(target)
    assert result["ok"] is True
    assert result["restart_required"] is True
    assert result["warnings"] == []
    assert len(result["changed_files"]) == 4

    root = tmp_path / ".config"
    assert (root / "Claude" / "claude_desktop_config.json").read_text(encoding="utf-8") == (
        "{\n"
        '  "theme": "dark",\n'
        '  "deploymentMode": "3p"\n'
        "}\n"
    )
    threep = json.loads(
        (config_dir / "claude_desktop_config.json").read_text(encoding="utf-8")
    )
    assert threep["deploymentMode"] == "3p"
    assert threep["enterpriseConfig"]["keep"] == 1

    profile_path = config_dir / "configLibrary" / f"{PROFILE_ID}.json"
    assert stat.S_IMODE(profile_path.stat().st_mode) == 0o600
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    assert profile["autoMode"] is True
    assert profile["coworkEgressAllowedHosts"] == ["*"]
    assert profile["disableDeploymentModeChooser"] is True
    assert profile["inferenceProvider"] == "gateway"
    assert profile["inferenceGatewayBaseUrl"] == "https://api.acme.test"
    assert profile["inferenceGatewayApiKey"] == "sk-desk"
    assert profile["inferenceGatewayAuthScheme"] == "bearer"
    assert profile["inferenceModels"] == [
        "claude-sonnet-5",
        {
            "name": "claude-opus-5",
            "labelOverride": "Opus 1M",
            "supports1m": True,
            "prefer1m": True,
        },
    ]

    meta = json.loads((config_dir / "configLibrary" / "_meta.json").read_text(encoding="utf-8"))
    assert {"id": "other-profile", "name": "Other"} in meta["entries"]
    assert {"id": PROFILE_ID, "name": PROFILE_NAME} in meta["entries"]
    assert meta["appliedId"] == PROFILE_ID

    view = writer.editor_view(target)
    assert view["path"] == str(profile_path)
    assert view["restart_required"] is True
    assert view["files"][2]["label"] == f"{PROFILE_ID}.json"


def test_desktop_second_switch_replaces_gateway_and_drops_stale_models(tmp_path):
    writer, config_dir = make_desktop(tmp_path)
    writer.switch(desktop_target())
    beta = ProviderTarget(
        app_id="claude-desktop",
        name="Beta",
        card_id="claude-desktop:c2",
        kind="api_key",
        base_url="https://beta.example",
        api_key="sk-beta",
        settings={"upstream_format": "anthropic_messages"},
    )
    result = writer.switch(beta)
    assert result["warnings"] == []
    profile_path = config_dir / "configLibrary" / f"{PROFILE_ID}.json"
    text = profile_path.read_text(encoding="utf-8")
    assert "sk-desk" not in text
    profile = json.loads(text)
    assert profile["autoMode"] is True
    assert profile["inferenceGatewayBaseUrl"] == "https://beta.example"
    assert profile["inferenceGatewayApiKey"] == "sk-beta"
    assert "inferenceModels" not in profile

    plan_again = writer.plan(beta)
    assert plan_again.warnings == ["already_active"]


def test_desktop_official_restore_clears_gateway_and_meta(tmp_path):
    writer, config_dir = make_desktop(tmp_path)
    writer.switch(desktop_target())
    official = ProviderTarget(app_id="claude-desktop", name="Official", kind="official")
    result = writer.switch(official)
    assert result["warnings"] == []
    assert result["restart_required"] is True

    root = tmp_path / ".config"
    assert (root / "Claude" / "claude_desktop_config.json").read_text(encoding="utf-8") == NORMAL_ORIGINAL
    threep = json.loads(
        (config_dir / "claude_desktop_config.json").read_text(encoding="utf-8")
    )
    assert threep["deploymentMode"] == "1p"
    assert threep["enterpriseConfig"] == {"keep": 1}

    profile_path = config_dir / "configLibrary" / f"{PROFILE_ID}.json"
    profile_text = profile_path.read_text(encoding="utf-8")
    assert "sk-desk" not in profile_text
    profile = json.loads(profile_text)
    assert profile["autoMode"] is True
    for key in MANAGED_PROFILE_KEYS:
        assert key not in profile

    meta = json.loads((config_dir / "configLibrary" / "_meta.json").read_text(encoding="utf-8"))
    assert meta["entries"] == [{"id": "other-profile", "name": "Other"}]
    assert meta["appliedId"] == "other-profile"

    again = writer.plan(official)
    assert again.warnings == ["already_active"]


def test_desktop_creates_missing_files_and_official_missing_is_noop(tmp_path):
    writer, config_dir = make_desktop(tmp_path, None, None, None, None)
    target = ProviderTarget(
        app_id="claude-desktop",
        name="Acme",
        card_id="claude-desktop:c1",
        kind="api_key",
        base_url="https://api.acme.test",
        api_key="sk-desk",
        settings={"upstream_format": "anthropic_messages"},
    )
    plan = writer.plan(target)
    assert len(plan.files) == 4
    assert all(item.changed for item in plan.files)
    writer.switch(target)
    root = tmp_path / ".config"
    normal = json.loads((root / "Claude" / "claude_desktop_config.json").read_text(encoding="utf-8"))
    threep = json.loads((config_dir / "claude_desktop_config.json").read_text(encoding="utf-8"))
    assert normal == {"deploymentMode": "3p"}
    assert threep == {"deploymentMode": "3p"}
    profile = json.loads(
        (config_dir / "configLibrary" / f"{PROFILE_ID}.json").read_text(encoding="utf-8")
    )
    assert profile["inferenceGatewayApiKey"] == "sk-desk"
    assert "inferenceModels" not in profile
    meta = json.loads((config_dir / "configLibrary" / "_meta.json").read_text(encoding="utf-8"))
    assert meta == {
        "entries": [{"id": PROFILE_ID, "name": PROFILE_NAME}],
        "appliedId": PROFILE_ID,
    }

    official = ProviderTarget(app_id="claude-desktop", name="Official", kind="official")
    missing_writer, _ = make_desktop(tmp_path / "missing", None, None, None, None)
    empty = missing_writer.plan(official)
    assert empty.files == []
    assert empty.warnings == ["config_file_missing"]

    idle_writer, _ = make_desktop(
        tmp_path / "idle",
        '{"deploymentMode": "1p"}\n',
        '{"deploymentMode": "1p"}\n',
        '{"autoMode": true}\n',
        '{"entries": [{"id": "x", "name": "X"}], "appliedId": "x"}\n',
    )
    idle = idle_writer.plan(official)
    assert idle.warnings == ["already_active"]


def test_desktop_routing_validation_and_parse_errors(tmp_path):
    writer, config_dir = make_desktop(tmp_path)
    assert is_safe_model_id("claude-sonnet-5")
    assert is_safe_model_id("anthropic/claude-opus-5")
    assert not is_safe_model_id("gpt-4")
    assert not is_safe_model_id("claude-sonnet-[1m]")
    assert not is_safe_model_id("claude-sonnet-")

    for bad_format in ("openai_chat", "openai_responses", "gemini_native"):
        with pytest.raises(NeedsRoutingError):
            writer.plan(desktop_target(settings={"upstream_format": bad_format}))
    with pytest.raises(NeedsRoutingError):
        writer.plan(
            desktop_target(
                settings={
                    "upstream_format": "anthropic_messages",
                    "claude_desktop_mode": "proxy",
                }
            )
        )
    with pytest.raises(NeedsRoutingError):
        writer.plan(
            desktop_target(
                settings={
                    "upstream_format": "anthropic_messages",
                    "model_mappings": [{"requested_model": "x"}],
                }
            )
        )
    with pytest.raises(NeedsRoutingError):
        writer.plan(
            desktop_target(
                settings={
                    "upstream_format": "anthropic_messages",
                    "claude_desktop_model_routes": {
                        "claude-sonnet-5": {"model": "deepseek-chat"}
                    },
                }
            )
        )
    with pytest.raises(WriterError):
        writer.plan(
            desktop_target(
                settings={
                    "upstream_format": "anthropic_messages",
                    "claude_desktop_models": ["gpt-4"],
                }
            )
        )
    with pytest.raises(WriterError):
        writer.plan(desktop_target(base_url=None))
    with pytest.raises(WriterError):
        writer.plan(desktop_target(api_key=None))
    with pytest.raises(WriterError):
        writer.plan(desktop_target(app_id="claude"))
    assert isinstance(
        get_writer("claude-desktop", config_dir, tmp_path / "backups"),
        ClaudeDesktopWriter,
    )

    bad_writer, _ = make_desktop(
        tmp_path / "bad-normal", normal="{ bad json", threep=None, profile=None, meta=None
    )
    with pytest.raises(ParseError):
        bad_writer.plan(desktop_target())
    bad_meta, _ = make_desktop(
        tmp_path / "bad-meta", normal=None, threep=None, profile=None, meta="[]\n"
    )
    with pytest.raises(ParseError):
        bad_meta.plan(desktop_target())


# -------------------------------------------------------------- Antigravity


def agy_target(**overrides) -> ProviderTarget:
    base = {
        "app_id": "agy",
        "name": "Relay",
        "card_id": "agy:c1",
        "kind": "api_key",
        "base_url": "https://relay.example/v1beta/",
        "api_key": "sk-agy",
        "default_model": "gemini-4-neon",
        "settings": {
            "upstream_format": "gemini_native",
            "gateway": {
                "models": ["gemini-4-neon", "gemini-3-flash"],
                "defaultModel": "gemini-4-neon",
                "modelOptions": {
                    "gemini-4-neon": {
                        "displayName": "Neon",
                        "maxTokens": 1048576,
                        "supportsThinking": True,
                    }
                },
                "caCertPath": "/etc/ca.pem",
                "customHeaders": {"X-Title": "Relay"},
            },
        },
    }
    base.update(overrides)
    return ProviderTarget(**base)


def make_agy(tmp_path, config_text=None):
    config_dir = tmp_path / ".gemini"
    path = config_dir / "config" / "config.json"
    if config_text is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(config_text, encoding="utf-8")
    else:
        config_dir.mkdir(parents=True, exist_ok=True)
    writer = AgyWriter(config_dir, backup_root=tmp_path / "backups")
    return writer, config_dir, path


def test_agy_switch_writes_gateway_models_and_strips_version(tmp_path):
    original = (
        "{\n"
        '  "plugins": ["alpha"],\n'
        '  "sidecars": {"x": 1},\n'
        '  "gateway": {"enabled": false, "url": "https://old"}\n'
        "}\n"
    )
    writer, config_dir, path = make_agy(tmp_path, original)
    plan = writer.plan(agy_target())
    assert [item.label for item in plan.files] == ["config.json"]
    assert plan.files[0].changed is True
    assert plan.files[0].mode == 0o600
    assert plan.warnings == []

    result = writer.switch(agy_target())
    assert result["ok"] is True
    assert result["restart_required"] is True
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["plugins"] == ["alpha"]
    assert data["sidecars"] == {"x": 1}
    assert data["gateway"] == {
        "enabled": True,
        "url": "https://relay.example",
        "apiKey": "sk-agy",
        "wireProtocol": "genai",
        "customHeaders": {"X-Title": "Relay", "x-goog-api-key": "sk-agy"},
    }
    assert data["models"] == {
        "defaultModelId": "gemini-4-neon",
        "list": [
            {
                "modelId": "gemini-4-neon",
                "displayName": "Neon",
                "maxTokens": 1048576,
                "supportsThinking": True,
            },
            {"modelId": "gemini-3-flash"},
        ],
    }
    assert data["caCertPath"] == "/etc/ca.pem"

    # Google's own endpoint: key only in x-goog-api-key, apiKey empty, version stripped.
    google = ProviderTarget(
        app_id="agy",
        name="Google API",
        card_id="agy:c2",
        kind="api_key",
        base_url="https://generativelanguage.googleapis.com/v1beta/",
        api_key="g-key",
        default_model="gemini-3-pro",
        settings={"upstream_format": "gemini_native"},
    )
    writer.switch(google)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["gateway"] == {
        "enabled": True,
        "url": "https://generativelanguage.googleapis.com",
        "apiKey": "",
        "wireProtocol": "genai",
        "customHeaders": {"x-goog-api-key": "g-key"},
    }
    assert data["models"] == {
        "defaultModelId": "gemini-3-pro",
        "list": [{"modelId": "gemini-3-pro"}],
    }
    assert "caCertPath" not in data
    assert data["plugins"] == ["alpha"]
    assert writer.plan(google).warnings == ["already_active"]


def test_agy_openai_chat_protocol_and_header_rules(tmp_path):
    writer, _, path = make_agy(tmp_path)
    target = ProviderTarget(
        app_id="agy",
        name="DeepSeek",
        card_id="agy:c1",
        kind="api_key",
        base_url="https://api.deepseek.com/v1/",
        api_key="sk-ds",
        default_model="deepseek-chat",
        settings={
            "upstream_format": "openai_chat",
            "gateway": {"customHeaders": {"X-Title": "DS"}},
        },
    )
    plan = writer.plan(target)
    assert plan.warnings == []
    writer.switch(target)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["gateway"] == {
        "enabled": True,
        "url": "https://api.deepseek.com",
        "apiKey": "sk-ds",
        "wireProtocol": "openai",
        "customHeaders": {"X-Title": "DS"},
    }
    assert data["models"]["defaultModelId"] == "deepseek-chat"

    legacy = ProviderTarget(
        app_id="agy",
        name="Legacy",
        card_id="agy:c2",
        kind="api_key",
        base_url="https://legacy.example",
        api_key="sk-l",
        default_model="m1",
        settings={"legacy_protocol": "openai-compatible"},
    )
    legacy_data = json.loads(writer.plan(legacy).files[0].new_text)
    assert legacy_data["gateway"]["wireProtocol"] == "openai"

    with pytest.raises(WriterError):
        writer.plan(
            agy_target(
                settings={
                    "upstream_format": "gemini_native",
                    "gateway": {"wireProtocol": "grpc"},
                }
            )
        )
    with pytest.raises(WriterError):
        writer.plan(
            agy_target(
                settings={
                    "upstream_format": "gemini_native",
                    "gateway": "oops",
                }
            )
        )


def test_agy_official_restore_warnings_and_routing(tmp_path):
    original = (
        "{\n"
        '  "plugins": ["alpha"],\n'
        '  "sidecars": {"x": 1},\n'
        '  "gateway": {"enabled": true, "url": "https://relay.example", "apiKey": "sk"},\n'
        '  "models": {"defaultModelId": "m", "list": [{"modelId": "m"}]},\n'
        '  "caCertPath": "/etc/ca.pem"\n'
        "}\n"
    )
    writer, _, path = make_agy(tmp_path, original)
    official = ProviderTarget(app_id="agy", name="Official", kind="official")
    plan = writer.plan(official)
    assert plan.files[0].changed is True
    assert plan.warnings == []
    result = writer.switch(official)
    assert result["warnings"] == []
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {"plugins": ["alpha"], "sidecars": {"x": 1}}
    assert writer.plan(official).warnings == ["already_active"]

    missing_writer, _, _ = make_agy(tmp_path / "missing")
    missing = missing_writer.plan(official)
    assert missing.files == []
    assert missing.warnings == ["config_file_missing"]

    with pytest.raises(WriterError):
        writer.plan(agy_target(api_key=None))
    with pytest.raises(WriterError):
        writer.plan(agy_target(app_id="gemini"))
    for fmt in ("openai_responses", "anthropic_messages"):
        with pytest.raises(NeedsRoutingError):
            writer.plan(agy_target(settings={"upstream_format": fmt}))
    with pytest.raises(NeedsRoutingError):
        writer.plan(agy_target(settings={"legacy_protocol": "anthropic-compatible"}))

    assert isinstance(get_writer("agy", path.parents[1], tmp_path / "backups"), AgyWriter)
    view = writer.editor_view(agy_target())
    assert view["path"] == str(path)
    assert view["restart_required"] is True

    bad_writer, _, _ = make_agy(tmp_path / "bad", "{ broken")
    with pytest.raises(ParseError):
        bad_writer.plan(agy_target())


# ------------------------------------------------------- service integration


def test_switch_service_claude_desktop_and_agy(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    home = tmp_path / "home"
    (home / ".config" / "Claude-3p").mkdir(parents=True)
    (home / ".gemini").mkdir(parents=True)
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

    desktop_card = cards.create_card(
        "claude-desktop",
        {
            "name": "Desk",
            "base_url": "https://desk.example",
            "api_key": "sk-desk",
            "default_model": "claude-sonnet-5",
        },
    )
    assert desktop_card["upstream_format"] == "anthropic_messages"
    desktop_result = service.switch("claude-desktop", desktop_card["id"])
    assert desktop_result["ok"] is True
    assert desktop_result["state"]["active_card_id"] == desktop_card["id"]
    profile_path = (
        home / ".config" / "Claude-3p" / "configLibrary" / f"{PROFILE_ID}.json"
    )
    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    assert profile["inferenceGatewayBaseUrl"] == "https://desk.example"
    assert profile["inferenceGatewayApiKey"] == "sk-desk"
    status = service.status("claude-desktop")
    assert status["config_path"] == str(
        home / ".config" / "Claude-3p" / "claude_desktop_config.json"
    )
    assert status["supported_writer"] is True
    official = service.switch_official("claude-desktop")
    assert official["state"]["active_card_id"] is None
    assert "inferenceGatewayApiKey" not in profile_path.read_text(encoding="utf-8")

    agy_card = cards.create_card(
        "agy",
        {
            "name": "Agy",
            "base_url": "https://relay.example",
            "api_key": "sk-agy",
            "default_model": "gemini-3-flash",
        },
    )
    assert agy_card["upstream_format"] == "gemini_native"
    agy_result = service.switch("agy", agy_card["id"])
    assert agy_result["ok"] is True
    agy_config_path = home / ".gemini" / "config" / "config.json"
    agy_data = json.loads(agy_config_path.read_text(encoding="utf-8"))
    assert agy_data["gateway"]["url"] == "https://relay.example"
    assert agy_data["models"]["defaultModelId"] == "gemini-3-flash"
    agy_status = service.status("agy")
    assert agy_status["config_path"] == str(agy_config_path)
    assert agy_status["active_card"]["id"] == agy_card["id"]
    assert service.switch_official("agy")["ok"] is True
    remaining = json.loads(agy_config_path.read_text(encoding="utf-8"))
    assert "gateway" not in remaining
    assert cards.delete_card(agy_card["id"]) is True
