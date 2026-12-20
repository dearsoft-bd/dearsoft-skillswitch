from __future__ import annotations

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dearsoft_skillsd.app_providers import AppProviderStore  # noqa: E402
from dearsoft_skillsd.m0_routes import handle as m0_handle  # noqa: E402
from dearsoft_skillsd.provider_testing import (  # noqa: E402
    DEFAULT_PROMPT,
    ProviderTester,
    RequestSpec,
    TransportResult,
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


def make_cards(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    vault = MemoryVault()
    cards = AppProviderStore(store, vault=vault)
    return store, vault, cards


def make_suite(tmp_path):
    store, vault, cards = make_cards(tmp_path)
    claude = cards.create_card(
        "claude",
        {
            "name": "Anthropic",
            "base_url": "https://anthropic.test",
            "api_key": "sk-ant-secret",
            "default_model": "claude-model",
            "upstream_format": "anthropic_messages",
        },
    )
    codex = cards.create_card(
        "codex",
        {
            "name": "OpenAI",
            "base_url": "https://openai.test/v1",
            "api_key": "sk-openai-secret",
            "default_model": "gpt-model",
            "upstream_format": "openai_responses",
        },
    )
    chat = cards.create_card(
        "opencode",
        {
            "name": "Chat",
            "base_url": "https://chat.test/v1",
            "api_key": "sk-chat-secret",
            "default_model": "chat-model",
            "upstream_format": "openai_chat",
        },
    )
    gemini = cards.create_card(
        "gemini",
        {
            "name": "Gemini",
            "base_url": "https://gemini.test",
            "api_key": "sk-gemini-secret",
            "default_model": "gemini-model",
            "upstream_format": "gemini_native",
        },
    )
    return store, vault, cards, claude, codex, chat, gemini


def stepping_clock(step=0.1):
    value = [0.0]

    def clock():
        value[0] += step
        return value[0]

    return clock


def test_fetch_models_for_all_formats(tmp_path):
    store, vault, cards, claude, codex, chat, gemini = make_suite(tmp_path)
    requests = []

    def requester(spec, timeout_s):
        requests.append(spec)
        if "anthropic.test" in spec.url:
            body = {"data": [{"id": "claude-a", "display_name": "Claude A"}, {"id": "claude-b"}]}
        elif "openai.test" in spec.url:
            body = {"data": [{"id": "gpt-5"}, {"id": "gpt-5-mini", "displayName": "GPT Mini"}]}
        elif "chat.test" in spec.url:
            body = {"data": [{"id": "chat-a"}, {"id": "chat-b"}]}
        else:
            body = {
                "models": [
                    {"name": "models/gemini-2.5-pro", "displayName": "Gemini 2.5 Pro"},
                    {"name": "models/gemini-2.5-flash"},
                ]
            }
        return TransportResult(200, {"content-type": "application/json"}, json.dumps(body).encode())

    tester = ProviderTester(cards, requester=requester, clock=stepping_clock())

    ant = tester.test_card("claude", claude["id"], mode="models")
    assert ant["ok"] is True
    assert ant["format"] == "anthropic_messages"
    assert ant["url"] == "https://anthropic.test/v1/models"
    assert ant["model_ids"] == ["claude-a", "claude-b"]
    assert ant["models"][0] == {"id": "claude-a", "display_name": "Claude A"}
    assert ant["latency_ms"] == 100
    spec = requests[-1]
    assert spec.method == "GET"
    assert spec.headers["x-api-key"] == "sk-ant-secret"
    assert spec.headers["anthropic-version"] == "2023-06-01"
    assert "Authorization" not in spec.headers

    oa = tester.test_card("codex", codex["id"], mode="models")
    assert oa["ok"] is True
    assert oa["url"] == "https://openai.test/v1/models"
    assert oa["model_ids"] == ["gpt-5", "gpt-5-mini"]
    assert oa["models"][1]["display_name"] == "GPT Mini"
    assert requests[-1].headers["Authorization"] == "Bearer sk-openai-secret"

    chat_result = tester.test_card("opencode", chat["id"], mode="models")
    assert chat_result["ok"] is True
    assert chat_result["url"] == "https://chat.test/v1/models"
    assert chat_result["model_ids"] == ["chat-a", "chat-b"]

    gem = tester.test_card("gemini", gemini["id"], mode="models")
    assert gem["ok"] is True
    assert gem["url"] == "https://gemini.test/v1beta/models"
    assert gem["model_ids"] == ["gemini-2.5-pro", "gemini-2.5-flash"]
    assert gem["models"][0] == {
        "id": "gemini-2.5-pro",
        "display_name": "Gemini 2.5 Pro",
    }
    assert "key=sk-gemini-secret" in requests[-1].url
    assert "sk-gemini-secret" not in json.dumps(gem)
    assert "sk-gemini-secret" not in requests[-1].display_url

    # Anthropic auth-token cards use a Bearer header instead of x-api-key.
    token_card = cards.create_card(
        "claude",
        {
            "name": "TokenAuth",
            "base_url": "https://anthropic.test",
            "api_key": "sk-token-value",
            "auth_env": "ANTHROPIC_AUTH_TOKEN",
        },
    )
    tester.test_card("claude", token_card["id"], mode="models")
    spec = requests[-1]
    assert spec.headers["Authorization"] == "Bearer sk-token-value"
    assert "x-api-key" not in spec.headers


def test_connectivity_statuses_timeout_and_error_redaction(tmp_path):
    store, vault, cards = make_cards(tmp_path)
    hosts = {
        "ok": 200,
        "unauth": 401,
        "forbidden": 403,
        "missing": 404,
        "limited": 429,
        "broken": 500,
        "teapot": 418,
    }
    card_ids = {}
    for name, status in hosts.items():
        card = cards.create_card(
            "claude",
            {
                "name": name,
                "base_url": f"https://{name}.test",
                "api_key": f"sk-{name}-secret",
            },
        )
        card_ids[name] = card["id"]
    leak_card = cards.create_card(
        "claude",
        {"name": "leak", "base_url": "https://leak.test", "api_key": "sk-extremely-secret"},
    )

    def requester(spec, timeout_s):
        if "leak.test" in spec.url:
            raise RuntimeError("network failed with key sk-extremely-secret")
        host = spec.url.split("//", 1)[1].split(".", 1)[0]
        return TransportResult(hosts[host], {}, b"{}", ttft_ms=40)

    tester = ProviderTester(cards, requester=requester, clock=stepping_clock())
    ok_result = tester.test_card("claude", card_ids["ok"], mode="connectivity")
    assert ok_result["ok"] is True
    assert ok_result["status_code"] == 200
    assert ok_result["error"] is None
    assert ok_result["ttft_ms"] == 40
    assert ok_result["latency_ms"] == 100

    expected = {
        "unauth": "authentication_failed",
        "forbidden": "authentication_failed",
        "missing": "endpoint_not_supported",
        "limited": "rate_limited",
        "broken": "upstream_error",
        "teapot": "http_418",
    }
    for name, error_code in expected.items():
        result = tester.test_card("claude", card_ids[name], mode="connectivity")
        assert result["ok"] is False
        assert result["error"] == error_code
        assert result["status_code"] == hosts[name]

    leaked = tester.test_card("claude", leak_card["id"], mode="connectivity")
    assert leaked["ok"] is False
    assert leaked["status_code"] is None
    assert leaked["error"].startswith("RuntimeError")
    assert "sk-extremely-secret" not in json.dumps(leaked)
    assert "***" in leaked["error"]


def test_model_and_stream_tests_for_formats(tmp_path):
    store, vault, cards, claude, codex, chat, gemini = make_suite(tmp_path)
    requests = []

    def requester(spec, timeout_s):
        requests.append(spec)
        body = json.loads(spec.body.decode("utf-8")) if spec.body else {}
        stream = bool(body.get("stream"))
        if "chat.test" in spec.url:
            if stream:
                payload = (
                    'data: {"choices":[{"delta":{"content":"C"}}]}\n\n'
                    'data: {"choices":[{"delta":{"content":"H"}}]}\n\n'
                    "data: [DONE]\n\n"
                )
            else:
                payload = json.dumps({"choices": [{"message": {"content": "CHAT OK"}}]})
        elif "anthropic.test" in spec.url:
            if stream:
                payload = (
                    'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"A"}}\n\n'
                    'data: {"type":"content_block_delta","delta":{"type":"text_delta","text":"B"}}\n\n'
                )
            else:
                payload = json.dumps({"content": [{"type": "text", "text": "ANTHROPIC OK"}]})
        elif "openai.test" in spec.url:
            if stream:
                payload = (
                    'data: {"type":"response.output_text.delta","delta":"R"}\n\n'
                    'data: {"type":"response.output_text.delta","delta":"S"}\n\n'
                )
            else:
                payload = json.dumps(
                    {
                        "output": [
                            {"type": "message", "content": [{"type": "output_text", "text": "RESP OK"}]}
                        ]
                    }
                )
        else:
            if ":streamGenerateContent" in spec.url:
                payload = (
                    'data: {"candidates":[{"content":{"parts":[{"text":"G"}]}}]}\n\n'
                    'data: {"candidates":[{"content":{"parts":[{"text":"E"}]}}]}\n\n'
                )
            else:
                payload = json.dumps(
                    {"candidates": [{"content": {"parts": [{"text": "GEMINI OK"}]}}]}
                )
        return TransportResult(200, {}, payload.encode("utf-8"), ttft_ms=25)

    tester = ProviderTester(cards, requester=requester, clock=stepping_clock())

    chat_result = tester.test_card("opencode", chat["id"], mode="model")
    assert chat_result["ok"] is True
    assert chat_result["reply"] == "CHAT OK"
    assert chat_result["model"] == "chat-model"
    assert chat_result["stream"] is False
    assert chat_result["ttft_ms"] == 25
    spec = requests[-1]
    assert spec.method == "POST"
    assert spec.url == "https://chat.test/v1/chat/completions"
    assert spec.headers["Authorization"] == "Bearer sk-chat-secret"
    sent = json.loads(spec.body.decode("utf-8"))
    assert sent == {
        "model": "chat-model",
        "messages": [{"role": "user", "content": DEFAULT_PROMPT}],
        "max_tokens": 16,
    }

    stream_chat = tester.test_card(
        "opencode", chat["id"], mode="model", model="custom-model", prompt="hi", stream=True
    )
    assert stream_chat["ok"] is True
    assert stream_chat["reply"] == "CH"
    assert stream_chat["stream"] is True
    assert stream_chat["model"] == "custom-model"
    sent = json.loads(requests[-1].body.decode("utf-8"))
    assert sent["stream"] is True
    assert sent["model"] == "custom-model"
    assert sent["messages"][0]["content"] == "hi"

    anthropic_stream = tester.test_card(
        "claude", claude["id"], mode="model", stream=True
    )
    assert anthropic_stream["ok"] is True
    assert anthropic_stream["reply"] == "AB"
    assert requests[-1].url == "https://anthropic.test/v1/messages"
    assert requests[-1].headers["x-api-key"] == "sk-ant-secret"
    sent = json.loads(requests[-1].body.decode("utf-8"))
    assert sent["stream"] is True
    assert sent["model"] == "claude-model"
    assert sent["max_tokens"] == 16

    anthropic_plain = tester.test_card("claude", claude["id"], mode="model")
    assert anthropic_plain["reply"] == "ANTHROPIC OK"

    responses_plain = tester.test_card("codex", codex["id"], mode="model")
    assert responses_plain["ok"] is True
    assert responses_plain["reply"] == "RESP OK"
    assert requests[-1].url == "https://openai.test/v1/responses"
    assert requests[-1].headers["Authorization"] == "Bearer sk-openai-secret"
    sent = json.loads(requests[-1].body.decode("utf-8"))
    assert sent == {"model": "gpt-model", "input": DEFAULT_PROMPT, "max_output_tokens": 16}

    responses_stream = tester.test_card(
        "codex", codex["id"], mode="model", stream=True
    )
    assert responses_stream["reply"] == "RS"

    gemini_plain = tester.test_card("gemini", gemini["id"], mode="model")
    assert gemini_plain["ok"] is True
    assert gemini_plain["reply"] == "GEMINI OK"
    assert gemini_plain["url"] == "https://gemini.test/v1beta/models/gemini-model:generateContent"
    assert "sk-gemini-secret" not in json.dumps(gemini_plain)
    assert "key=sk-gemini-secret" in requests[-1].url
    sent = json.loads(requests[-1].body.decode("utf-8"))
    assert sent == {
        "contents": [{"role": "user", "parts": [{"text": DEFAULT_PROMPT}]}]
    }

    gemini_stream = tester.test_card(
        "gemini", gemini["id"], mode="model", stream=True
    )
    assert gemini_stream["ok"] is True
    assert gemini_stream["reply"] == "GE"
    assert gemini_stream["url"] == (
        "https://gemini.test/v1beta/models/gemini-model:streamGenerateContent?alt=sse"
    )
    assert "key=sk-gemini-secret" in requests[-1].url
    assert "sk-gemini-secret" not in json.dumps(gemini_stream)


def test_provider_testing_validation(tmp_path):
    store, vault, cards, claude, codex, chat, gemini = make_suite(tmp_path)
    no_model = cards.create_card(
        "claude", {"name": "NoModel", "base_url": "https://nomodel.test", "api_key": "k"}
    )
    no_base = cards.create_card("claude", {"name": "NoBase"})

    def requester(spec, timeout_s):
        return TransportResult(200, {}, b'{"data":[{"id":"m"}]}')

    tester = ProviderTester(cards, requester=requester, clock=stepping_clock())

    with pytest.raises(ValueError):
        tester.test_card("claude", no_model["id"], mode="model")
    with pytest.raises(ValueError):
        tester.test_card("claude", no_base["id"], mode="connectivity")
    with pytest.raises(ValueError):
        tester.test_card("claude", claude["id"], mode="bogus")
    with pytest.raises(ValueError):
        tester.test_card("claude", claude["id"], mode="model", stream="yes")
    with pytest.raises(ValueError):
        tester.test_card("claude", claude["id"], mode="connectivity", timeout_ms=50)
    with pytest.raises(ValueError):
        tester.test_card("claude", claude["id"], mode="connectivity", timeout_ms=True)
    with pytest.raises(KeyError):
        tester.test_card("claude", "missing")
    with pytest.raises(KeyError):
        tester.test_card("codex", claude["id"])

    # Malformed JSON on a 200 models response becomes an explicit error.
    bad_json = ProviderTester(
        cards,
        requester=lambda spec, timeout_s: TransportResult(200, {}, b"not json"),
        clock=stepping_clock(),
    )
    bad = bad_json.test_card("claude", claude["id"], mode="models")
    assert bad["ok"] is False
    assert bad["error"] == "invalid_json_response"
    assert bad["status_code"] == 200


def test_default_requester_against_local_server(tmp_path):
    store, vault, cards = make_cards(tmp_path)
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            pass

        def _json(self, status, payload):
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):  # noqa: N802
            seen.append(("GET", self.path, dict(self.headers), None))
            if self.path == "/v1/models":
                self._json(200, {"data": [{"id": "local-a"}, {"id": "local-b"}]})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            seen.append(("POST", self.path, dict(self.headers), raw))
            if self.path == "/v1/chat/completions":
                self._json(
                    200, {"choices": [{"message": {"content": "LOCAL"}}]}
                )
            else:
                self._json(404, {"error": "not found"})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    try:
        card = cards.create_card(
            "opencode",
            {
                "name": "Local",
                "base_url": f"http://127.0.0.1:{port}/v1",
                "api_key": "sk-local-key",
                "default_model": "local-model",
                "upstream_format": "openai_chat",
            },
        )
        tester = ProviderTester(cards)
        models = tester.test_card("opencode", card["id"], mode="models")
        assert models["ok"] is True
        assert models["model_ids"] == ["local-a", "local-b"]
        assert seen[-1][0] == "GET"
        assert seen[-1][1] == "/v1/models"
        assert seen[-1][2].get("Authorization") == "Bearer sk-local-key"

        result = tester.test_card("opencode", card["id"], mode="model")
        assert result["ok"] is True
        assert result["reply"] == "LOCAL"
        assert result["status_code"] == 200
        assert seen[-1][0] == "POST"
        assert seen[-1][1] == "/v1/chat/completions"
        assert seen[-1][2].get("Authorization") == "Bearer sk-local-key"
        sent = json.loads(seen[-1][3].decode("utf-8"))
        assert sent["model"] == "local-model"
        assert sent["messages"][0]["content"] == DEFAULT_PROMPT
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


class FakeHandler:
    def __init__(self, body=None, authed=True):
        self.body = body if body is not None else {}
        self.authed = authed
        self.sent = []

    def _auth(self):
        if not self.authed:
            self._send(401, {"error": "missing_bearer"})
            return None
        return "sess_test"

    def _body(self):
        return self.body

    def _send(self, code, payload):
        self.sent.append((code, payload))

    @property
    def last(self):
        return self.sent[-1]


class FakeDaemon:
    def __init__(self, store, vault, cards, tmp_path):
        self.store = store
        self.vault = vault
        self._app_providers = cards
        self.home = tmp_path / "home"
        self.platform = "linux"
        self.env = {}
        self.backup_root = tmp_path / "backups"


def test_provider_test_and_fetch_models_routes(tmp_path):
    store, vault, cards, claude, codex, chat, gemini = make_suite(tmp_path)
    daemon = FakeDaemon(store, vault, cards, tmp_path)

    def requester(spec, timeout_s):
        if spec.method == "GET":
            return TransportResult(200, {}, b'{"data":[{"id":"route-model"}]}')
        return TransportResult(
            200,
            {},
            b'{"choices":[{"message":{"content":"ROUTE OK"}}]}',
        )

    daemon._provider_tester = ProviderTester(
        cards, requester=requester, clock=stepping_clock()
    )

    handler = FakeHandler({})
    assert (
        m0_handle(
            daemon,
            handler,
            "POST",
            f"/api/apps/claude/providers/{claude['id']}/test",
        )
        is True
    )
    assert handler.last[0] == 200
    assert handler.last[1]["ok"] is True
    assert handler.last[1]["mode"] == "connectivity"
    assert handler.last[1]["format"] == "anthropic_messages"

    handler = FakeHandler({"mode": "model", "stream": False})
    assert (
        m0_handle(
            daemon,
            handler,
            "POST",
            f"/api/apps/opencode/providers/{chat['id']}/test",
        )
        is True
    )
    assert handler.last[0] == 200
    assert handler.last[1]["ok"] is True
    assert handler.last[1]["reply"] == "ROUTE OK"
    assert handler.last[1]["model"] == "chat-model"

    handler = FakeHandler({})
    assert (
        m0_handle(
            daemon,
            handler,
            "POST",
            f"/api/apps/opencode/providers/{chat['id']}/fetch-models",
        )
        is True
    )
    assert handler.last[0] == 200
    assert handler.last[1]["mode"] == "models"
    assert handler.last[1]["model_ids"] == ["route-model"]

    handler = FakeHandler({"mode": "bogus"})
    assert (
        m0_handle(
            daemon,
            handler,
            "POST",
            f"/api/apps/claude/providers/{claude['id']}/test",
        )
        is True
    )
    assert handler.last[0] == 400

    handler = FakeHandler({"mode": "model", "stream": "yes"})
    assert (
        m0_handle(
            daemon,
            handler,
            "POST",
            f"/api/apps/claude/providers/{claude['id']}/test",
        )
        is True
    )
    assert handler.last[0] == 400

    handler = FakeHandler({})
    assert (
        m0_handle(
            daemon, handler, "POST", "/api/apps/claude/providers/missing/test"
        )
        is True
    )
    assert handler.last[0] == 404

    handler = FakeHandler({})
    assert (
        m0_handle(
            daemon,
            handler,
            "POST",
            f"/api/apps/codex/providers/{claude['id']}/test",
        )
        is True
    )
    assert handler.last[0] == 404

    no_base = cards.create_card("claude", {"name": "NoBase"})
    handler = FakeHandler({"mode": "connectivity"})
    assert (
        m0_handle(
            daemon,
            handler,
            "POST",
            f"/api/apps/claude/providers/{no_base['id']}/test",
        )
        is True
    )
    assert handler.last[0] == 400
    assert handler.last[1]["error"] == "base_url_missing"

    handler = FakeHandler({"timeout_ms": 10})
    assert (
        m0_handle(
            daemon,
            handler,
            "POST",
            f"/api/apps/opencode/providers/{chat['id']}/fetch-models",
        )
        is True
    )
    assert handler.last[0] == 400
