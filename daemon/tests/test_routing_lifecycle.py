from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore  # noqa: E402
from dearsoft_skillsd.app_switching import AppSwitchService  # noqa: E402
from dearsoft_skillsd.config_engine import IntentJournal  # noqa: E402
from dearsoft_skillsd.gateway.service import RoutingService  # noqa: E402
from dearsoft_skillsd.routing_clients import RoutingClientService  # noqa: E402
from dearsoft_skillsd.routing_lifecycle import RoutingLifecycle  # noqa: E402
from dearsoft_skillsd.store import Store  # noqa: E402

ORIGINAL_SETTINGS = (
    "{\n"
    '  "permissions": {"keep": true},\n'
    '  "env": {\n'
    '    "ANTHROPIC_API_KEY": "old",\n'
    '    "ANTHROPIC_BASE_URL": "https://old.example"\n'
    "  }\n"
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


def make_env(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    cards = AppProviderStore(store, vault=vault)
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    settings = home / ".claude" / "settings.json"
    settings.write_text(ORIGINAL_SETTINGS, encoding="utf-8")
    card = cards.create_card(
        "claude",
        {
            "name": "Acme",
            "base_url": "https://claude.example",
            "api_key": "sk-real",
            "default_model": "claude-sonnet-4-5",
            "upstream_format": "anthropic_messages",
        },
    )
    cards.set_active_card("claude", card["id"], "direct")
    switcher = AppSwitchService(
        store,
        vault=vault,
        cards=cards,
        backup_root=tmp_path / "backups",
        journal=IntentJournal(tmp_path / "journal"),
        home=home,
        platform="linux",
        env={},
    )
    clients = RoutingClientService(store, cards, vault, switcher=switcher)
    service = RoutingService(cards, vault=vault, store=store)
    lifecycle = RoutingLifecycle(
        store, cards, vault=vault, service=service, clients=clients
    )
    return store, vault, cards, home, settings, clients, service, lifecycle


def insert_pending_intent(store, app_id="claude", model="claude-sonnet-4-5"):
    payload = {
        "app_id": app_id,
        "base_url": "http://127.0.0.1:1/claude",
        "model": model,
    }
    with store._lock:
        store._conn.execute(
            "INSERT INTO routing_intents "
            "(id, app_id, kind, payload_json, state, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (
                "ri-pending-1",
                app_id,
                "routing_client_apply",
                json.dumps(payload),
                "pending",
                1.0,
                1.0,
            ),
        )
        store._conn.commit()


def test_startup_auto_starts_recovers_intents_reattaches_and_restores_on_quit(
    tmp_path,
):
    store, vault, cards, home, settings, clients, service, lifecycle = make_env(
        tmp_path
    )
    service.update_config(
        {
            "host": "127.0.0.1",
            "port": 0,
            "auto_start": True,
            "restore_direct_on_quit": True,
        }
    )
    insert_pending_intent(store)
    try:
        first = lifecycle.startup()
        assert first["ok"] is True
        assert first["service"]["started"] is True
        assert service.is_running() is True
        assert service.address().startswith("http://127.0.0.1:")
        recovered = first["recovered_intents"]
        assert len(recovered) == 1
        assert recovered[0]["state"] == "recovered"
        assert recovered[0]["app_id"] == "claude"
        assert recovered[0]["new_intent_id"]
        intents = {item["id"]: item for item in clients.intents("claude")}
        assert intents["ri-pending-1"]["state"] == "recovered"
        routed = clients.routed_apps()
        assert "claude" in routed
        address = service.address()
        assert routed["claude"]["base_url"] == address + "/claude"
        data = json.loads(settings.read_text(encoding="utf-8"))
        assert data["env"]["ANTHROPIC_BASE_URL"] == address + "/claude"

        # Stale stored address triggers re-attach with the live address.
        stale = clients.routed_apps()
        stale["claude"]["address"] = "http://127.0.0.1:1"
        stale["claude"]["base_url"] = "http://127.0.0.1:1/claude"
        clients._write_routed(stale)
        second = lifecycle.startup()
        assert "claude" in second["routed"]["reattached"]
        assert (
            clients.routed_apps()["claude"]["base_url"] == address + "/claude"
        )

        # Rotating the gateway key marks client config drifted and reattaches.
        service.rotate_access_key()
        new_key = service.access_key()
        third = lifecycle.startup()
        assert "claude" in third["routed"]["reattached"]
        assert (
            json.loads(settings.read_text(encoding="utf-8"))["env"][
                "ANTHROPIC_API_KEY"
            ]
            == new_key
        )
        assert new_key not in json.dumps(third)
    finally:
        shutdown = lifecycle.shutdown()
    assert shutdown["ok"] is True
    assert shutdown["restore_direct_on_quit"] is True
    assert shutdown["service_stopped"] is True
    assert service.is_running() is False
    assert clients.routed_apps() == {}
    direct = json.loads(settings.read_text(encoding="utf-8"))
    assert direct["env"]["ANTHROPIC_BASE_URL"] == "https://claude.example"
    assert direct["env"]["ANTHROPIC_API_KEY"] == "sk-real"


def test_startup_without_auto_start_marks_intent_interrupted_then_recovers(tmp_path):
    store, vault, cards, home, settings, clients, service, lifecycle = make_env(
        tmp_path
    )
    insert_pending_intent(store)
    try:
        first = lifecycle.startup()
        assert first["service"]["started"] is False
        assert first["service"]["reason"] == "auto_start_disabled"
        assert first["recovered_intents"][0]["state"] == "interrupted"
        assert service.is_running() is False
        intents = {item["id"]: item for item in clients.intents("claude")}
        assert intents["ri-pending-1"]["state"] == "interrupted"

        service.start()
        second = lifecycle.startup()
        assert second["service"]["reason"] == "already_running"
        assert second["recovered_intents"][0]["state"] == "recovered"
        assert "claude" in clients.routed_apps()
        routed_text = settings.read_text(encoding="utf-8")
        live_base_url = service.address() + "/claude"
        assert live_base_url in routed_text
    finally:
        shutdown = lifecycle.shutdown()
    assert shutdown["restore_direct_on_quit"] is False
    assert shutdown["service_stopped"] is True
    assert service.is_running() is False
    # restore_direct_on_quit is false: routed client registry/config stay.
    assert "claude" in clients.routed_apps()
    assert live_base_url in settings.read_text(encoding="utf-8")
