from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.quota import DEARSOFT_AI_SCRIPT, QuotaService, template_catalog  # noqa: E402


def test_dearsoft_ai_quota_template_catalog():
    catalog = template_catalog()
    template = next(item for item in catalog if item["id"] == "dearsoft_ai")
    assert template["name"] == "DearSoft AI"
    assert template["category"] == "balance"
    assert template["fields"] == ["base_url", "api_key"]
    assert "dearsoft-ai" in template["providers"]
    assert "ai.dearsoft.bd" in template["providers"]
    assert "{{baseUrl}}" in template["script"]
    assert "{{apiKey}}" in template["script"]
    assert "/usage" in template["script"]
    assert "Authorization" in template["script"]


def test_dearsoft_ai_script_request_url_and_extraction_when_node_available():
    if not shutil.which("node"):
        pytest.skip("node not available")
    service = QuotaService.__new__(QuotaService)
    variables = {
        "baseUrl": "https://ai.dearsoft.bd/api/v1",
        "apiKey": "sk-test",
        "accessToken": "sk-test",
        "userId": "",
    }
    request_result = service._node_runner("request", DEARSOFT_AI_SCRIPT, variables)
    assert request_result["ok"] is True
    request = request_result["request"]
    assert request["url"] == "https://ai.dearsoft.bd/api/v1/usage"
    assert request["method"] == "GET"
    assert request["headers"]["Authorization"] == "Bearer sk-test"
    assert request["headers"]["X-API-Key"] == "sk-test"

    for base_url in (
        "https://ai.dearsoft.bd/api",
        "https://ai.dearsoft.bd/api/v1/",
        "https://ai.dearsoft.bd",
        "https://api.dearsoft.bd/v1",
    ):
        case_vars = dict(variables, baseUrl=base_url)
        case_result = service._node_runner("request", DEARSOFT_AI_SCRIPT, case_vars)
        assert case_result["ok"] is True
        assert case_result["request"]["url"] == "https://ai.dearsoft.bd/api/v1/usage"

    extract_result = service._node_runner(
        "extract",
        DEARSOFT_AI_SCRIPT,
        variables,
        {
            "data": {
                "plan_name": "Pro",
                "remaining": 12.5,
                "total": 20,
                "used": 7.5,
                "unit": "USD",
            }
        },
    )
    assert extract_result["ok"] is True
    extracted = extract_result["result"]
    assert extracted["isValid"] is True
    assert extracted["planName"] == "Pro"
    assert extracted["remaining"] == 12.5
    assert extracted["total"] == 20
    assert extracted["used"] == 7.5
    assert extracted["unit"] == "USD"

    auth_error = service._node_runner(
        "extract",
        DEARSOFT_AI_SCRIPT,
        variables,
        {"detail": {"code": "api_auth_required", "message": "A valid tenant API key is required."}},
    )
    assert auth_error["ok"] is True
    assert auth_error["result"]["isValid"] is False
    assert "tenant API key" in auth_error["result"]["invalidMessage"]
