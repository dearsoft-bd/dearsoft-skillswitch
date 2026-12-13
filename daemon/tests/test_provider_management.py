from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.providers.registry import ProviderRegistry  # noqa: E402
from dearsoft_skillsd.providers.router import FallbackRouter  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402


class MemoryVault:
    def __init__(self):
        self.values = {}

    def set_secret(self, ref, value):
        self.values[ref] = value

    def get_secret(self, ref):
        return self.values.get(ref)

    def delete_secret(self, ref):
        self.values.pop(ref, None)


@pytest.fixture
def registry(tmp_path):
    vault = MemoryVault()
    return ProviderRegistry(Store(tmp_path / "providers.sqlite"), vault), vault


def profile(**overrides):
    return {
        "id": "my-provider",
        "display_name": "My provider",
        "protocol": "openai-compatible",
        "tier": "paid-fallback",
        "base_url": "https://api.example.test/v1",
        "default_model": "model-a",
        "models": ["model-a", "model-b"],
        **overrides,
    }


def test_profile_create_and_update_preserves_existing_secret(registry):
    store, vault = registry
    store.add(profile(), api_key="secret-value")

    saved = store.add(profile(display_name="Renamed"))

    assert saved["display_name"] == "Renamed"
    assert saved["keyring_ref"] == "provider/my-provider"
    assert vault.get_secret("provider/my-provider") == "secret-value"
    row = store.store.list_providers()[0]
    assert row["api_key_keyring_ref"] == "provider/my-provider"
    assert "secret-value" not in str(row)


def test_profile_key_can_be_cleared_explicitly(registry):
    store, vault = registry
    store.add(profile(), api_key="secret-value")

    saved = store.add(profile(clear_api_key=True))

    assert saved["keyring_ref"] is None
    assert vault.get_secret("provider/my-provider") is None


def test_delete_removes_profile_and_key(registry):
    store, vault = registry
    store.add(profile(), api_key="secret-value")

    store.delete("my-provider")

    assert store.list() == []
    assert vault.get_secret("provider/my-provider") is None


def test_quick_switch_sets_model_and_clear_restores_automatic_selection(registry):
    profiles, _ = registry
    profiles.add(profile(), api_key="secret-value")

    selected = profiles.store.activate_provider("my-provider", "model-b")

    assert selected["id"] == "my-provider"
    assert selected["default_model"] == "model-b"
    assert profiles.store.active_provider()["models"] == ["model-a", "model-b"]
    profiles.store.activate_provider(None)
    assert profiles.store.active_provider() is None


def test_quick_switch_rejects_disabled_profile_and_unsafe_model(registry):
    profiles, _ = registry
    profiles.add(profile(enabled=False), api_key="secret-value")
    with pytest.raises(ValueError, match="disabled"):
        profiles.store.activate_provider("my-provider", "model-a")
    profiles.add(profile(), api_key="secret-value")
    with pytest.raises(ValueError, match="model"):
        profiles.store.activate_provider("my-provider", "bad\nmodel")


def test_savings_summary_reports_provider_calls_without_claiming_token_cost_data(registry):
    profiles, _ = registry
    summary = profiles.store.savings_summary()
    assert summary["provider_calls_30d"] == 0
    assert summary["provider_breakdown"] == []
    assert summary["token_usage_available"] is False
    assert summary["cost_tracking_available"] is False


@pytest.mark.parametrize("changes", [
    {"id": "../unsafe"},
    {"base_url": "http://api.example.test/v1"},
    {"base_url": "https://user:pass@api.example.test/v1"},
    {"base_url": "https://api.example.test/v1?key=secret"},
    {"models": [""]},
    {"enabled_apps": ["../../other"]},
    {"timeout_seconds": 0},
    {"daily_budget_usd": -1},
])
def test_invalid_profiles_are_rejected(registry, changes):
    store, _ = registry
    with pytest.raises(ValueError):
        store.add(profile(**changes))
    assert store.store.list_providers() == []


def test_local_http_endpoint_is_allowed(registry):
    store, _ = registry
    saved = store.add(profile(base_url="http://127.0.0.1:8081/v1"))
    assert saved["base_url"] == "http://127.0.0.1:8081/v1"


def test_configuration_snapshot_restores_provider_set_and_model(registry):
    store, vault = registry
    store.add(profile(), api_key="secret-value")
    saved = store.store.create_configuration_profile("Local-first")

    store.add(profile(default_model="model-b", models=["model-b"]))
    store.add(profile(id="other-provider", base_url="https://other.example.test/v1"))
    result = store.store.activate_configuration_profile(saved["id"])

    providers = {p["id"]: p for p in store.list()}
    assert result["ok"] is True
    assert providers["my-provider"]["default_model"] == "model-a"
    assert providers["my-provider"]["enabled"] is True
    assert providers["other-provider"]["enabled"] is False
    assert providers["my-provider"]["api_key_keyring_ref"] == "provider/my-provider"
    assert vault.get_secret("provider/my-provider") == "secret-value"
    assert store.store.list_configuration_profiles()[0]["active"] is True


def test_configuration_snapshot_export_and_import_omit_credentials(registry, tmp_path):
    store, _ = registry
    store.add(profile(), api_key="secret-value")
    store.store.create_configuration_profile("Portable setup")

    exported = store.store.export_configuration_profiles()
    assert "secret-value" not in str(exported)
    assert "api_key_keyring_ref" not in str(exported)

    target = Store(tmp_path / "imported.sqlite")
    imported = target.import_configuration_profiles(exported)
    assert imported == 1
    assert target.list_configuration_profiles()[0]["display_name"] == "Portable setup"


@pytest.mark.parametrize(
    ("protocol", "base_url", "response", "expected_path", "expected_header"),
    [
        ("anthropic-compatible", "https://api.anthropic.com/v1", {"content": [{"type": "text", "text": "hello"}]}, "/v1/messages", "X-api-key"),
        ("gemini", "https://generativelanguage.googleapis.com/v1beta", {"candidates": [{"content": {"parts": [{"text": "hello"}]}}]}, "/v1beta/models/gemini-test:generateContent", "X-goog-api-key"),
    ],
)
def test_protocol_router_uses_protocol_auth_and_path(registry, protocol, base_url, response, expected_path, expected_header):
    store, vault = registry
    profile_id = "protocol-provider"
    ProviderRegistry(store.store, vault).add(
        profile(id=profile_id, protocol=protocol, base_url=base_url, default_model="gemini-test"),
        api_key="secret-value",
    )
    provider = store.list()[0]
    router = FallbackRouter(index=None, store=store.store, vault=vault)
    captured = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps(response).encode()

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["headers"] = {key.lower(): value for key, value in request.header_items()}
        captured["body"] = json.loads(request.data)
        return Response()

    with patch("dearsoft_skillsd.providers.router.urllib.request.urlopen", side_effect=fake_urlopen):
        output = router._chat(base_url, "hello", provider)

    assert output == "hello"
    assert captured["url"].endswith(expected_path)
    assert captured["headers"][expected_header.lower()] == "secret-value"
    assert "secret-value" not in captured["url"]
    assert "messages" in captured["body"] or "contents" in captured["body"]
