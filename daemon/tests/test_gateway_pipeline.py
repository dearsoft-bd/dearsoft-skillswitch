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
    DEFAULT_ROUTE_SETTINGS,
    GatewayPipeline,
    RoutingConfigStore,
    TransportError,
    UpstreamResponse,
    UsageEventStore,
)
from dearsoft_skillsd.gateway.stream import SSEBuffer  # noqa: E402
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
    def __init__(self, responses=None, handler=None):
        self.responses = list(responses or [])
        self.handler = handler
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
            "raw_body": body,
            "body": json.loads(body.decode("utf-8")) if body else None,
            "timeout": timeout,
            "first_byte_timeout": first_byte_timeout,
            "idle_timeout": idle_timeout,
            "stream": stream,
        }
        self.calls.append(call)
        if self.handler is not None:
            result = self.handler(call, len(self.calls))
        else:
            result = self.responses.pop(0)
            if callable(result):
                result = result(call)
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
    return store, vault, cards, routes, usage, clock, breaker, pipeline


def add_card(
    cards,
    app_id,
    name,
    *,
    base_url="http://127.0.0.1:9999/v1",
    upstream_format="openai_chat",
    api_key="sk-secret",
    default_model=None,
    models=None,
    stream_mode="inherit",
    full_url=False,
):
    data = {
        "name": name,
        "upstream_format": upstream_format,
        "base_url": base_url,
        "api_key": api_key,
        "category": "custom",
    }
    if default_model:
        data["default_model"] = default_model
    if models:
        data["settings"] = {"models": list(models)}
    if stream_mode != "inherit":
        data["upstream_stream_mode"] = stream_mode
    if full_url:
        data["full_url"] = True
    return cards.create_card(app_id, data)


def json_response(payload, status=200):
    return UpstreamResponse(
        status,
        {"content-type": "application/json"},
        body=json.dumps(payload).encode("utf-8"),
    )


def sse(response_format, payload):
    return f"data: {json.dumps(payload, separators=(',', ':'))}\n\n".encode("utf-8")


def parse_frames(text):
    buffer = SSEBuffer()
    frames = []
    for name, data in buffer.feed(text) + buffer.flush():
        if data.strip() == "[DONE]":
            frames.append((name, "[DONE]"))
        else:
            frames.append((name, json.loads(data)))
    return frames


def test_circuit_breaker_transitions_and_snapshot():
    clock = FakeClock()
    breaker = CircuitBreaker(clock=clock)
    settings = {
        "failure_threshold": 2,
        "cooldown_seconds": 30,
        "half_open_max_calls": 1,
    }
    assert breaker.allow("claude:c1", settings) is True
    breaker.record_failure("claude:c1", settings, "first")
    assert breaker.state("claude:c1")["state"] == "closed"
    breaker.record_failure("claude:c1", settings, "second")
    state = breaker.state("claude:c1")
    assert state["state"] == "open"
    assert state["failures"] == 2
    assert state["cooldown_remaining"] == 30
    assert breaker.allow("claude:c1", settings) is False

    clock.now += 30
    assert breaker.allow("claude:c1", settings) is True
    assert breaker.state("claude:c1")["state"] == "half_open"
    assert breaker.allow("claude:c1", settings) is False
    breaker.record_failure("claude:c1", settings, "half-open failed")
    assert breaker.state("claude:c1")["state"] == "open"
    assert breaker.allow("claude:c1", settings) is False

    clock.now += 31
    assert breaker.allow("claude:c1", settings) is True
    breaker.record_success("claude:c1")
    state = breaker.state("claude:c1")
    assert state["state"] == "closed"
    assert state["failures"] == 0
    assert breaker.allow("claude:c1", settings) is True

    snapshot = breaker.snapshot()
    restored = CircuitBreaker(clock=clock)
    restored.restore(snapshot)
    assert restored.state("claude:c1")["state"] == "closed"


def test_routing_config_store_settings_queue_and_state(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    cards = AppProviderStore(store, vault=vault)
    routes = RoutingConfigStore(store, cards=cards)
    c1 = add_card(cards, "claude", "One")["id"]
    c2 = add_card(cards, "claude", "Two")["id"]
    other = add_card(cards, "codex", "Other")["id"]

    defaults = routes.get_settings("claude")
    assert defaults["max_retries"] == DEFAULT_ROUTE_SETTINGS["max_retries"]
    assert defaults["timeout_ms"] == 60000

    updated = routes.update_settings(
        "claude",
        {
            "max_retries": 3,
            "timeout_ms": 5000,
            "retry_backoff_ms": 0,
            "retry_statuses": [500, 429, 500],
            "cooldown_seconds": 15,
        },
    )
    assert updated["max_retries"] == 3
    assert updated["timeout_ms"] == 5000
    assert updated["retry_statuses"] == [500, 429]
    assert routes.get_settings("claude")["cooldown_seconds"] == 15

    with pytest.raises(ValueError):
        routes.update_settings("claude", {"timeout_ms": 10})
    with pytest.raises(ValueError):
        routes.update_settings("claude", {"retry_statuses": [399]})
    with pytest.raises(ValueError):
        routes.update_settings("claude", {"unknown_key": 1})
    with pytest.raises(ValueError):
        routes.update_settings("claude", {"aggregation_roster": [other]})

    routes.update_state(
        "claude",
        {
            "mode": "direct",
            "active_card_id": c1,
            "direct_card_id": c1,
            "failover_enabled": False,
        },
    )
    state = cards.get_state("claude")
    assert state["mode"] == "direct"
    assert state["active_card_id"] == c1
    assert state["failover_enabled"] is False

    with pytest.raises(ValueError):
        routes.set_failover_queue("claude", [c1, other])
    assert routes.set_failover_queue("claude", [c1, c2]) == [c1, c2]
    assert routes.get_failover_queue("claude") == [c1, c2]

    routes.update_state(
        "claude",
        {
            "mode": "routing",
            "active_card_id": c2,
            "failover_enabled": True,
        },
    )
    assert routes.resolve_candidates("claude") == [c2, c1]
    routes.update_state("claude", {"failover_enabled": False})
    assert routes.resolve_candidates("claude") == [c2]


def test_non_streaming_anthropic_client_to_openai_chat_upstream(tmp_path):
    transport = FakeTransport()
    store, vault, cards, routes, usage, clock, breaker, pipeline = make_env(
        tmp_path, transport
    )
    card = add_card(
        cards,
        "claude",
        "OpenAI Card",
        upstream_format="openai_chat",
        default_model="gpt-4o-mini",
        models=["gpt-4o-mini", "gpt-4o"],
        api_key="sk-upstream",
    )
    routes.update_state(
        "claude",
        {
            "mode": "direct",
            "active_card_id": card["id"],
            "direct_card_id": card["id"],
        },
    )
    transport.responses.append(
        json_response(
            {
                "id": "chatcmpl_1",
                "object": "chat.completion",
                "created": 10,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "Hi!"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
            }
        )
    )
    body = {
        "model": "claude-sonnet-4-5",
        "max_tokens": 64,
        "messages": [{"role": "user", "content": "hello"}],
    }
    result = pipeline.handle(
        "/v1/messages",
        body,
        {"Authorization": "Bearer gw-token", "Anthropic-Beta": "beta-x"},
        app_id="claude",
    )
    assert result.status == 200
    assert result.headers["Content-Type"] == "application/json"
    assert result.card_id == card["id"]
    assert result.request_id.startswith("gw-")
    payload = result.body_json()
    assert payload["type"] == "message"
    assert payload["role"] == "assistant"
    assert payload["model"] == "claude-sonnet-4-5"
    assert payload["content"] == [{"type": "text", "text": "Hi!"}]
    assert payload["stop_reason"] == "end_turn"
    assert payload["usage"] == {"input_tokens": 10, "output_tokens": 4}

    assert len(transport.calls) == 1
    call = transport.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "http://127.0.0.1:9999/v1/chat/completions"
    assert call["headers"]["Authorization"] == "Bearer sk-upstream"
    assert call["headers"]["anthropic-beta"] == "beta-x"
    assert call["headers"]["Content-Type"] == "application/json"
    assert call["body"]["model"] == "gpt-4o-mini"
    assert call["body"]["messages"] == [{"role": "user", "content": "hello"}]
    assert call["body"]["max_tokens"] == 64
    assert call["stream"] is False
    assert call["timeout"] == 60.0
    assert call["first_byte_timeout"] == 15.0
    assert call["idle_timeout"] == 30.0

    events = usage.list_recent(app_id="claude")
    assert len(events) == 1
    event = events[0]
    assert event["card_id"] == card["id"]
    assert event["provider_label"] == "OpenAI Card"
    assert event["model"] == "gpt-4o-mini"
    assert event["requested_model"] == "claude-sonnet-4-5"
    assert event["input_tokens"] == 10
    assert event["output_tokens"] == 4
    assert event["status_code"] == 200
    assert event["source"] == "gateway"
    assert event["details"]["client_format"] == "anthropic_messages"
    assert event["details"]["upstream_format"] == "openai_chat"
    assert event["details"]["stream"] is False
    assert event["details"]["stop_reason"] == "end_turn"
    assert breaker.state(f"claude:{card['id']}")["state"] == "closed"


def test_streaming_anthropic_client_to_openai_chat_upstream(tmp_path):
    transport = FakeTransport()
    store, vault, cards, routes, usage, clock, breaker, pipeline = make_env(
        tmp_path, transport
    )
    card = add_card(
        cards,
        "claude",
        "Stream Card",
        upstream_format="openai_chat",
        default_model="gpt-4o-mini",
        models=["gpt-4o-mini"],
    )
    routes.update_state(
        "claude",
        {
            "mode": "direct",
            "active_card_id": card["id"],
            "direct_card_id": card["id"],
        },
    )
    chunks = [
        sse(
            "openai_chat",
            {
                "id": "chatcmpl_s",
                "object": "chat.completion.chunk",
                "created": 5,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "delta": {"role": "assistant", "content": ""},
                        "finish_reason": None,
                    }
                ],
            },
        ),
        sse(
            "openai_chat",
            {
                "id": "chatcmpl_s",
                "object": "chat.completion.chunk",
                "created": 5,
                "model": "gpt-4o-mini",
                "choices": [
                    {"index": 0, "delta": {"content": "Hi"}, "finish_reason": None}
                ],
            },
        ),
        sse(
            "openai_chat",
            {
                "id": "chatcmpl_s",
                "object": "chat.completion.chunk",
                "created": 5,
                "model": "gpt-4o-mini",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 3,
                    "total_tokens": 15,
                },
            },
        ),
        b"data: [DONE]\n\n",
    ]
    transport.responses.append(
        UpstreamResponse(
            200,
            {"content-type": "text/event-stream"},
            stream=iter(chunks),
        )
    )
    body = {
        "model": "claude-sonnet-4-5",
        "max_tokens": 64,
        "stream": True,
        "messages": [{"role": "user", "content": "hello"}],
    }
    result = pipeline.handle("/v1/messages", body, {}, app_id="claude")
    assert result.status == 200
    assert result.headers["Content-Type"] == "text/event-stream"
    assert result.is_stream is True
    assert usage.list_recent(app_id="claude") == []
    text = result.read_stream()
    assert text

    frames = parse_frames(text)
    names = [name for name, _ in frames]
    assert names[0] == "message_start"
    assert "content_block_delta" in names
    assert names[-2] == "message_delta"
    assert names[-1] == "message_stop"
    text_deltas = [
        payload["delta"]["text"]
        for name, payload in frames
        if name == "content_block_delta"
        and payload["delta"]["type"] == "text_delta"
    ]
    assert text_deltas == ["Hi"]
    message_delta = frames[-2][1]
    assert message_delta["delta"]["stop_reason"] == "end_turn"
    assert message_delta["usage"]["input_tokens"] == 12
    assert message_delta["usage"]["output_tokens"] == 3

    call = transport.calls[0]
    assert call["stream"] is True
    assert call["headers"]["Accept"] == "text/event-stream"
    assert call["body"]["stream"] is True
    assert call["body"]["model"] == "gpt-4o-mini"

    events = usage.list_recent(app_id="claude")
    assert len(events) == 1
    event = events[0]
    assert event["status_code"] == 200
    assert event["input_tokens"] == 12
    assert event["output_tokens"] == 3
    assert event["model"] == "gpt-4o-mini"
    assert event["details"]["stream"] is True
    assert event["details"]["stop_reason"] == "end_turn"
    assert event["ttft_ms"] is not None


def test_failover_and_circuit_breaker_open(tmp_path):
    responses_payload = {
        "id": "resp_ok",
        "object": "response",
        "created_at": 10,
        "status": "completed",
        "model": "gpt-good",
        "output": [
            {
                "type": "message",
                "id": "msg_1",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": "ok"}],
            }
        ],
        "usage": {"input_tokens": 7, "output_tokens": 2, "total_tokens": 9},
    }

    def handler(call, count):
        if ":9001" in call["url"]:
            return json_response(
                {"error": {"message": "boom", "code": "server_error"}}, status=500
            )
        return json_response(responses_payload)

    transport = FakeTransport(handler=handler)
    store, vault, cards, routes, usage, clock, breaker, pipeline = make_env(
        tmp_path, transport
    )
    bad = add_card(
        cards,
        "codex",
        "Bad",
        base_url="http://127.0.0.1:9001",
        upstream_format="openai_responses",
        default_model="gpt-bad",
    )["id"]
    good = add_card(
        cards,
        "codex",
        "Good",
        base_url="http://127.0.0.1:9002",
        upstream_format="openai_responses",
        default_model="gpt-good",
    )["id"]
    routes.update_settings(
        "codex",
        {
            "max_retries": 0,
            "failure_threshold": 2,
            "cooldown_seconds": 10,
            "retry_backoff_ms": 0,
        },
    )
    routes.update_state(
        "codex",
        {
            "mode": "routing",
            "active_card_id": bad,
            "direct_card_id": bad,
            "failover_enabled": True,
        },
    )
    routes.set_failover_queue("codex", [bad, good])

    body = {"model": "gpt-5", "input": "hello"}
    first = pipeline.handle("/v1/responses", body, {}, app_id="codex")
    assert first.status == 200
    assert first.card_id == good
    payload = first.body_json()
    assert payload["output_text"] == "ok"
    assert payload["model"] == "gpt-5"
    assert len(transport.calls) == 2
    assert ":9001" in transport.calls[0]["url"]
    assert ":9002" in transport.calls[1]["url"]

    failovers = usage.list_failovers("codex")
    assert len(failovers) == 1
    assert failovers[0]["detail"]["from_card_id"] == bad
    assert failovers[0]["detail"]["to_card_id"] == good
    assert failovers[0]["detail"]["status"] == 500
    assert failovers[0]["detail"]["error"] == "boom"
    assert breaker.state(f"codex:{bad}")["failures"] == 1
    assert breaker.state(f"codex:{bad}")["state"] == "closed"

    second = pipeline.handle("/v1/responses", body, {}, app_id="codex")
    assert second.status == 200
    assert len(transport.calls) == 4
    assert breaker.state(f"codex:{bad}")["state"] == "open"

    third = pipeline.handle("/v1/responses", body, {}, app_id="codex")
    assert third.status == 200
    assert third.card_id == good
    assert len(transport.calls) == 5
    events = usage.list_recent(app_id="codex")
    assert len(events) == 3
    assert events[0]["details"]["attempts"][0]["skipped"] == "circuit_open"
    assert events[0]["input_tokens"] == 7
    assert events[0]["output_tokens"] == 2
    assert events[0]["model"] == "gpt-good"

    settings = routes.get_settings("codex")
    assert breaker.allow(f"codex:{bad}", settings) is False
    clock.now += 11
    assert breaker.allow(f"codex:{bad}", settings) is True
    assert breaker.state(f"codex:{bad}")["state"] == "half_open"


def test_retries_and_timeout_error_mapping(tmp_path):
    responses = [
        TimeoutError("timed out"),
        TransportError("still connecting", kind="timeout"),
        json_response(
            {
                "id": "chatcmpl_r",
                "object": "chat.completion",
                "created": 1,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
            }
        ),
    ]
    transport = FakeTransport(responses=responses)
    store, vault, cards, routes, usage, clock, breaker, pipeline = make_env(
        tmp_path, transport
    )
    card = add_card(
        cards,
        "claude",
        "Retry Card",
        upstream_format="openai_chat",
        default_model="gpt-4o-mini",
    )
    routes.update_state(
        "claude",
        {
            "mode": "direct",
            "active_card_id": card["id"],
            "direct_card_id": card["id"],
        },
    )
    routes.update_settings(
        "claude",
        {
            "max_retries": 2,
            "retry_backoff_ms": 50,
            "timeout_ms": 5000,
            "first_byte_timeout_ms": 1000,
            "idle_timeout_ms": 2000,
        },
    )
    body = {"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "hi"}]}
    result = pipeline.handle("/v1/chat/completions", body, {}, app_id="claude")
    assert result.status == 200
    assert result.body_json()["choices"][0]["message"]["content"] == "ok"
    assert len(transport.calls) == 3
    assert clock.sleeps == [0.05, 0.1]
    first_call = transport.calls[0]
    assert first_call["timeout"] == 5.0
    assert first_call["first_byte_timeout"] == 1.0
    assert first_call["idle_timeout"] == 2.0

    failing = FakeTransport(
        handler=lambda call, count: TransportError("connect timeout", kind="timeout")
    )
    store2, vault2, cards2, routes2, usage2, clock2, breaker2, pipeline2 = make_env(
        tmp_path / "timeout_env", failing
    )
    card2 = add_card(
        cards2,
        "claude",
        "Timeout Card",
        upstream_format="openai_chat",
        default_model="gpt-4o-mini",
    )
    routes2.update_state(
        "claude",
        {
            "mode": "direct",
            "active_card_id": card2["id"],
            "direct_card_id": card2["id"],
        },
    )
    routes2.update_settings(
        "claude", {"max_retries": 1, "retry_backoff_ms": 25}
    )
    failed = pipeline2.handle("/v1/chat/completions", body, {}, app_id="claude")
    assert failed.status == 504
    assert failed.error == "upstream_timeout"
    assert len(failing.calls) == 2
    assert clock2.sleeps == [0.025]
    error_payload = failed.body_json()
    assert error_payload["error"]["code"] == "upstream_timeout"
    assert error_payload["error"]["message"] == "upstream request timed out"
    failed_usage = usage2.list_recent(app_id="claude")
    assert len(failed_usage) == 1
    assert failed_usage[0]["status_code"] == 504
    assert failed_usage[0]["card_id"] == card2["id"]


def test_stream_mode_overrides(tmp_path):
    stream_chunks = [
        sse(
            "openai_chat",
            {
                "id": "chatcmpl_f",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "gpt-4o-mini",
                "choices": [
                    {"index": 0, "delta": {"content": "Hi"}, "finish_reason": None}
                ],
            },
        ),
        sse(
            "openai_chat",
            {
                "id": "chatcmpl_f",
                "object": "chat.completion.chunk",
                "created": 1,
                "model": "gpt-4o-mini",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {
                    "prompt_tokens": 6,
                    "completion_tokens": 2,
                    "total_tokens": 8,
                },
            },
        ),
        b"data: [DONE]\n\n",
    ]
    transport = FakeTransport(
        responses=[
            UpstreamResponse(
                200,
                {"content-type": "text/event-stream"},
                stream=iter(stream_chunks),
            ),
            json_response(
                {
                    "id": "chatcmpl_n",
                    "object": "chat.completion",
                    "created": 2,
                    "model": "gpt-4o-mini",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "Hi"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 6, "completion_tokens": 2, "total_tokens": 8},
                }
            ),
        ]
    )
    store, vault, cards, routes, usage, clock, breaker, pipeline = make_env(
        tmp_path, transport
    )
    forced_stream = add_card(
        cards,
        "claude",
        "Force Stream",
        upstream_format="openai_chat",
        default_model="gpt-4o-mini",
        stream_mode="force_stream",
    )
    routes.update_state(
        "claude",
        {
            "mode": "direct",
            "active_card_id": forced_stream["id"],
            "direct_card_id": forced_stream["id"],
        },
    )
    body = {
        "model": "gpt-4o-mini",
        "messages": [{"role": "user", "content": "hi"}],
        "stream": False,
    }
    first = pipeline.handle("/v1/chat/completions", body, {}, app_id="claude")
    assert first.status == 200
    assert first.is_stream is False
    payload = first.body_json()
    assert payload["choices"][0]["message"]["content"] == "Hi"
    assert payload["choices"][0]["finish_reason"] == "stop"
    assert payload["usage"]["prompt_tokens"] == 6
    assert transport.calls[0]["stream"] is True

    forced_non_stream = add_card(
        cards,
        "claude",
        "Force Non Stream",
        upstream_format="openai_chat",
        default_model="gpt-4o-mini",
        stream_mode="force_non_stream",
    )
    routes.update_state(
        "claude",
        {
            "mode": "direct",
            "active_card_id": forced_non_stream["id"],
            "direct_card_id": forced_non_stream["id"],
        },
    )
    second = pipeline.handle(
        "/v1/chat/completions",
        {
            "model": "gpt-4o-mini",
            "messages": [{"role": "user", "content": "hi"}],
            "stream": True,
        },
        {},
        app_id="claude",
    )
    assert second.status == 200
    assert second.headers["Content-Type"] == "text/event-stream"
    assert second.is_stream is True
    text = second.read_stream()
    frames = parse_frames(text)
    assert frames[-1] == ("message", "[DONE]")
    content_deltas = [
        payload["choices"][0]["delta"]["content"]
        for _, payload in frames[:-1]
        if isinstance(payload, dict)
        and payload.get("choices")
        and payload["choices"][0]["delta"].get("content")
    ]
    assert content_deltas == ["Hi"]
    final_chunk = frames[-2][1]
    assert final_chunk["choices"][0]["finish_reason"] == "stop"
    assert final_chunk["usage"]["prompt_tokens"] == 6
    assert transport.calls[1]["stream"] is False
    assert "stream" not in transport.calls[1]["body"]


def test_aggregation_models_and_prefixed_request(tmp_path):
    transport = FakeTransport(
        responses=[
            json_response(
                {
                    "id": "chatcmpl_agg",
                    "object": "chat.completion",
                    "created": 3,
                    "model": "custom-model",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "agg ok"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
                }
            )
        ]
    )
    store, vault, cards, routes, usage, clock, breaker, pipeline = make_env(
        tmp_path, transport
    )
    a1 = add_card(
        cards,
        "claude",
        "Anthropic A",
        base_url="http://127.0.0.1:9101",
        upstream_format="anthropic_messages",
        default_model="claude-a",
        models=["claude-a", "shared"],
        api_key="sk-a1",
    )["id"]
    a2 = add_card(
        cards,
        "claude",
        "OpenAI B",
        base_url="http://127.0.0.1:9102/v1",
        upstream_format="openai_chat",
        default_model="gpt-b",
        models=["gpt-b"],
        api_key="sk-a2",
    )["id"]
    routes.update_state(
        "claude",
        {"mode": "aggregation", "active_card_id": a1, "direct_card_id": a1},
    )
    routes.update_settings(
        "claude", {"aggregation_roster": [a1, a2], "default_card_id": a1}
    )
    models = pipeline.handle("/v1/models", headers={}, method="GET", app_id="claude")
    assert models.status == 200
    data = models.body_json()["data"]
    assert [item["id"] for item in data] == [
        f"dearsoft/{a1}/claude-a",
        f"dearsoft/{a1}/shared",
        f"dearsoft/{a2}/gpt-b",
    ]
    assert [item["owned_by"] for item in data] == [a1, a1, a2]

    requested = f"dearsoft/{a2}/custom-model"
    result = pipeline.handle(
        "/v1/messages",
        {
            "model": requested,
            "max_tokens": 10,
            "messages": [{"role": "user", "content": "hi"}],
        },
        {},
        app_id="claude",
    )
    assert result.status == 200
    assert result.card_id == a2
    payload = result.body_json()
    assert payload["model"] == requested
    assert payload["content"] == [{"type": "text", "text": "agg ok"}]
    call = transport.calls[0]
    assert call["url"] == "http://127.0.0.1:9102/v1/chat/completions"
    assert call["body"]["model"] == "custom-model"
    assert call["headers"]["Authorization"] == "Bearer sk-a2"

    invalid = pipeline.handle(
        "/v1/messages",
        {
            "model": "dearsoft/unknown-card/x",
            "max_tokens": 10,
            "messages": [{"role": "user", "content": "hi"}],
        },
        {},
        app_id="claude",
    )
    assert invalid.status == 400
    assert invalid.error == "model_not_in_aggregation_roster"
    assert len(transport.calls) == 1


def test_non_retryable_error_does_not_failover(tmp_path):
    def handler(call, count):
        return json_response(
            {"error": {"message": "bad request", "code": "invalid_request"}}, status=400
        )

    transport = FakeTransport(handler=handler)
    store, vault, cards, routes, usage, clock, breaker, pipeline = make_env(
        tmp_path, transport
    )
    bad = add_card(
        cards,
        "codex",
        "Bad",
        base_url="http://127.0.0.1:9201",
        upstream_format="openai_responses",
        default_model="gpt-bad",
    )["id"]
    good = add_card(
        cards,
        "codex",
        "Good",
        base_url="http://127.0.0.1:9202",
        upstream_format="openai_responses",
        default_model="gpt-good",
    )["id"]
    routes.update_settings("codex", {"max_retries": 2, "retry_backoff_ms": 10})
    routes.update_state(
        "codex",
        {
            "mode": "routing",
            "active_card_id": bad,
            "direct_card_id": bad,
            "failover_enabled": True,
        },
    )
    routes.set_failover_queue("codex", [bad, good])
    result = pipeline.handle(
        "/v1/responses", {"model": "gpt-5", "input": "hello"}, {}, app_id="codex"
    )
    assert result.status == 400
    assert result.error == "invalid_request"
    assert len(transport.calls) == 1
    payload = result.body_json()
    assert payload["error"]["message"] == "bad request"
    assert payload["error"]["code"] == "invalid_request"
    assert usage.list_failovers("codex") == []
    assert breaker.state(f"codex:{bad}")["failures"] == 0
    events = usage.list_recent(app_id="codex")
    assert len(events) == 1
    assert events[0]["status_code"] == 400
    assert events[0]["card_id"] == bad


def test_route_mount_app_resolution_and_request_errors(tmp_path):
    transport = FakeTransport(
        responses=[
            json_response(
                {
                    "id": "chatcmpl_m",
                    "object": "chat.completion",
                    "created": 1,
                    "model": "grok-model",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "grok ok"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 2, "completion_tokens": 2, "total_tokens": 4},
                }
            )
        ]
    )
    store, vault, cards, routes, usage, clock, breaker, pipeline = make_env(
        tmp_path, transport
    )
    card = add_card(
        cards,
        "grokbuild",
        "Grok Card",
        upstream_format="openai_chat",
        default_model="grok-model",
        models=["grok-model"],
    )
    routes.update_state(
        "grokbuild",
        {
            "mode": "direct",
            "active_card_id": card["id"],
            "direct_card_id": card["id"],
        },
    )
    result = pipeline.handle(
        "/grokbuild/v1/chat/completions",
        {"model": "grok-model", "messages": [{"role": "user", "content": "hi"}]},
        {},
    )
    assert result.status == 200
    assert result.app_id == "grokbuild"
    assert result.body_json()["choices"][0]["message"]["content"] == "grok ok"

    unknown_path = pipeline.handle("/unknown", {}, {}, app_id="claude")
    assert unknown_path.status == 404
    assert unknown_path.error == "unsupported_gateway_path"

    unknown_header = pipeline.handle(
        "/v1/messages", {}, {"x-dearsoft-app": "nope"}, app_id=None
    )
    assert unknown_header.status == 400
    assert unknown_header.error == "unknown_app"

    unknown_explicit = pipeline.handle("/v1/messages", {}, {}, app_id="nope")
    assert unknown_explicit.status == 400
    assert unknown_explicit.error == "unknown_app"

    wrong_method = pipeline.handle(
        "/v1/messages", {}, {}, method="GET", app_id="claude"
    )
    assert wrong_method.status == 405
    assert wrong_method.error == "method_not_allowed"

    bad_body = pipeline.handle("/v1/messages", "not-json", {}, app_id="claude")
    assert bad_body.status == 400
    assert bad_body.error == "invalid_request_body"
