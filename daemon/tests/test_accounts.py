from __future__ import annotations

import json
import sys
import urllib.parse
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.accounts import (  # noqa: E402
    ACCOUNT_TYPES,
    AccountError,
    AccountService,
)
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


class FakeTransport:
    def __init__(self):
        self.calls = []
        self.fail_codes = set()
        self.no_refresh_codes = set()
        self.fail_refresh = False

    def __call__(self, method, url, headers, data, timeout):
        form = {}
        if data:
            text = data.decode("utf-8") if isinstance(data, (bytes, bytearray)) else str(data)
            form = {key: values[0] for key, values in urllib.parse.parse_qs(text).items() if values}
        self.calls.append(
            {"method": method, "url": url, "headers": dict(headers or {}), "form": form, "timeout": timeout}
        )
        if "token" in url:
            grant = form.get("grant_type")
            if grant == "authorization_code":
                code = form.get("code")
                if code in self.fail_codes:
                    return 400, {}, b'{"error":"bad_code"}'
                if code in self.no_refresh_codes:
                    return (
                        200,
                        {},
                        json.dumps(
                            {
                                "access_token": "access-norefresh",
                                "expires_in": 1800,
                                "token_type": "Bearer",
                            }
                        ).encode("utf-8"),
                    )
                return (
                    200,
                    {},
                    json.dumps(
                        {
                            "access_token": "access-1",
                            "refresh_token": "refresh-1",
                            "expires_in": 3600,
                            "token_type": "Bearer",
                            "scope": "read:user",
                        }
                    ).encode("utf-8"),
                )
            if grant == "refresh_token":
                if self.fail_refresh:
                    return 400, {}, b'{"error":"invalid_grant"}'
                return (
                    200,
                    {},
                    json.dumps(
                        {
                            "access_token": "access-2",
                            "refresh_token": "refresh-2",
                            "expires_in": 7200,
                            "token_type": "Bearer",
                        }
                    ).encode("utf-8"),
                )
            return 400, {}, b"{}"
        if "user" in url:
            return (
                200,
                {},
                json.dumps({"login": "octo", "email": "octo@example.com"}).encode("utf-8"),
            )
        return 404, {}, b"{}"


PROVIDERS = {
    "copilot": {
        "authorize_url": "https://auth.example.com/authorize",
        "token_url": "https://auth.example.com/token",
        "profile_url": "https://api.example.com/user",
        "client_id": "cid",
        "scopes": "read:user",
    },
    "codex": {
        "authorize_url": "https://auth.example.com/codex/authorize",
        "token_url": "https://auth.example.com/codex/token",
        "profile_url": "",
        "client_id": "cid-codex",
        "scopes": "openid offline_access",
    },
}


def make_service(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    transport = FakeTransport()
    service = AccountService(
        store,
        vault,
        clock=lambda: 1700010000.0,
        transport=transport,
        providers=PROVIDERS,
        redirect_uri="http://127.0.0.1:9876/callback",
        timeout=12.0,
    )
    return service, store, vault, transport


def enable(service):
    return service.update_settings({"enabled": True, "consent": True})


def login(service, type_id="copilot", code="auth-code", label=None, state=None):
    started = service.start_login(type_id, label=label)
    return service.poll_login(
        type_id,
        {"state": state or started["state"], "code": code},
    )


def test_settings_consent_and_types(tmp_path):
    service, _store, _vault, _transport = make_service(tmp_path)
    settings = service.get_settings()
    assert settings["enabled"] is False
    assert settings["consent"] is False
    assert settings["risk_notice"]
    assert len(settings["types"]) == len(ACCOUNT_TYPES) == 8
    assert {item["id"] for item in settings["types"]} == set(ACCOUNT_TYPES)
    assert settings["types"][0]["risk_notice"]

    with pytest.raises(AccountError):
        service.update_settings({"enabled": True})
    with pytest.raises(AccountError):
        service.update_settings({"consent": "yes"})
    with pytest.raises(AccountError):
        service.update_settings({"enabled": "yes", "consent": True})
    with pytest.raises(AccountError):
        service.update_settings({"unknown": True})
    with pytest.raises(AccountError):
        service.update_settings(["bad"])

    enabled = service.update_settings({"enabled": True, "consent": True})
    assert enabled["enabled"] is True
    assert enabled["consent"] is True

    disabled = service.update_settings({"consent": False})
    assert disabled["consent"] is False
    assert disabled["enabled"] is False

    consent_only = service.update_settings({"consent": True})
    assert consent_only["consent"] is True
    assert consent_only["enabled"] is False

    service.update_settings({"enabled": True, "consent": True})
    with pytest.raises(AccountError):
        service.start_login("nope")


def test_login_flow_pkce_vault_storage_and_errors(tmp_path):
    service, store, vault, transport = make_service(tmp_path)
    with pytest.raises(AccountError) as exc:
        service.start_login("copilot")
    assert str(exc.value) == "accounts_disabled"

    enable(service)
    started = service.start_login("copilot", label="Work")
    assert started["ok"] is True
    assert started["type"] == "copilot"
    assert started["state"] == started["login_id"]
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(started["authorize_url"]).query)
    assert started["authorize_url"].startswith("https://auth.example.com/authorize?")
    assert query["client_id"] == ["cid"]
    assert query["response_type"] == ["code"]
    assert query["redirect_uri"] == ["http://127.0.0.1:9876/callback"]
    assert query["scope"] == ["read:user"]
    assert query["state"] == [started["state"]]
    assert query["code_challenge_method"] == ["S256"]
    assert len(query["code_challenge"][0]) >= 40
    assert started["risk_notice"]
    assert started["expires_at"] == 1700010000.0 + 600

    # Wrong type / missing fields / error callback.
    with pytest.raises(AccountError) as exc:
        service.poll_login("codex", {"state": started["state"], "code": "auth-code"})
    assert str(exc.value) == "invalid_or_expired_state"
    with pytest.raises(AccountError) as exc:
        service.poll_login("copilot", {"state": started["state"]})
    assert str(exc.value) == "code is required"
    with pytest.raises(AccountError) as exc:
        service.poll_login("copilot", {"state": "nope", "code": "x"})
    assert str(exc.value) == "invalid_or_expired_state"
    with pytest.raises(AccountError) as exc:
        service.poll_login("copilot", {"state": started["state"], "error": "denied"})
    assert str(exc.value) == "oauth_error"

    # Bad token exchange keeps the pending login usable for a retry.
    transport.fail_codes.add("bad-code")
    failed_start = service.start_login("copilot")
    with pytest.raises(AccountError) as exc:
        service.poll_login(
            "copilot", {"state": failed_start["state"], "code": "bad-code"}
        )
    assert str(exc.value) == "oauth_http_400"
    result = service.poll_login(
        "copilot", {"state": failed_start["state"], "code": "auth-code"}
    )
    assert result["ok"] is True
    assert result["account"]["label"] == "octo"

    # Main labeled login.
    result = login(service, "copilot", code="auth-code", label="Work")
    account = result["account"]
    account_id = account["id"]
    assert account_id.startswith("acc-")
    assert account["account_type"] == "copilot"
    assert account["label"] == "Work"
    assert account["status"] == "active"
    assert account["has_refresh_token"] is True
    assert account["auto_query"] is True
    assert account["metadata"]["login"] == "octo"
    assert account["metadata"]["email"] == "octo@example.com"
    assert account["expires_at"] == 1700010000.0 + 3600
    assert "access-1" not in json.dumps(account)
    assert "refresh-1" not in json.dumps(account)

    token_call = next(
        call
        for call in transport.calls
        if call["url"] == "https://auth.example.com/token"
        and call["form"].get("code") == "auth-code"
        and call["form"].get("grant_type") == "authorization_code"
    )
    assert token_call["method"] == "POST"
    assert token_call["form"]["redirect_uri"] == "http://127.0.0.1:9876/callback"
    assert token_call["form"]["client_id"] == "cid"
    assert len(token_call["form"]["code_verifier"]) >= 43
    assert token_call["timeout"] == 12.0
    profile_call = next(call for call in transport.calls if "api.example.com/user" in call["url"])
    assert profile_call["headers"]["Authorization"] == "Bearer access-1"

    blob = json.loads(vault.get_secret(f"account/{account_id}"))
    assert blob["access_token"] == "access-1"
    assert blob["refresh_token"] == "refresh-1"
    assert blob["token_type"] == "Bearer"

    with store._lock:
        row = store._conn.execute(
            "SELECT metadata_json FROM accounts WHERE id=?", (account_id,)
        ).fetchone()
    assert "access-1" not in row["metadata_json"]
    assert "refresh-1" not in row["metadata_json"]

    # Pending login is consumed after success.
    with pytest.raises(AccountError) as exc:
        service.poll_login(
            "copilot", {"state": failed_start["state"], "code": "auth-code"}
        )
    assert str(exc.value) == "invalid_or_expired_state"

    # Expired pending login is rejected.
    service._pending["old-state"] = {
        "type": "copilot",
        "verifier": "v",
        "created_at": 1700010000.0 - 601,
        "label": "",
    }
    with pytest.raises(AccountError) as exc:
        service.poll_login("copilot", {"state": "old-state", "code": "auth-code"})
    assert str(exc.value) == "invalid_or_expired_state"


def test_account_crud_defaults_bindings_and_delete(tmp_path):
    service, _store, vault, _transport = make_service(tmp_path)
    enable(service)
    first = login(service, "copilot", label="First")["account"]
    second = login(service, "copilot", label="Second")["account"]
    codex = login(service, "codex", label="Codex One")["account"]
    assert first["is_default"] is True
    assert second["is_default"] is False
    assert codex["is_default"] is True

    listed = service.list_accounts()
    assert len(listed) == 3
    copilot_list = service.list_accounts("copilot")
    assert [item["id"] for item in copilot_list] == [first["id"], second["id"]]
    with pytest.raises(AccountError):
        service.list_accounts("nope")

    fetched = service.get_account(first["id"])
    assert fetched["label"] == "First"
    with pytest.raises(KeyError):
        service.get_account("missing-id")

    updated = service.update_account(first["id"], {"label": "Renamed", "auto_query": False})
    assert updated["label"] == "Renamed"
    assert updated["auto_query"] is False
    with pytest.raises(AccountError):
        service.update_account(first["id"], {"unknown": 1})
    with pytest.raises(AccountError):
        service.update_account(first["id"], {"label": 5})
    with pytest.raises(AccountError):
        service.update_account(first["id"], {"auto_query": "no"})
    with pytest.raises(KeyError):
        service.update_account("missing-id", {"label": "x"})

    switched = service.set_default(second["id"])
    assert switched["is_default"] is True
    assert service.get_account(first["id"])["is_default"] is False
    with pytest.raises(KeyError):
        service.set_default("missing-id")

    bound = service.bind_card(first["id"], "card-1")
    assert bound["bindings"] == [first["id"]]
    service.bind_card(first["id"], "card-1")
    service.bind_card(second["id"], "card-1")
    assert service.card_bindings("card-1") == sorted([first["id"], second["id"]])
    assert service.account_bindings(first["id"]) == ["card-1"]
    with pytest.raises(KeyError):
        service.bind_card("missing-id", "card-1")
    with pytest.raises(AccountError):
        service.bind_card(first["id"], "../bad")
    unbound = service.unbind_card(first["id"], "card-1")
    assert unbound["bindings"] == [second["id"]]
    with pytest.raises(AccountError):
        service.unbind_card(first["id"], "bad card")

    # Deleting the default promotes the remaining account of that type.
    deleted = service.delete_account(second["id"])
    assert deleted["ok"] is True
    assert vault.get_secret(f"account/{second['id']}") is None
    assert service.account_bindings(first["id"]) == []
    assert service.card_bindings("card-1") == []
    remaining = service.list_accounts("copilot")
    assert len(remaining) == 1
    assert remaining[0]["is_default"] is True
    with pytest.raises(KeyError):
        service.delete_account(second["id"])


def test_account_refresh_and_disabled_state(tmp_path):
    service, _store, vault, transport = make_service(tmp_path)
    enable(service)
    account = login(service, "copilot", code="auth-code", label="Refresh Me")["account"]
    account_id = account["id"]

    refreshed = service.refresh_account(account_id)
    assert refreshed["ok"] is True
    assert refreshed["refreshed"] is True
    assert refreshed["account"]["status"] == "active"
    assert refreshed["account"]["expires_at"] == 1700010000.0 + 7200
    assert refreshed["account"]["has_refresh_token"] is True
    blob = json.loads(vault.get_secret(f"account/{account_id}"))
    assert blob["access_token"] == "access-2"
    assert blob["refresh_token"] == "refresh-2"
    refresh_call = [c for c in transport.calls if c["form"].get("grant_type") == "refresh_token"][-1]
    assert refresh_call["form"]["refresh_token"] == "refresh-1"

    transport.fail_refresh = True
    with pytest.raises(AccountError) as exc:
        service.refresh_account(account_id)
    assert str(exc.value) == "oauth_http_400"
    expired = service.get_account(account_id)
    assert expired["status"] == "expired"
    assert json.loads(vault.get_secret(f"account/{account_id}"))["access_token"] == "access-2"

    transport.fail_refresh = False
    again = service.refresh_account(account_id)
    assert again["refreshed"] is True
    assert service.get_account(account_id)["status"] == "active"

    transport.no_refresh_codes.add("no-refresh-code")
    no_refresh_account = login(service, "copilot", code="no-refresh-code", label="No Refresh")["account"]
    with pytest.raises(AccountError) as exc:
        service.refresh_account(no_refresh_account["id"])
    assert str(exc.value) == "no_refresh_token"
    assert no_refresh_account["has_refresh_token"] is False
    with pytest.raises(KeyError):
        service.refresh_account("missing-id")

    service.update_settings({"consent": False})
    with pytest.raises(AccountError) as exc:
        service.refresh_account(account_id)
    assert str(exc.value) == "accounts_disabled"
    with pytest.raises(AccountError) as exc:
        service.start_login("copilot")
    assert str(exc.value) == "accounts_disabled"
