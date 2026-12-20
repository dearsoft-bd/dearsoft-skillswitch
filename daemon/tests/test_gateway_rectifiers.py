from __future__ import annotations

import copy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.gateway.rectifiers import (  # noqa: E402
    RectifierChain,
    is_thinking_error,
)


def base_canonical():
    return {
        "model": "claude-sonnet-4-5",
        "max_tokens": 1000,
        "system": [
            {"type": "text", "text": "system prompt"},
            {"type": "text", "text": "   "},
        ],
        "tools": [{"name": "lookup", "input_schema": {"type": "object"}}],
        "messages": [
            {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "text": "unsigned", "signature": ""},
                    {
                        "type": "thinking",
                        "text": "signed",
                        "signature": "sig-123",
                    },
                    {"type": "text", "text": "answer"},
                ],
            },
            {"role": "user", "content": [{"type": "text", "text": "hello"}]},
        ],
        "extra": {
            "thinking": {"type": "enabled", "budget_tokens": 5000},
            "previous_response_id": "resp_123",
            "store": True,
            "keep": "yes",
        },
    }


def test_thinking_opaque_and_cache_rectifiers():
    original = base_canonical()
    snapshot = copy.deepcopy(original)
    chain = RectifierChain(
        {
            "rectifiers": {
                "thinking_budget": 2000,
                "cache_injector": True,
                "cache_ttl": "1h",
            }
        }
    )
    out = chain.apply_request(
        original,
        {
            "client_format": "openai_chat",
            "upstream_format": "anthropic_messages",
        },
    )
    assert original == snapshot

    assistant_blocks = out["messages"][0]["content"]
    thinking_blocks = [b for b in assistant_blocks if b["type"] == "thinking"]
    assert [b["text"] for b in thinking_blocks] == ["signed"]

    assert out["extra"]["thinking"]["budget_tokens"] == 2000
    assert out["max_tokens"] == 3024
    assert "previous_response_id" not in out["extra"]
    assert "store" not in out["extra"]
    assert out["extra"]["keep"] == "yes"

    assert out["system"][-1]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    assert out["tools"][-1]["cache_control"] == {"type": "ephemeral", "ttl": "1h"}
    user_block = out["messages"][-1]["content"][-1]
    assert user_block["cache_control"] == {"type": "ephemeral", "ttl": "1h"}


def test_opaque_state_kept_for_same_format():
    canonical = base_canonical()
    chain = RectifierChain({"rectifiers": {"opaque_state": True}})
    out = chain.apply_request(
        canonical,
        {
            "client_format": "openai_responses",
            "upstream_format": "openai_responses",
        },
    )
    assert out["extra"]["previous_response_id"] == "resp_123"
    assert out["extra"]["store"] is True


def test_media_sanitizer_and_classifier_guard():
    canonical = {
        "system": [{"type": "text", "text": ""}, {"type": "text", "text": "sys"}],
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "data": ""}},
                    {
                        "type": "image",
                        "source": {"type": "base64", "data": "QUJD"},
                    },
                    {
                        "type": "image",
                        "source": {"type": "base64", "data": "A" * 100},
                    },
                    {"type": "image", "source": {"type": "url", "url": "https://x/y.png"}},
                    {"type": "image", "source": {"type": "url", "url": "ftp://x/y.png"}},
                    {"type": "text", "text": "   "},
                    {"type": "text", "text": "caption"},
                ],
            },
            {"role": "assistant", "content": [{"type": "text", "text": ""}]},
        ],
    }
    chain = RectifierChain(
        {"rectifiers": {"max_image_bytes": 10, "cache_injector": False}}
    )
    out = chain.apply_request(
        canonical,
        {"client_format": "openai_chat", "upstream_format": "anthropic_messages"},
    )
    assert out["system"] == [{"type": "text", "text": "sys"}]
    assert len(out["messages"]) == 1
    blocks = out["messages"][0]["content"]
    assert [b["type"] for b in blocks] == ["image", "image", "text"]
    assert blocks[0]["source"]["data"] == "QUJD"
    assert blocks[1]["source"]["url"] == "https://x/y.png"
    assert blocks[2]["text"] == "caption"

    stripping = RectifierChain({"rectifiers": {"strip_images": True}})
    stripped = stripping.apply_request(
        canonical.copy(),
        {"client_format": "openai_chat", "upstream_format": "openai_chat"},
    )
    assert all(
        b["type"] != "image"
        for msg in stripped["messages"]
        for b in msg["content"]
    )


def test_adaptive_thinking_retry_helpers():
    chain = RectifierChain({"rectifiers": {"adaptive_thinking_retry": True}})
    assert chain.adaptive_thinking_enabled is True
    assert is_thinking_error(400, "budget_tokens must be less than max_tokens")
    assert is_thinking_error(422, "invalid thinking signature")
    assert not is_thinking_error(500, "thinking error")
    assert not is_thinking_error(400, "invalid model")

    canonical = base_canonical()
    retried = chain.retry_request(canonical, "thinking error")
    assert retried is not None
    assert "thinking" not in retried["extra"]
    assert all(
        block["type"] != "thinking"
        for msg in retried["messages"]
        for block in msg["content"]
    )
    assert chain.retry_request({"messages": [{"role": "user", "content": "hi"}]}, "") is None
    disabled = RectifierChain({"rectifiers": {"adaptive_thinking_retry": False}})
    assert disabled.adaptive_thinking_enabled is False
