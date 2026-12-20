from __future__ import annotations

import http.client
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore  # noqa: E402
from dearsoft_skillsd.gateway.pipeline import UpstreamResponse  # noqa: E402
from dearsoft_skillsd.gateway.service import (  # noqa: E402
    ACCESS_KEY_REF,
    CONFIG_KEY,
    RoutingService,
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
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def make_service(tmp_path, transport):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    cards = AppProviderStore(store, vault=vault)
    card = cards.create_card(
        "claude",
        {
            "name": "Upstream",
            "upstream_format": "openai_chat",
            "base_url": "http://127.0.0.1:9999/v1",
            "api_key": "sk-upstream",
            "default_model": "gpt-4o-mini",
            "settings": {"models": ["gpt-4o-mini"]},
        },
    )
    service = RoutingService(cards, vault=vault, store=store, transport=transport)
    service.routes.update_state(
        "claude",
        {
            "mode": "direct",
            "active_card_id": card["id"],
            "direct_card_id": card["id"],
        },
    )
    return store, vault, cards, card, service


def openai_chat_body(content="Hi!"):
    return {
        "id": "chatcmpl_1",
        "object": "chat.completion",
        "created": 10,
        "model": "gpt-4o-mini",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 4, "total_tokens": 14},
    }


def request(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        payload = None if body is None else json.dumps(body).encode("utf-8")
        merged = {"Accept": "application/json"}
        if payload is not None:
            merged["Content-Type"] = "application/json"
        if headers:
            merged.update(headers)
        conn.request(method, path, body=payload, headers=merged)
        response = conn.getresponse()
        data = response.read()
        return response.status, dict(response.getheaders()), data
    finally:
        conn.close()


def parse_sse(text):
    buffer = SSEBuffer()
    return buffer.feed(text) + buffer.flush()


def test_routing_service_config_validation_and_key_storage(tmp_path):
    store, vault, cards, card, service = make_service(tmp_path, FakeTransport())
    config = service.get_config()
    assert config["host"] == "127.0.0.1"
    assert config["port"] == 8790
    assert config["running"] is False
    assert config["access_key_configured"] is False

    with pytest.raises(ValueError):
        service.update_config({"host": "0.0.0.0"})
    with pytest.raises(ValueError):
        service.update_config({"port": 80})
    with pytest.raises(ValueError):
        service.update_config({"unknown": True})
    with pytest.raises(ValueError):
        service.update_config({"auto_start": "yes"})

    updated = service.update_config(
        {
            "host": "127.0.0.1",
            "port": 0,
            "auto_start": True,
            "restore_direct_on_quit": True,
        }
    )
    assert updated["port"] == 0
    assert updated["auto_start"] is True
    assert updated["restore_direct_on_quit"] is True

    key = service.access_key()
    assert key.startswith("sk-ds-")
    assert vault.get_secret(ACCESS_KEY_REF) == key
    config = service.get_config()
    assert config["access_key_configured"] is True
    assert config["access_key_masked"] != key
    assert key not in json.dumps(config)
    row = store._conn.execute(
        "SELECT value FROM daemon_settings WHERE key=?", (CONFIG_KEY,)
    ).fetchone()
    assert key not in row["value"]
    stored = json.loads(row["value"])
    assert stored == {
        "host": "127.0.0.1",
        "port": 0,
        "auto_start": True,
        "restore_direct_on_quit": True,
    }

    masked = service.rotate_access_key()
    new_key = vault.get_secret(ACCESS_KEY_REF)
    assert new_key != key
    assert new_key.startswith("sk-ds-")
    assert masked.endswith(new_key[-4:])
    assert masked != new_key


def test_routing_service_serves_pipeline_with_auth_and_stats(tmp_path):
    transport = FakeTransport(
        [
            UpstreamResponse(
                200,
                {"content-type": "application/json"},
                body=json.dumps(openai_chat_body()).encode("utf-8"),
            ),
            UpstreamResponse(
                200,
                {"content-type": "text/event-stream"},
                stream=iter(
                    [
                        b'data: {"id":"chatcmpl_s","object":"chat.completion.chunk","created":1,"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"content":"Hi"},"finish_reason":null}]}\n\n',
                        b'data: {"id":"chatcmpl_s","object":"chat.completion.chunk","created":1,"model":"gpt-4o-mini","choices":[{"index":0,"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":12,"completion_tokens":3,"total_tokens":15}}\n\n',
                        b"data: [DONE]\n\n",
                    ]
                ),
            ),
        ]
    )
    store, vault, cards, card, service = make_service(tmp_path, transport)
    service.update_config({"host": "127.0.0.1", "port": 0})
    key = service.access_key()
    started = service.start()
    assert started["running"] is True
    port = started["port"]
    assert port > 0
    assert started["address"] == f"http://127.0.0.1:{port}"

    anthropic_body = {
        "model": "claude-sonnet-4-5",
        "max_tokens": 64,
        "messages": [{"role": "user", "content": "hello"}],
    }
    try:
        status, headers, data = request(port, "POST", "/v1/messages", anthropic_body)
        assert status == 401
        payload = json.loads(data.decode("utf-8"))
        assert payload["error"]["code"] == "gateway_auth_required"

        status, headers, data = request(
            port,
            "POST",
            "/v1/messages",
            anthropic_body,
            {"x-api-key": key},
        )
        assert status == 200
        payload = json.loads(data.decode("utf-8"))
        assert payload["type"] == "message"
        assert payload["content"] == [{"type": "text", "text": "Hi!"}]
        assert payload["model"] == "claude-sonnet-4-5"
        assert transport.calls[0]["url"] == "http://127.0.0.1:9999/v1/chat/completions"
        assert transport.calls[0]["headers"]["Authorization"] == "Bearer sk-upstream"
        assert transport.calls[0]["body"]["model"] == "gpt-4o-mini"

        status, headers, data = request(
            port,
            "POST",
            "/v1/messages",
            {
                "model": "claude-sonnet-4-5",
                "max_tokens": 64,
                "stream": True,
                "messages": [{"role": "user", "content": "hello"}],
            },
            {"Authorization": "Bearer " + key},
        )
        assert status == 200
        assert headers.get("Content-Type") == "text/event-stream"
        text = data.decode("utf-8")
        frames = parse_sse(text)
        names = [name for name, _ in frames]
        assert names[0] == "message_start"
        assert names[-1] == "message_stop"
        deltas = [
            json.loads(frame_data)["delta"]["text"]
            for name, frame_data in frames
            if name == "content_block_delta"
            and json.loads(frame_data)["delta"]["type"] == "text_delta"
        ]
        assert deltas == ["Hi"]
        assert transport.calls[1]["stream"] is True

        status, headers, data = request(
            port,
            "GET",
            "/v1/models",
            None,
            {"Authorization": "Bearer " + key},
        )
        assert status == 200
        models_payload = json.loads(data.decode("utf-8"))
        assert models_payload["data"][0]["id"] == "gpt-4o-mini"
        assert models_payload["data"][0]["owned_by"] == card["id"]

        status_info = service.status()
        assert status_info["running"] is True
        assert status_info["stats"]["requests"] == 4
        assert status_info["stats"]["errors"] == 1
        assert status_info["stats"]["streamed"] == 1
        assert status_info["stats"]["by_app"]["claude"] == 3
        assert status_info["stats"]["last_request_at"] is not None
        assert status_info["stats"]["uptime_seconds"] >= 0

        usage = service.usage.list_recent(app_id="claude")
        assert len(usage) == 2
        assert {row["status_code"] for row in usage} == {200}
        assert any(row["input_tokens"] == 12 for row in usage)

        old_key = key
        service.rotate_access_key()
        status, headers, data = request(
            port, "POST", "/v1/messages", anthropic_body, {"x-api-key": old_key}
        )
        assert status == 401
    finally:
        stopped = service.stop()
    assert stopped["running"] is False
    assert service.status()["running"] is False


def test_routing_service_start_stop_idempotent_and_bind_error(tmp_path):
    store, vault, cards, card, service = make_service(tmp_path, FakeTransport())
    service.update_config({"host": "127.0.0.1", "port": 0})
    first = service.start()
    port = first["port"]
    again = service.start()
    assert again["port"] == port
    assert again["running"] is True
    service.stop()
    assert service.status()["running"] is False
    service.stop()

    # Binding a port already in use surfaces as ValueError on start.
    import socket

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    busy_port = sock.getsockname()[1]
    try:
        service.update_config({"port": busy_port})
        with pytest.raises(ValueError):
            service.start()
    finally:
        sock.close()
