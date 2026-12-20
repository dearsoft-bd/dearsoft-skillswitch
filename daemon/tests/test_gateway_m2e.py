from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore  # noqa: E402
from dearsoft_skillsd.gateway.pipeline import (  # noqa: E402
    CircuitBreaker,
    GatewayPipeline,
    RoutingConfigStore,
    UpstreamResponse,
    UsageEventStore,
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


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = start
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class FakeTransport:
    def __init__(self, responses=None):
        self.responses = list(responses or [])
        self.calls = []

    def open(
        self,
        method,
        url,
        headers,
        body,
        *,
        timeout=60.0,
        first_byte_timeout=None,
        idle_timeout=None,
        stream=False,
    ):
        call = {
            "method": method,
            "url": url,
            "headers": dict(headers),
            "body": json.loads(body.decode("utf-8")) if body else None,
            "stream": stream,
        }
        self.calls.append(call)
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def make_env(tmp_path, transport):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    cards = AppProviderStore(store, vault=vault)
    routes = RoutingConfigStore(store, cards=cards)
    usage = UsageEventStore(store)
    clock = FakeClock()
    breaker = CircuitBreaker(clock=clock)
    pipeline = GatewayPipeline(
        cards,
        transport=transport,
        routes=routes,
        breaker=breaker,
        usage=usage,
        clock=clock,
        sleep=clock.sleep,
    )
    return store, vault, cards, routes, usage, pipeline


def json_response(payload, status=200):
    return UpstreamResponse(
        status,
        {"content-type": "application/json"},
        body=json.dumps(payload).encode("utf-8"),
    )


def anthropic_message(text="ok", model="claude-sonnet-4-5"):
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "content": [{"type": "text", "text": text}],
        "model": model,
        "stop_reason": "end_turn",
        "usage": {"input_tokens": 2, "output_tokens": 1},
    }


def test_pipeline_applies_rectifiers_and_adaptive_thinking_retry(tmp_path):
    transport = FakeTransport(
        responses=[
            json_response(
                {
                    "type": "error",
                    "error": {
                        "type": "invalid_request_error",
                        "message": "thinking budget_tokens must be less than max_tokens",
                    },
                },
                status=400,
            ),
            json_response(anthropic_message("rectified")),
        ]
    )
    store, vault, cards, routes, usage, pipeline = make_env(tmp_path, transport)
    card = cards.create_card(
        "claude",
        {
            "name": "Adaptive",
            "base_url": "http://127.0.0.1:9301",
            "api_key": "sk-upstream",
            "default_model": "claude-sonnet-4-5",
            "upstream_format": "anthropic_messages",
            "settings": {
                "rectifiers": {
                    "thinking_budget": 1000,
                    "adaptive_thinking_retry": True,
                }
            },
        },
    )
    routes.update_state(
        "claude",
        {
            "mode": "direct",
            "active_card_id": card["id"],
            "direct_card_id": card["id"],
        },
    )
    result = pipeline.handle(
        "/v1/chat/completions",
        {
            "model": "claude-sonnet-4-5",
            "max_tokens": 64,
            "messages": [{"role": "user", "content": "hello"}],
        },
        {},
        app_id="claude",
    )
    assert result.status == 200
    assert result.body_json()["choices"][0]["message"]["content"] == "rectified"
    assert len(transport.calls) == 2
    first_body = transport.calls[0]["body"]
    assert first_body["thinking"] == {"type": "enabled", "budget_tokens": 1000}
    assert first_body["max_tokens"] == 2024
    second_body = transport.calls[1]["body"]
    assert "thinking" not in second_body
    events = usage.list_recent(app_id="claude")
    assert len(events) == 1
    attempts = events[0]["details"]["attempts"]
    assert len(attempts) == 1
    assert attempts[0]["adaptive_retry"] == "thinking"
    assert attempts[0]["status"] == 400


def test_pipeline_aggregation_model_mapping_alias_to_prefixed_model(tmp_path):
    transport = FakeTransport(
        responses=[json_response(anthropic_message("mapped", model="claude-alt"))]
    )
    store, vault, cards, routes, usage, pipeline = make_env(tmp_path, transport)
    c1 = cards.create_card(
        "claude",
        {
            "name": "Primary",
            "base_url": "http://127.0.0.1:9302",
            "api_key": "sk-1",
            "default_model": "claude-primary",
            "upstream_format": "anthropic_messages",
        },
    )["id"]
    c2 = cards.create_card(
        "claude",
        {
            "name": "Alternative",
            "base_url": "http://127.0.0.1:9303",
            "api_key": "sk-2",
            "default_model": "claude-alt",
            "upstream_format": "anthropic_messages",
        },
    )["id"]
    routes.update_state(
        "claude",
        {"mode": "aggregation", "active_card_id": c1, "direct_card_id": c1},
    )
    routes.update_settings(
        "claude",
        {
            "aggregation_roster": [c1, c2],
            "default_card_id": c1,
            "model_mapping": {
                "claude-alias": f"dearsoft/{c2}/claude-alt",
            },
        },
    )
    result = pipeline.handle(
        "/v1/messages",
        {
            "model": "claude-alias",
            "max_tokens": 32,
            "messages": [{"role": "user", "content": "hello"}],
        },
        {},
        app_id="claude",
    )
    assert result.status == 200
    assert result.card_id == c2
    payload = result.body_json()
    assert payload["model"] == "claude-alias"
    assert payload["content"] == [{"type": "text", "text": "mapped"}]
    call = transport.calls[0]
    assert call["url"] == "http://127.0.0.1:9303/v1/messages"
    assert call["body"]["model"] == "claude-alt"
    assert call["headers"]["x-api-key"] == "sk-2"
    event = usage.list_recent(app_id="claude")[0]
    assert event["requested_model"] == "claude-alias"
    assert event["model"] == "claude-alt"
    assert event["card_id"] == c2


def test_route_model_mapping_validation(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    cards = AppProviderStore(store, vault=vault)
    routes = RoutingConfigStore(store, cards=cards)
    updated = routes.update_settings(
        "claude", {"model_mapping": {"alias": "dearsoft/card/model"}}
    )
    assert updated["model_mapping"] == {"alias": "dearsoft/card/model"}
    with pytest.raises(ValueError):
        routes.update_settings("claude", {"model_mapping": ["not-a-dict"]})
    with pytest.raises(ValueError):
        routes.update_settings("claude", {"model_mapping": {"": "x"}})
    with pytest.raises(ValueError):
        routes.update_settings("claude", {"model_mapping": {"a": ""}})
