from __future__ import annotations

import io
import json
import sys
import urllib.error
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.providers.gateway import ProviderGateway  # noqa: E402
from dearsoft_skillsd.providers.registry import ProviderRegistry  # noqa: E402
from dearsoft_skillsd.providers.router import FallbackRouter, budget_allows  # noqa: E402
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


class EmptyIndex:
    def resolve_task(self, _task):
        return {"mode": "none", "matched_skills": []}


class FakeResponse:
    def __init__(self, status=200, headers=None, payload=b"{}"):
        self.status = status
        self.headers = headers or {"Content-Type": "application/json"}
        self._payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self._payload


@pytest.fixture
def registry(tmp_path):
    vault = MemoryVault()
    return ProviderRegistry(Store(tmp_path / "providers.sqlite"), vault), vault


def profile(provider_id, **overrides):
    return {
        "id": provider_id,
        "display_name": provider_id.title(),
        "protocol": "openai-compatible",
        "tier": "free",
        "base_url": f"https://{provider_id}.example.test/v1",
        "default_model": f"{provider_id}-model",
        "models": [f"{provider_id}-model"],
        **overrides,
    }


def test_routing_config_persists_order_and_clears_active_snapshot(registry):
    providers, _ = registry
    for provider_id in ("alpha", "beta", "gamma"):
        providers.add(profile(provider_id))

    config = providers.store.set_routing_config({
        "mode": "routing",
        "queue": ["gamma", "alpha", "beta"],
        "aggregation": ["beta", "gamma"],
    })

    assert config["mode"] == "routing"
    assert config["queue"] == ["gamma", "alpha", "beta"]
    assert config["aggregation"] == ["beta", "gamma"]
    assert {p["id"]: p["priority"] for p in providers.list()} == {
        "gamma": 10,
        "alpha": 20,
        "beta": 30,
    }

    snapshot = providers.store.create_configuration_profile("Queue snapshot")
    assert snapshot["connection_mode"] == "routing"
    providers.store.activate_configuration_profile(snapshot["id"])
    assert providers.store.list_configuration_profiles()[0]["active"] is True

    providers.store.set_routing_config({
        "mode": "direct",
        "queue": ["alpha", "beta", "gamma"],
        "aggregation": ["beta"],
    })
    assert providers.store.list_configuration_profiles()[0]["active"] is False


@pytest.mark.parametrize("changes", [
    {"mode": "invalid", "queue": ["alpha"], "aggregation": []},
    {"mode": "routing", "queue": ["missing"], "aggregation": []},
    {"mode": "routing", "queue": ["alpha", "alpha"], "aggregation": []},
    {"mode": "aggregation", "queue": ["alpha"], "aggregation": []},
])
def test_routing_config_rejects_invalid_settings(registry, changes):
    providers, _ = registry
    providers.add(profile("alpha"))
    with pytest.raises(ValueError):
        providers.store.set_routing_config(changes)


def test_configuration_snapshot_restores_routing_and_active_provider(registry):
    providers, _ = registry
    providers.add(profile("alpha", default_model="alpha-1", models=["alpha-1", "alpha-2"]))
    providers.add(profile("beta", default_model="beta-1", models=["beta-1"]))
    providers.store.set_routing_config({
        "mode": "routing",
        "queue": ["beta", "alpha"],
        "aggregation": ["alpha", "beta"],
    })
    providers.store.activate_provider("beta", "beta-1")
    saved = providers.store.create_configuration_profile("Routed setup")

    providers.store.set_routing_config({
        "mode": "direct",
        "queue": ["alpha", "beta"],
        "aggregation": ["alpha"],
    })
    providers.store.activate_provider("alpha", "alpha-2")
    providers.add(profile("gamma"))

    result = providers.store.activate_configuration_profile(saved["id"])
    config = providers.store.routing_config()
    active = providers.store.active_provider()

    assert result["connection_mode"] == "routing"
    assert config["mode"] == "routing"
    assert config["queue"] == ["beta", "alpha"]
    assert config["aggregation"] == ["alpha", "beta"]
    assert config["default_provider_id"] == "beta"
    assert active["id"] == "beta"
    assert active["default_model"] == "beta-1"
    snapshots = providers.store.list_configuration_profiles()
    assert snapshots[0]["active"] is True
    assert snapshots[0]["connection_mode"] == "routing"
    by_id = {item["id"]: item for item in providers.list()}
    assert by_id["alpha"]["default_model"] == "alpha-1"
    assert by_id["gamma"]["enabled"] is False


def test_configuration_export_import_preserves_routing_without_credentials(registry, tmp_path):
    providers, _ = registry
    providers.add(profile("alpha"), api_key="secret-alpha")
    providers.add(profile("beta"))
    providers.store.set_routing_config({
        "mode": "routing",
        "queue": ["beta", "alpha"],
        "aggregation": ["alpha", "beta"],
    })
    providers.store.activate_provider("beta", "beta-model")
    providers.store.create_configuration_profile("Portable routing")

    exported = providers.store.export_configuration_profiles()
    assert "secret-alpha" not in str(exported)
    assert "api_key_keyring_ref" not in str(exported)
    assert exported[0]["routing"]["mode"] == "routing"
    assert exported[0]["routing"]["queue"] == ["beta", "alpha"]

    target = Store(tmp_path / "target.sqlite")
    assert target.import_configuration_profiles(exported) == 1
    imported = target.list_configuration_profiles()[0]
    assert imported["connection_mode"] == "routing"
    result = target.activate_configuration_profile(imported["id"])
    config = target.routing_config()
    assert result["connection_mode"] == "routing"
    assert config["queue"] == ["beta", "alpha"]
    assert config["aggregation"] == ["alpha", "beta"]
    assert config["default_provider_id"] == "beta"


def test_legacy_configuration_profile_restores_priority_queue(registry):
    providers, _ = registry
    providers.add(profile("alpha"))
    providers.add(profile("beta"))
    providers.store.set_routing_config({
        "mode": "aggregation",
        "queue": ["beta", "alpha"],
        "aggregation": ["beta"],
    })
    legacy_providers = [
        ProviderRegistry.normalize(profile("beta", priority=10)),
        ProviderRegistry.normalize(profile("alpha", priority=20)),
    ]
    assert providers.store.import_configuration_profiles([{
        "display_name": "Legacy setup",
        "providers": legacy_providers,
    }]) == 1
    saved = next(item for item in providers.store.list_configuration_profiles() if item["display_name"] == "Legacy setup")
    assert saved["connection_mode"] is None

    providers.store.activate_configuration_profile(saved["id"])
    config = providers.store.routing_config()
    assert config["mode"] == "aggregation"
    assert config["queue"] == ["beta", "alpha"]
    assert config["aggregation"] == ["beta"]


@pytest.mark.parametrize("routing", [
    {"mode": "invalid", "queue": ["alpha"], "aggregation": []},
    {"mode": "routing", "queue": ["missing"], "aggregation": []},
    {"mode": "routing", "queue": ["alpha", "alpha"], "aggregation": []},
    {"mode": "direct", "queue": ["alpha"], "aggregation": [], "active_provider_id": "missing"},
    {"mode": "aggregation", "queue": ["alpha"], "aggregation": []},
])
def test_configuration_import_rejects_invalid_routing(registry, routing):
    providers, _ = registry
    item = ProviderRegistry.normalize(profile("alpha"))
    with pytest.raises(ValueError):
        providers.store.import_configuration_profiles([{
            "display_name": "Broken routing",
            "providers": [item],
            "routing": routing,
        }])


@pytest.mark.parametrize(("daily", "monthly", "expected"), [
    (0, 0, True),
    (None, None, True),
    (5, 0, False),
    (0, 5, False),
    (-1, 0, False),
    ("not-a-number", 0, False),
])
def test_paid_budget_guard_fails_closed_when_cap_configured(daily, monthly, expected):
    assert budget_allows({
        "daily_budget_usd": daily,
        "monthly_budget_usd": monthly,
    }) is expected


def test_fallback_router_skips_paid_provider_with_configured_cap(registry):
    providers, vault = registry
    providers.add(profile("paid-one", tier="paid", daily_budget_usd=5, priority=10))
    providers.add(profile("free-one", tier="free", priority=20))
    router = FallbackRouter(index=EmptyIndex(), store=providers.store, vault=vault)
    calls = []

    def fake_chat(_base_url, _task, prov=None):
        calls.append(prov["id"])
        return "ok"

    with patch.object(router, "_probe", return_value=False), patch.object(router, "_chat", side_effect=fake_chat):
        result = router.route("do something")

    assert result.source == "free-one"
    assert calls == ["free-one"]


def test_gateway_routing_failover_uses_fallback_provider_model(registry):
    providers, vault = registry
    providers.add(profile(
        "alpha",
        default_model="alpha-default",
        models=["shared-model", "alpha-default"],
        priority=10,
    ))
    providers.add(profile(
        "beta",
        default_model="beta-default",
        models=["beta-default"],
        priority=20,
    ))
    providers.store.set_routing_config({
        "mode": "routing",
        "queue": ["alpha", "beta"],
        "aggregation": [],
    })
    gateway = ProviderGateway(providers.store, vault)
    requests = []

    def fake_urlopen(request, timeout):
        requests.append((request.full_url, json.loads(request.data)))
        if len(requests) == 1:
            raise urllib.error.HTTPError(
                request.full_url, 503, "unavailable", {}, io.BytesIO(b'{"error":"down"}')
            )
        return FakeResponse(200, {"Content-Type": "application/json"}, b'{"ok":true}')

    with patch("dearsoft_skillsd.providers.gateway.urllib.request.urlopen", side_effect=fake_urlopen):
        status, _headers, body, provider_id = gateway.forward(
            "/v1/chat/completions",
            {"model": "shared-model", "messages": [{"role": "user", "content": "hello"}]},
            {"accept": "application/json"},
        )

    assert status == 200
    assert provider_id == "beta"
    assert json.loads(body) == {"ok": True}
    assert requests[0][1]["model"] == "shared-model"
    assert requests[1][1]["model"] == "beta-default"


def test_gateway_blocks_paid_provider_with_configured_budget_cap(registry):
    providers, vault = registry
    providers.add(profile("paid-one", tier="paid", daily_budget_usd=5))
    providers.store.activate_provider("paid-one", "paid-one-model")
    providers.store.set_routing_config({
        "mode": "direct",
        "queue": ["paid-one"],
        "aggregation": [],
    })
    gateway = ProviderGateway(providers.store, vault)

    with patch(
        "dearsoft_skillsd.providers.gateway.urllib.request.urlopen",
        side_effect=AssertionError("budget-blocked provider must not make a network request"),
    ):
        status, _headers, body, provider_id = gateway.forward(
            "/v1/chat/completions",
            {"model": "paid-one-model", "messages": [{"role": "user", "content": "hello"}]},
            {"accept": "application/json"},
        )

    assert status == 402
    assert provider_id == "paid-one"
    assert json.loads(body)["error"] == "provider_budget_exhausted"
