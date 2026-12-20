from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore  # noqa: E402
from dearsoft_skillsd.app_switching import AppSwitchService  # noqa: E402
from dearsoft_skillsd.claude_prefs import (  # noqa: E402
    QUICK_TOGGLE_ATTRIBUTION,
    ClaudePreferencesService,
)
from dearsoft_skillsd.config_engine import IntentJournal, fingerprint, loads_jsonc  # noqa: E402
from dearsoft_skillsd.m0_routes import handle as m0_handle  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402
from dearsoft_skillsd.writers import (  # noqa: E402
    ClaudeCodeWriter,
    ExternalChangeError,
    ParseError,
    ProviderTarget,
)

ORIGINAL_SETTINGS = (
    "{\n"
    "  // keep this comment\n"
    '  "permissions": {"allow_file_access": true},\n'
    '  "env": {\n'
    '    "ANTHROPIC_API_KEY": "old",\n'
    '    "MY_CUSTOM_VAR": "keep-me"\n'
    "  },\n"
    '  "enabledPlugins": {"a": true}\n'
    "}\n"
)


def setup(tmp_path, settings_text=ORIGINAL_SETTINGS):
    store = Store(tmp_path / "db.sqlite")
    home = tmp_path / "home"
    config_dir = home / ".claude"
    config_dir.mkdir(parents=True)
    settings = config_dir / "settings.json"
    if settings_text is not None:
        settings.write_text(settings_text, encoding="utf-8")
    service = ClaudePreferencesService(
        store,
        backup_root=tmp_path / "backups",
        journal=IntentJournal(tmp_path / "journal"),
        home=home,
        platform="linux",
        env={},
    )
    return store, home, service, settings


def test_global_toggles_dry_run_apply_and_remove(tmp_path):
    store, home, service, settings = setup(tmp_path)
    initial = service.get_state()
    assert initial["hide_ai_attribution"] is False
    assert initial["disable_auto_upgrade"] is False
    assert initial["paths"]["settings"] == str(settings)

    dry = service.update(
        {"hide_ai_attribution": True, "disable_auto_upgrade": True}, dry_run=True
    )
    assert dry["dry_run"] is True
    assert dry["changed_files"] == [str(settings)]
    assert settings.read_text(encoding="utf-8") == ORIGINAL_SETTINGS
    assert not (tmp_path / "backups").exists()
    assert service.get_state()["hide_ai_attribution"] is False

    result = service.update({"hide_ai_attribution": True, "disable_auto_upgrade": True})
    assert result["ok"] is True
    assert result["state"]["hide_ai_attribution"] is True
    assert result["state"]["disable_auto_upgrade"] is True
    text = settings.read_text(encoding="utf-8")
    assert "// keep this comment" in text
    data = loads_jsonc(text)
    assert data["attribution"] == QUICK_TOGGLE_ATTRIBUTION
    assert data["env"]["DISABLE_AUTOUPDATER"] == "1"
    assert data["env"]["MY_CUSTOM_VAR"] == "keep-me"
    assert data["permissions"] == {"allow_file_access": True}
    assert data["enabledPlugins"] == {"a": True}
    backups = list((tmp_path / "backups" / "live-first-write").glob("*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == ORIGINAL_SETTINGS

    cleared = service.update({"hide_ai_attribution": False, "disable_auto_upgrade": False})
    assert cleared["state"]["hide_ai_attribution"] is False
    assert cleared["state"]["disable_auto_upgrade"] is False
    data = loads_jsonc(settings.read_text(encoding="utf-8"))
    assert "attribution" not in data
    assert "DISABLE_AUTOUPDATER" not in data["env"]
    assert data["env"]["MY_CUSTOM_VAR"] == "keep-me"
    assert data["env"]["ANTHROPIC_API_KEY"] == "old"
    assert "// keep this comment" in settings.read_text(encoding="utf-8")

    # Disabling toggles that were never enabled must not create files.
    store2, home2, service2, settings2 = setup(tmp_path / "second", None)
    noop = service2.update({"hide_ai_attribution": False, "skip_first_run": False})
    assert noop["changed_files"] == []
    assert not settings2.exists()


def test_extension_integration_and_skip_first_run(tmp_path):
    store, home, service, settings = setup(tmp_path)
    ext_path = home / ".claude" / "config.json"
    global_path = home / ".claude.json"
    ext_path.write_text(
        json.dumps({"theme": "dark", "primaryApiKey": "old"}), encoding="utf-8"
    )
    global_path.write_text(
        json.dumps({"numStartups": 5, "hasCompletedOnboarding": False}), encoding="utf-8"
    )

    result = service.update({"extension_integration": True, "skip_first_run": True})
    state = result["state"]
    assert state["extension_integration"] is True
    assert state["skip_first_run"] is True
    ext = loads_jsonc(ext_path.read_text(encoding="utf-8"))
    assert ext == {"theme": "dark", "primaryApiKey": "any"}
    glob = loads_jsonc(global_path.read_text(encoding="utf-8"))
    assert glob == {"numStartups": 5, "hasCompletedOnboarding": True}

    off = service.update({"extension_integration": False, "skip_first_run": False})
    assert off["state"]["extension_integration"] is False
    assert off["state"]["skip_first_run"] is False
    assert loads_jsonc(ext_path.read_text(encoding="utf-8")) == {"theme": "dark"}
    assert loads_jsonc(global_path.read_text(encoding="utf-8")) == {"numStartups": 5}
    # unrelated settings.json untouched by extension / onboarding toggles
    assert settings.read_text(encoding="utf-8") == ORIGINAL_SETTINGS

    # Enabling on missing files creates them with only the managed keys.
    store2, home2, service2, _ = setup(tmp_path / "fresh", None)
    created = service2.update({"extension_integration": True, "skip_first_run": True})
    assert created["state"]["extension_integration"] is True
    assert created["state"]["skip_first_run"] is True
    assert loads_jsonc((home2 / ".claude" / "config.json").read_text()) == {
        "primaryApiKey": "any"
    }
    assert loads_jsonc((home2 / ".claude.json").read_text()) == {
        "hasCompletedOnboarding": True
    }


def test_preferences_external_change_parse_error_and_validation(tmp_path):
    store, home, service, settings = setup(tmp_path)

    with pytest.raises(ExternalChangeError):
        service.update(
            {"hide_ai_attribution": True},
            expected_fingerprints={str(settings): fingerprint("something-else")},
        )
    assert settings.read_text(encoding="utf-8") == ORIGINAL_SETTINGS
    assert not (tmp_path / "backups").exists()

    bad = "{ not valid json"
    settings.write_text(bad, encoding="utf-8")
    state = service.get_state()
    assert state["hide_ai_attribution"] is False
    assert str(settings) in state["parse_errors"]
    with pytest.raises(ParseError):
        service.update({"hide_ai_attribution": True})
    assert settings.read_text(encoding="utf-8") == bad

    for body in (
        {"unknown": True},
        {"hide_ai_attribution": "yes"},
        {"dry_run": "yes"},
        {"expected_fingerprints": []},
    ):
        with pytest.raises(ValueError):
            service.update(body)


def test_preferences_route_get_put_and_auth(tmp_path):
    store, home, service, settings = setup(tmp_path)

    class FakeHandler:
        def __init__(self, body=None, authed=True):
            self.body = body if body is not None else {}
            self.authed = authed
            self.sent = []

        def _auth(self):
            if not self.authed:
                self._send(401, {"error": "missing_bearer"})
                return None
            return "sess_test"

        def _body(self):
            return self.body

        def _send(self, code, payload):
            self.sent.append((code, payload))

        @property
        def last(self):
            return self.sent[-1]

    class FakeDaemon:
        def __init__(self):
            self.store = store
            self.vault = None
            self.home = home
            self.platform = "linux"
            self.env = {}
            self.backup_root = tmp_path / "backups"

    daemon = FakeDaemon()
    handler = FakeHandler(authed=False)
    assert m0_handle(daemon, handler, "GET", "/api/apps/claude/preferences") is True
    assert handler.last[0] == 401

    handler = FakeHandler()
    assert m0_handle(daemon, handler, "GET", "/api/apps/claude/preferences") is True
    assert handler.last[0] == 200
    assert handler.last[1]["hide_ai_attribution"] is False

    handler = FakeHandler({"hide_ai_attribution": True, "dry_run": True})
    assert m0_handle(daemon, handler, "PUT", "/api/apps/claude/preferences") is True
    assert handler.last[0] == 200
    assert handler.last[1]["dry_run"] is True
    assert settings.read_text(encoding="utf-8") == ORIGINAL_SETTINGS

    handler = FakeHandler(
        {
            "hide_ai_attribution": True,
            "extension_integration": True,
            "expected_fingerprints": {str(settings): fingerprint(ORIGINAL_SETTINGS)},
        }
    )
    assert m0_handle(daemon, handler, "PUT", "/api/apps/claude/preferences") is True
    assert handler.last[0] == 200
    assert handler.last[1]["state"]["hide_ai_attribution"] is True
    assert handler.last[1]["state"]["extension_integration"] is True
    assert loads_jsonc(settings.read_text(encoding="utf-8"))["attribution"] == QUICK_TOGGLE_ATTRIBUTION

    handler = FakeHandler({"bogus": True})
    assert m0_handle(daemon, handler, "PUT", "/api/apps/claude/preferences") is True
    assert handler.last[0] == 400


def test_per_provider_quick_toggles_store_and_writer(tmp_path):
    store, home, service, settings = setup(tmp_path)
    vault = type(
        "Vault",
        (),
        {
            "values": {},
            "set_secret": lambda self, ref, value: self.values.__setitem__(ref, value),
            "get_secret": lambda self, ref: self.values.get(ref),
            "delete_secret": lambda self, ref: self.values.pop(ref, None),
        },
    )()
    cards = AppProviderStore(store, vault=vault)
    card = cards.create_card(
        "claude",
        {
            "name": "Toggles",
            "base_url": "https://api.example",
            "api_key": "sk-test",
            "quick_toggles": {
                "enable_tool_search": True,
                "disable_artifact_tool": True,
                "disable_auto_mode_server_checks": True,
            },
        },
    )
    assert card["settings"]["quick_toggles"] == {
        "enable_tool_search": True,
        "disable_artifact_tool": True,
        "disable_auto_mode_server_checks": True,
    }
    with pytest.raises(ValueError):
        cards.create_card(
            "claude",
            {"name": "Bad", "quick_toggles": {"unknown": True}},
        )
    with pytest.raises(ValueError):
        cards.create_card(
            "claude",
            {"name": "Bad", "quick_toggles": {"enable_tool_search": "yes"}},
        )

    writer = ClaudeCodeWriter(home / ".claude", backup_root=tmp_path / "backups")
    target = cards.resolve_target(card["id"])
    env = loads_jsonc(writer.plan(target).files[0].new_text)["env"]
    assert env["ENABLE_TOOL_SEARCH"] == "true"
    assert env["CLAUDE_CODE_DISABLE_ARTIFACT"] == "1"
    assert env["CLAUDE_CODE_AUTO_MODE_SERVER"] == "0"
    assert "DISABLE_AUTOUPDATER" not in env

    updated = cards.update_card(
        card["id"],
        {
            "quick_toggles": {
                "enable_tool_search": False,
                "disable_artifact_tool": True,
            }
        },
    )
    assert updated["settings"]["quick_toggles"] == {
        "enable_tool_search": False,
        "disable_artifact_tool": True,
    }
    env = loads_jsonc(writer.plan(cards.resolve_target(card["id"])).files[0].new_text)["env"]
    assert "ENABLE_TOOL_SEARCH" not in env
    assert env["CLAUDE_CODE_DISABLE_ARTIFACT"] == "1"
    assert "CLAUDE_CODE_AUTO_MODE_SERVER" not in env

    # Null / empty clears all toggles, and unchecking removes managed keys.
    cleared = cards.update_card(card["id"], {"quick_toggles": None})
    assert "quick_toggles" not in cleared["settings"]

    # Explicit JSON env is honored when no toggle overrides it.
    manual = cards.create_card(
        "claude",
        {
            "name": "Manual",
            "base_url": "https://api.example",
            "api_key": "sk-manual",
            "env": {"ENABLE_TOOL_SEARCH": "false"},
        },
    )
    env = loads_jsonc(writer.plan(cards.resolve_target(manual["id"])).files[0].new_text)["env"]
    assert env["ENABLE_TOOL_SEARCH"] == "false"
    cards.update_card(
        manual["id"],
        {"quick_toggles": {"enable_tool_search": True}},
    )
    env = loads_jsonc(writer.plan(cards.resolve_target(manual["id"])).files[0].new_text)["env"]
    assert env["ENABLE_TOOL_SEARCH"] == "true"

    official = ProviderTarget(app_id="claude", name="Official", kind="official")
    official_env = loads_jsonc(writer.plan(official).files[0].new_text).get("env", {})
    assert "ENABLE_TOOL_SEARCH" not in official_env
    assert "CLAUDE_CODE_DISABLE_ARTIFACT" not in official_env
    assert "CLAUDE_CODE_AUTO_MODE_SERVER" not in official_env


def test_switch_preserves_global_toggles_and_extension_files(tmp_path):
    store, home, service, settings = setup(tmp_path)
    service.update(
        {
            "hide_ai_attribution": True,
            "disable_auto_upgrade": True,
            "extension_integration": True,
            "skip_first_run": True,
        }
    )
    vault = type(
        "Vault",
        (),
        {
            "values": {},
            "set_secret": lambda self, ref, value: self.values.__setitem__(ref, value),
            "get_secret": lambda self, ref: self.values.get(ref),
            "delete_secret": lambda self, ref: self.values.pop(ref, None),
        },
    )()
    cards = AppProviderStore(store, vault=vault)
    card = cards.create_card(
        "claude",
        {
            "name": "Acme",
            "base_url": "https://api.acme.test",
            "api_key": "sk-acme",
            "quick_toggles": {"disable_artifact_tool": True},
        },
    )
    switcher = AppSwitchService(
        store,
        vault=vault,
        backup_root=tmp_path / "backups",
        journal=IntentJournal(tmp_path / "journal"),
        home=home,
        platform="linux",
        env={},
    )
    switcher.switch("claude", card["id"])
    data = loads_jsonc(settings.read_text(encoding="utf-8"))
    assert data["attribution"] == QUICK_TOGGLE_ATTRIBUTION
    assert data["env"]["DISABLE_AUTOUPDATER"] == "1"
    assert data["env"]["CLAUDE_CODE_DISABLE_ARTIFACT"] == "1"
    assert data["env"]["ANTHROPIC_API_KEY"] == "sk-acme"
    assert loads_jsonc((home / ".claude" / "config.json").read_text()) == {
        "primaryApiKey": "any"
    }
    assert loads_jsonc((home / ".claude.json").read_text()) == {
        "hasCompletedOnboarding": True
    }

    switcher.switch_official("claude")
    data = loads_jsonc(settings.read_text(encoding="utf-8"))
    assert data["attribution"] == QUICK_TOGGLE_ATTRIBUTION
    assert data["env"] == {"DISABLE_AUTOUPDATER": "1", "MY_CUSTOM_VAR": "keep-me"}
    assert loads_jsonc((home / ".claude" / "config.json").read_text()) == {
        "primaryApiKey": "any"
    }
    assert loads_jsonc((home / ".claude.json").read_text()) == {
        "hasCompletedOnboarding": True
    }
