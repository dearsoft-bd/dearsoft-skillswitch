from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.icons import BUILTIN_ICONS  # noqa: E402
from dearsoft_skillsd.presets import (  # noqa: E402
    build_card_payload,
    get_preset,
    query_presets,
)


def test_dearsoft_ai_is_second_after_claude_official():
    response = query_presets("claude")
    names = [row["name"] for row in response["rows"]]
    assert names[0] == "Claude Official"
    assert names[1] == "DearSoft AI"
    row = response["rows"][1]
    assert row["group"] == "vendor"
    version = row["versions"][0]
    assert version["icon"] == "dearsoft-ai"
    assert version["base_url"] == "https://ai.dearsoft.bd/api"
    assert version["domain"] == "ai.dearsoft.bd"
    assert version["needs_routing"] is False


def test_dearsoft_ai_preset_payload_codex_and_search():
    preset = get_preset("claude", "dearsoft-ai")
    assert preset.upstream_format == "anthropic_messages"
    assert preset.icon == "dearsoft-ai"

    codex = get_preset("codex", "dearsoft-ai")
    assert codex.upstream_format == "openai_responses"
    assert codex.base_url == "https://ai.dearsoft.bd/api/v1"
    assert codex.needs_routing is False

    payload = build_card_payload("claude", "dearsoft-ai", api_key="sk-ds-test")
    assert payload["name"] == "DearSoft AI"
    assert payload["icon"] == "dearsoft-ai"
    assert payload["base_url"] == "https://ai.dearsoft.bd/api"
    assert payload["api_key"] == "sk-ds-test"
    assert "sk-ds-test" not in json.dumps(payload["preset_snapshot"])

    found = query_presets("claude", query="dearsoft")
    assert any(row["name"] == "DearSoft AI" for row in found["rows"])
    vendor = query_presets("claude", category="vendor")
    assert vendor["rows"][0]["name"] == "DearSoft AI"
    assert "dearsoft-ai" in BUILTIN_ICONS
