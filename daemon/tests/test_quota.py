from __future__ import annotations

import json
import math
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.quota import (  # noqa: E402
    GENERAL_SCRIPT,
    QUOTA_TEMPLATES,
    QuotaError,
    QuotaService,
    normalize_extractor_result,
    template_catalog,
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


def make_runner():
    calls = []

    def runner(phase, script, variables, response=None):
        calls.append(
            {
                "phase": phase,
                "script": script,
                "variables": dict(variables),
                "response": response,
            }
        )
        if phase == "request":
            if "REQUEST_ERROR" in script:
                return {"ok": False, "error": "script_error"}
            if "BAD_URL" in script:
                return {
                    "ok": True,
                    "request": {"url": "file:///etc/passwd", "method": "GET", "headers": {}},
                }
            return {
                "ok": True,
                "request": {
                    "url": variables["baseUrl"] + "/user/balance",
                    "method": "GET",
                    "headers": {"Authorization": "Bearer " + variables["apiKey"]},
                    "body": None,
                },
            }
        if "INVALID" in script:
            return {
                "ok": True,
                "result": {"isValid": False, "invalidMessage": "bad key"},
            }
        if "MULTI" in script:
            return {
                "ok": True,
                "result": {
                    "plans": [
                        {"planName": "Plan A", "remaining": 5, "unit": "USD"},
                        {"planName": "Plan B", "remaining": 10, "unit": "USD"},
                    ]
                },
            }
        return {
            "ok": True,
            "result": {
                "isValid": True,
                "planName": "Pro",
                "remaining": 12.5,
                "total": 20,
                "used": 7.5,
                "unit": "USD",
                "extra": "ok",
            },
        }

    return runner, calls


def make_requester():
    calls = []

    def requester(request, timeout):
        calls.append({"request": dict(request), "timeout": timeout})
        if "fail" in request["url"]:
            raise QuotaError("request_failed: boom")
        if "500" in request["url"]:
            return 500, {}, b'{"error":"upstream"}'
        return (
            200,
            {"Content-Type": "application/json"},
            json.dumps({"balance": 12.5, "is_active": True}).encode("utf-8"),
        )

    return requester, calls


def make_service(tmp_path, *, vault=True, runner=None, requester=None):
    store = Store(tmp_path / "db.sqlite")
    memory_vault = MemoryVault() if vault else None
    service = QuotaService(
        store,
        vault=memory_vault,
        clock=lambda: 1700010000.0,
        runner=runner,
        requester=requester,
    )
    return service, store, memory_vault


def test_templates_catalog_and_result_normalization():
    catalog = template_catalog()
    assert len(QUOTA_TEMPLATES) >= 16
    ids = {item["id"] for item in catalog}
    assert {
        "custom",
        "general",
        "newapi",
        "sub2api",
        "official_subscription",
        "kimi_plan",
        "deepseek_balance",
        "openrouter_balance",
        "api88_balance",
    }.issubset(ids)
    categories = {item["category"] for item in catalog}
    assert {"custom", "official_subscription", "token_plan", "balance"}.issubset(categories)
    general = next(item for item in catalog if item["id"] == "general")
    assert "{{apiKey}}" in general["script"]
    assert general["fields"] == ["base_url", "api_key"]
    # catalog returns copies
    general["fields"].append("mutated")
    assert template_catalog()[1]["fields"] == ["base_url", "api_key"]

    result = normalize_extractor_result(
        {
            "isValid": True,
            "planName": "Pro",
            "remaining": "12.5",
            "total": 20,
            "used": 7.5,
            "unit": "USD",
            "extra": "hi",
        }
    )
    assert result["valid"] is True
    assert result["plans"][0] == {
        "plan_name": "Pro",
        "remaining": 12.5,
        "unit": "USD",
        "total": 20.0,
        "used": 7.5,
        "extra": "hi",
    }
    assert result["primary"]["remaining"] == 12.5

    invalid = normalize_extractor_result(
        {"isValid": False, "invalidMessage": "expired", "remaining": 5}
    )
    assert invalid["valid"] is False
    assert invalid["invalid_message"] == "expired"
    assert invalid["plans"] == []
    assert invalid["primary"] is None

    multi = normalize_extractor_result(
        [{"planName": "A", "remaining": 1}, {"planName": "B", "remaining": 2}]
    )
    assert [plan["plan_name"] for plan in multi["plans"]] == ["A", "B"]
    nested = normalize_extractor_result(
        {"plans": [{"planName": "X", "remaining": float("nan")}, {"planName": "Y", "remaining": 3}]}
    )
    assert nested["plans"][0]["remaining"] is None
    assert nested["plans"][1]["remaining"] == 3.0
    assert normalize_extractor_result(None)["plans"] == []
    assert normalize_extractor_result({"remaining": True})["plans"][0]["remaining"] is None


def test_config_crud_secret_vault_and_validation(tmp_path):
    runner, _runner_calls = make_runner()
    requester, _requester_calls = make_requester()
    service, _store, vault = make_service(
        tmp_path, runner=runner, requester=requester
    )
    initial = service.get_config("card-1")
    assert initial["enabled"] is False
    assert initial["template"] == "custom"
    assert initial["params"]["has_api_key"] is False
    assert initial["timeout_s"] == 10

    updated = service.update_config(
        "card-1",
        {
            "enabled": True,
            "template": "general",
            "script": GENERAL_SCRIPT,
            "params": {
                "base_url": "https://api.example.com/",
                "api_key": "secret-key",
                "user_id": "u1",
                "headers": {"X-Test": "1"},
            },
            "auto_interval_min": 15,
            "timeout_s": 20,
        },
    )
    assert updated["enabled"] is True
    assert updated["template"] == "general"
    assert updated["script"] == GENERAL_SCRIPT
    assert updated["params"] == {
        "base_url": "https://api.example.com",
        "user_id": "u1",
        "headers": {"X-Test": "1"},
        "has_api_key": True,
        "has_access_token": False,
    }
    assert updated["auto_interval_min"] == 15
    assert updated["timeout_s"] == 20
    assert vault.get_secret("quota/card-1/api_key") == "secret-key"
    assert "secret-key" not in json.dumps(updated)

    raw = service._load_raw("card-1")
    assert "secret-key" not in (raw["params_json"] or "")
    assert "api_key" not in (raw["params_json"] or "")

    # Blank/omitted secret preserves the vault value; access token can be set.
    service.update_config("card-1", {"params": {"api_key": "", "access_token": "tok"}})
    assert vault.get_secret("quota/card-1/api_key") == "secret-key"
    assert vault.get_secret("quota/card-1/access_token") == "tok"
    assert service.get_config("card-1")["params"]["has_access_token"] is True

    service.update_config("card-1", {"timeout_s": 30})
    after = service.get_config("card-1")
    assert after["timeout_s"] == 30
    assert after["enabled"] is True
    assert after["params"]["base_url"] == "https://api.example.com"
    assert len(service.list_configs()) == 1

    for bad in (
        "not-a-dict",
        {},
        {"unknown": True},
        {"template": "nope"},
        {"enabled": "yes"},
        {"auto_interval_min": -1},
        {"auto_interval_min": 1441},
        {"auto_interval_min": True},
        {"timeout_s": 0},
        {"timeout_s": 121},
        {"script": 5},
        {"script": "x" * 100001},
        {"params": "bad"},
        {"params": {"nope": 1}},
        {"params": {"base_url": "ftp://x"}},
        {"params": {"user_id": "u" * 201}},
        {"params": {"headers": {"X": 1}}},
        {"params": {"api_key": 5}},
    ):
        with pytest.raises(QuotaError):
            service.update_config("card-1", bad)
    with pytest.raises(QuotaError):
        service.get_config("../bad")
    with pytest.raises(QuotaError):
        service.update_config("card-1", [])
    with pytest.raises(QuotaError):
        service.get_config("bad$card")

    no_vault, _store2, _vault2 = make_service(tmp_path / "novault", vault=False)
    with pytest.raises(QuotaError):
        no_vault.update_config("card-1", {"params": {"api_key": "x"}})

    deleted = service.delete_config("card-1")
    assert deleted["ok"] is True
    assert service.get_config("card-1")["enabled"] is False
    assert vault.get_secret("quota/card-1/api_key") is None
    assert vault.get_secret("quota/card-1/access_token") is None
    assert service.list_configs() == []


def test_execute_test_refresh_overrides_and_errors(tmp_path):
    runner, runner_calls = make_runner()
    requester, requester_calls = make_requester()
    service, _store, _vault = make_service(
        tmp_path, runner=runner, requester=requester
    )
    service.update_config(
        "card-1",
        {
            "enabled": True,
            "template": "general",
            "script": "ok-script",
            "params": {"base_url": "https://api.example.com", "api_key": "k"},
            "timeout_s": 15,
        },
    )
    result = service.test_config("card-1")
    assert result["ok"] is True
    assert result["valid"] is True
    assert result["plans"][0]["remaining"] == 12.5
    assert result["primary"]["plan_name"] == "Pro"
    assert result["http_status"] == 200
    assert runner_calls[0]["phase"] == "request"
    assert runner_calls[0]["variables"] == {
        "apiKey": "k",
        "baseUrl": "https://api.example.com",
        "accessToken": "k",
        "userId": "",
    }
    assert runner_calls[1]["phase"] == "extract"
    assert runner_calls[1]["response"]["balance"] == 12.5
    assert requester_calls[0]["timeout"] == 15
    assert requester_calls[0]["request"]["url"] == "https://api.example.com/user/balance"
    assert requester_calls[0]["request"]["headers"]["Authorization"] == "Bearer k"

    service.update_config("card-1", {"script": "INVALID"})
    invalid = service.test_config("card-1")
    assert invalid["ok"] is True
    assert invalid["valid"] is False
    assert invalid["invalid_message"] == "bad key"
    assert invalid["plans"] == []

    service.update_config("card-1", {"script": "MULTI"})
    multi = service.test_config("card-1")
    assert [plan["plan_name"] for plan in multi["plans"]] == ["Plan A", "Plan B"]

    # Overrides apply transiently without saving.
    override = service.test_config(
        "card-1",
        {
            "script": "MULTI",
            "params": {
                "base_url": "https://override.example.com",
                "api_key": "ov",
                "user_id": "user-9",
            },
        },
    )
    assert override["ok"] is True
    last_request = runner_calls[-2]
    assert last_request["variables"]["baseUrl"] == "https://override.example.com"
    assert last_request["variables"]["apiKey"] == "ov"
    assert last_request["variables"]["userId"] == "user-9"
    assert service.get_config("card-1")["script"] == "MULTI"
    assert service.get_config("card-1")["params"]["base_url"] == "https://api.example.com"

    service.update_config("card-1", {"script": "REQUEST_ERROR"})
    failed_script = service.test_config("card-1")
    assert failed_script["ok"] is False
    assert failed_script["error"] == "script_error"

    service.update_config("card-1", {"script": "BAD_URL"})
    bad_url = service.test_config("card-1")
    assert bad_url["ok"] is False
    assert bad_url["error"] == "invalid_request_url"

    service.update_config(
        "card-1",
        {"script": "ok", "params": {"base_url": "https://fail.example.com"}},
    )
    req_fail = service.test_config("card-1")
    assert req_fail["ok"] is False
    assert req_fail["error"].startswith("request_failed")

    service.update_config(
        "card-1",
        {"script": "ok", "params": {"base_url": "https://500.example.com"}},
    )
    http_fail = service.test_config("card-1")
    assert http_fail["ok"] is False
    assert http_fail["error"] == "http_500"

    service.update_config(
        "card-1",
        {"script": "ok", "params": {"base_url": "https://api.example.com"}},
    )
    refreshed = service.refresh_config("card-1")
    assert refreshed["ok"] is True
    assert refreshed["result"]["ok"] is True
    assert refreshed["config"]["last_result"]["primary"]["remaining"] == 12.5
    assert refreshed["config"]["last_checked_at"] == 1700010000.0

    service.update_config("card-disabled", {"enabled": False, "script": "ok"})
    with pytest.raises(QuotaError):
        service.refresh_config("card-disabled")
    with pytest.raises(QuotaError):
        service.refresh_config("never-configured")

    # Empty script is rejected at execution time.
    service.update_config("card-empty", {"enabled": True, "script": ""})
    empty = service.test_config("card-empty")
    assert empty["ok"] is False
    assert empty["error"] == "script_required"


def test_real_node_script_sandbox(tmp_path):
    if shutil.which("node") is None:
        pytest.skip("node not available")
    requester, _calls = make_requester()
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    service = QuotaService(
        store,
        vault=vault,
        clock=lambda: 1700010000.0,
        requester=requester,
    )
    service.update_config(
        "card-node",
        {
            "enabled": True,
            "template": "general",
            "script": GENERAL_SCRIPT,
            "params": {"base_url": "https://api.example.com", "api_key": "k1"},
        },
    )
    result = service.test_config("card-node")
    assert result["ok"] is True
    assert result["valid"] is True
    assert result["plans"][0]["remaining"] == 12.5
    assert result["plans"][0]["unit"] == "USD"

    # Syntax errors are reported, not crashed.
    service.update_config("card-node", {"script": "({ broken"})
    broken = service.test_config("card-node")
    assert broken["ok"] is False
    assert broken["error"] == "script_error"
