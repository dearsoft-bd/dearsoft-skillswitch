"""Provider connectivity, model fetch and model/stream test (M1a-12).

Implements CC Switch parity items B6 (fetch models from ``/models``) and B11
(connectivity check and model / stream test) for provider cards. Requests use
the card's resolved upstream format (Anthropic Messages, OpenAI Chat, OpenAI
Responses or Gemini native) and its vault-backed API key. Results never include
the key; Gemini query-string keys are stripped from the reported URL and all
error strings are redacted.

The HTTP requester and clock are injectable for deterministic tests.
"""

from __future__ import annotations

import http.client
import json
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote, urlencode, urlsplit

from .app_providers import AppProviderStore
from .app_registry import APP_SPECS

TEST_MODES = ("connectivity", "model", "models")
DEFAULT_PROMPT = "Reply with OK"
MAX_BODY_BYTES = 1_000_000


@dataclass
class RequestSpec:
    method: str
    url: str
    display_url: str
    headers: Dict[str, str]
    body: Optional[bytes]


@dataclass
class TransportResult:
    status: int
    headers: Dict[str, str]
    body: bytes
    ttft_ms: Optional[int] = None


def _join_url(base: str, suffix: str) -> str:
    base = base.rstrip("/")
    if base.endswith("/v1") and suffix.startswith("/v1/"):
        return base + suffix[3:]
    return base + suffix


def _gemini_root(base: str) -> str:
    base = base.rstrip("/")
    if base.endswith("/v1beta"):
        return base
    return base + "/v1beta"


def _gemini_url(
    base: str,
    path: str,
    api_key: Optional[str],
    query: Optional[Dict[str, str]] = None,
) -> Tuple[str, str]:
    root = _gemini_root(base)
    display = root + path
    params = dict(query or {})
    if params:
        display += "?" + urlencode(params)
    request_url = display
    if api_key:
        key_params = dict(query or {})
        key_params["key"] = api_key
        request_url = root + path + "?" + urlencode(key_params)
    return request_url, display


def _auth_headers(fmt: str, api_key: Optional[str], settings: Dict[str, Any]) -> Dict[str, str]:
    headers: Dict[str, str] = {
        "Accept": "application/json",
        "User-Agent": "DearSoft-SkillSwitch/1.9 test",
    }
    if fmt == "anthropic_messages":
        headers["anthropic-version"] = "2023-06-01"
        if api_key:
            if settings.get("auth_env") == "ANTHROPIC_AUTH_TOKEN":
                headers["Authorization"] = f"Bearer {api_key}"
            else:
                headers["x-api-key"] = api_key
    elif fmt in ("openai_chat", "openai_responses"):
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
    return headers


def build_request(
    target: Any,
    mode: str,
    *,
    model: Optional[str] = None,
    stream: bool = False,
    prompt: Optional[str] = None,
) -> RequestSpec:
    if mode not in TEST_MODES:
        raise ValueError("mode must be one of connectivity, model, models")
    settings = target.settings if isinstance(target.settings, dict) else {}
    fmt = settings.get("upstream_format") or "anthropic_messages"
    if fmt not in ("anthropic_messages", "openai_chat", "openai_responses", "gemini_native"):
        raise ValueError(f"unsupported upstream format: {fmt}")
    base = str(target.base_url or settings.get("base_url") or "").strip()
    if not base or not (base.startswith("http://") or base.startswith("https://")):
        raise ValueError("base_url_missing")
    api_key = target.api_key
    headers = _auth_headers(fmt, api_key, settings)
    body: Optional[bytes] = None

    if mode in ("connectivity", "models"):
        if fmt == "gemini_native":
            request_url, display_url = _gemini_url(base, "/models", api_key)
        elif fmt == "anthropic_messages":
            request_url = display_url = _join_url(base, "/v1/models")
        else:
            request_url = display_url = _join_url(base, "/models")
        return RequestSpec("GET", request_url, display_url, headers, None)

    if not model or not str(model).strip():
        raise ValueError("model_required")
    model = str(model).strip()
    text = (prompt if prompt not in (None, "") else DEFAULT_PROMPT)
    if not isinstance(text, str):
        raise ValueError("prompt must be a string")
    text = text[:500]
    headers["Content-Type"] = "application/json"

    if fmt == "openai_chat":
        payload: Dict[str, Any] = {
            "model": model,
            "messages": [{"role": "user", "content": text}],
            "max_tokens": 16,
        }
        if stream:
            payload["stream"] = True
        request_url = display_url = _join_url(base, "/chat/completions")
    elif fmt == "openai_responses":
        payload = {
            "model": model,
            "input": text,
            "max_output_tokens": 16,
        }
        if stream:
            payload["stream"] = True
        request_url = display_url = _join_url(base, "/responses")
    elif fmt == "anthropic_messages":
        payload = {
            "model": model,
            "max_tokens": 16,
            "messages": [{"role": "user", "content": text}],
        }
        if stream:
            payload["stream"] = True
        request_url = display_url = _join_url(base, "/v1/messages")
    else:  # gemini_native
        payload = {
            "contents": [{"role": "user", "parts": [{"text": text}]}],
        }
        model_path = quote(model, safe="@.-_")
        suffix = ":streamGenerateContent" if stream else ":generateContent"
        query = {"alt": "sse"} if stream else None
        request_url, display_url = _gemini_url(
            base, f"/models/{model_path}{suffix}", api_key, query
        )
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return RequestSpec("POST", request_url, display_url, headers, body)


def default_requester(spec: RequestSpec, timeout_s: float) -> TransportResult:
    parts = urlsplit(spec.url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("unsupported request URL")
    path = parts.path or "/"
    if parts.query:
        path = f"{path}?{parts.query}"
    connection_cls = (
        http.client.HTTPSConnection
        if parts.scheme == "https"
        else http.client.HTTPConnection
    )
    connection = connection_cls(parts.hostname, parts.port, timeout=timeout_s)
    headers = dict(spec.headers)
    if spec.body is not None:
        headers.setdefault("Content-Length", str(len(spec.body)))
    started = time.perf_counter()
    try:
        connection.request(spec.method, path, body=spec.body, headers=headers)
        response = connection.getresponse()
        first = response.read(1)
        ttft_ms = (
            max(0, int(round((time.perf_counter() - started) * 1000)))
            if first
            else None
        )
        rest = response.read(MAX_BODY_BYTES)
        body = first + rest
        status = int(response.status)
        response_headers = {str(k).lower(): str(v) for k, v in response.getheaders()}
    finally:
        try:
            connection.close()
        except Exception:  # noqa: BLE001
            pass
    return TransportResult(status, response_headers, body, ttft_ms)


def _normalize_transport(response: Any) -> TransportResult:
    if isinstance(response, TransportResult):
        return response
    if isinstance(response, dict):
        body = response.get("body", b"")
        if isinstance(body, str):
            body = body.encode("utf-8")
        if not isinstance(body, (bytes, bytearray)):
            body = bytes(body or b"")
        return TransportResult(
            status=int(response.get("status", 0)),
            headers=dict(response.get("headers") or {}),
            body=bytes(body),
            ttft_ms=response.get("ttft_ms"),
        )
    status = int(getattr(response, "status"))
    body = getattr(response, "body", b"")
    if isinstance(body, str):
        body = body.encode("utf-8")
    return TransportResult(
        status=status,
        headers=dict(getattr(response, "headers", {}) or {}),
        body=bytes(body or b""),
        ttft_ms=getattr(response, "ttft_ms", None),
    )


def _status_error(status: int) -> Optional[str]:
    if 200 <= status < 300:
        return None
    if status in (401, 403):
        return "authentication_failed"
    if status in (404, 405):
        return "endpoint_not_supported"
    if status in (408, 504):
        return "timeout"
    if status == 429:
        return "rate_limited"
    if status >= 500:
        return "upstream_error"
    return f"http_{status}"


def _redact(text: str, secret: Optional[str]) -> str:
    if not text:
        return text
    if secret:
        for variant in {secret, quote(secret, safe="")}:
            if variant:
                text = text.replace(variant, "***")
    return text


def _parse_models(fmt: str, body: bytes) -> List[Dict[str, str]]:
    if not body:
        raise ValueError("empty response")
    data = json.loads(body.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("response must be an object")
    items: Any
    if fmt == "gemini_native":
        items = data.get("models")
    else:
        items = data.get("data")
        if not isinstance(items, list):
            items = data.get("models")
    if not isinstance(items, list):
        return []
    result: List[Dict[str, str]] = []
    seen = set()
    for item in items:
        if isinstance(item, str):
            model_id = item
            display = item
        elif isinstance(item, dict):
            raw_name = item.get("id") or item.get("name") or item.get("model")
            if not isinstance(raw_name, str):
                continue
            model_id = raw_name
            if fmt == "gemini_native" and model_id.startswith("models/"):
                model_id = model_id[len("models/"):]
            display = (
                item.get("display_name")
                or item.get("displayName")
                or item.get("name")
                or model_id
            )
            if not isinstance(display, str):
                display = model_id
        else:
            continue
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        result.append({"id": model_id, "display_name": display})
    return result


def _content_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: List[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text") or item.get("content")
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    return ""


def _extract_text(fmt: str, obj: Any) -> str:
    if not isinstance(obj, dict):
        return ""
    if fmt == "openai_chat":
        choices = obj.get("choices")
        if isinstance(choices, list) and choices:
            choice = choices[0]
            if isinstance(choice, dict):
                message = choice.get("message")
                if isinstance(message, dict) and "content" in message:
                    return _content_text(message.get("content"))
                delta = choice.get("delta")
                if isinstance(delta, dict):
                    return _content_text(delta.get("content"))
        return ""
    if fmt == "openai_responses":
        if isinstance(obj.get("output_text"), str):
            return obj["output_text"]
        output = obj.get("output")
        if isinstance(output, list):
            parts: List[str] = []
            for item in output:
                if isinstance(item, dict):
                    if isinstance(item.get("content"), list):
                        for piece in item["content"]:
                            if isinstance(piece, dict) and isinstance(piece.get("text"), str):
                                parts.append(piece["text"])
                    elif isinstance(item.get("text"), str):
                        parts.append(item["text"])
            return "".join(parts)
        return ""
    if fmt == "anthropic_messages":
        content = obj.get("content")
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict):
                    if isinstance(item.get("text"), str):
                        parts.append(item["text"])
            return "".join(parts)
        return _content_text(content)
    if fmt == "gemini_native":
        candidates = obj.get("candidates")
        if isinstance(candidates, list) and candidates:
            candidate = candidates[0]
            if isinstance(candidate, dict):
                content = candidate.get("content")
                if isinstance(content, dict):
                    return _content_text(content.get("parts"))
        return ""
    return ""


def _extract_stream_text(fmt: str, obj: Any) -> str:
    if not isinstance(obj, dict):
        return ""
    if fmt == "openai_chat":
        choices = obj.get("choices")
        if isinstance(choices, list) and choices:
            choice = choices[0]
            if isinstance(choice, dict):
                delta = choice.get("delta")
                if isinstance(delta, dict):
                    return _content_text(delta.get("content"))
        return ""
    if fmt == "openai_responses":
        if obj.get("type") == "response.output_text.delta":
            return _content_text(obj.get("delta"))
        return ""
    if fmt == "anthropic_messages":
        if obj.get("type") == "content_block_delta":
            delta = obj.get("delta")
            if isinstance(delta, dict):
                return _content_text(delta.get("text"))
        return ""
    if fmt == "gemini_native":
        return _extract_text("gemini_native", obj)
    return ""


def _parse_reply(fmt: str, body: bytes, stream: bool) -> str:
    if not body:
        return ""
    text = body.decode("utf-8", errors="replace")
    if stream:
        parts: List[str] = []
        for line in text.splitlines():
            line = line.strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if not payload or payload == "[DONE]":
                continue
            try:
                obj = json.loads(payload)
            except (TypeError, ValueError):
                continue
            parts.append(_extract_stream_text(fmt, obj))
        return "".join(parts)
    try:
        obj = json.loads(text)
    except (TypeError, ValueError):
        return ""
    return _extract_text(fmt, obj)


class ProviderTester:
    def __init__(
        self,
        cards: AppProviderStore,
        *,
        requester: Optional[Callable[[RequestSpec, float], Any]] = None,
        clock: Optional[Callable[[], float]] = None,
        timeout_s: float = 10.0,
    ) -> None:
        self.cards = cards
        self.requester = requester or default_requester
        self.clock = clock or time.perf_counter
        self.timeout_s = float(timeout_s)

    def test_card(
        self,
        app_id: str,
        card_id: str,
        *,
        mode: str = "connectivity",
        model: Optional[str] = None,
        stream: bool = False,
        prompt: Optional[str] = None,
        timeout_ms: Optional[int] = None,
    ) -> Dict[str, Any]:
        if app_id not in APP_SPECS:
            raise KeyError("app_not_found")
        card = self.cards.get_card(card_id)
        if card is None or card["app_id"] != app_id:
            raise KeyError("card_not_found")
        if mode not in TEST_MODES:
            raise ValueError("mode must be one of connectivity, model, models")
        if not isinstance(stream, bool):
            raise ValueError("stream must be a boolean")

        if timeout_ms is None:
            timeout_s = self.timeout_s
        else:
            if (
                not isinstance(timeout_ms, int)
                or isinstance(timeout_ms, bool)
                or not 100 <= timeout_ms <= 60000
            ):
                raise ValueError("timeout_ms must be an integer between 100 and 60000")
            timeout_s = timeout_ms / 1000.0

        target = self.cards.resolve_target(card_id)
        settings = target.settings if isinstance(target.settings, dict) else {}
        fmt = settings.get("upstream_format") or "anthropic_messages"
        effective_model: Optional[str] = None
        if mode == "model":
            candidate = model if model not in (None, "") else (
                target.default_model or settings.get("default_model")
            )
            if not candidate or not str(candidate).strip():
                raise ValueError("model_required")
            effective_model = str(candidate).strip()

        spec = build_request(
            target,
            mode,
            model=effective_model,
            stream=stream if mode == "model" else False,
            prompt=prompt,
        )

        started = self.clock()
        status_code: Optional[int] = None
        ttft_ms: Optional[int] = None
        models: List[Dict[str, str]] = []
        reply: Optional[str] = None
        ok = False
        error: Optional[str] = None
        try:
            response = _normalize_transport(self.requester(spec, timeout_s))
            finished = self.clock()
            status_code = response.status
            ttft_ms = response.ttft_ms
            error = _status_error(status_code)
            ok = error is None
            if ok and mode == "models":
                try:
                    models = _parse_models(fmt, response.body)
                except Exception:  # noqa: BLE001
                    ok = False
                    error = "invalid_json_response"
            elif ok and mode == "model":
                reply = _parse_reply(fmt, response.body, stream)[:1000]
        except Exception as exc:  # noqa: BLE001
            finished = self.clock()
            error = _redact(f"{type(exc).__name__}: {exc}", target.api_key)[:300]
            ok = False
            status_code = None
            ttft_ms = None
        latency_ms = max(0, int(round((finished - started) * 1000)))
        return {
            "app_id": app_id,
            "card_id": card_id,
            "mode": mode,
            "format": fmt,
            "url": spec.display_url,
            "ok": ok,
            "status_code": status_code,
            "latency_ms": latency_ms,
            "ttft_ms": ttft_ms,
            "stream": bool(stream) if mode == "model" else False,
            "model": effective_model,
            "models": models,
            "model_ids": [item["id"] for item in models],
            "reply": reply,
            "error": error,
        }


__all__ = [
    "DEFAULT_PROMPT",
    "ProviderTester",
    "RequestSpec",
    "TEST_MODES",
    "TransportResult",
    "build_request",
    "default_requester",
]
