"""Streaming SSE converters between gateway formats (Gateway v2, M2b).

Canonical stream events are plain dicts with a ``type`` key:

``start``          {id, model, created_at}
``text_delta``     {text}
``thinking_delta`` {text}
``tool_use_start`` {id, name}
``tool_use_delta`` {id, arguments_delta}
``tool_use_stop``  {id}
``usage``          {usage: {input_tokens, output_tokens, cache_*}}
``stop``           {stop_reason, stop_sequence}
``done``           {}
``error``          {status, message, code}

Each wire format has a stateful parser (SSE bytes -> canonical events) and a
stateful renderer (canonical events -> SSE bytes for the client).  The
``StreamConverter`` wires an upstream parser to a client renderer so each
gateway response can translate streaming responses on the fly.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

from . import anthropic_messages, gemini_native, openai_chat, openai_responses
from .convert import UnknownFormatError, adapter_for, normalize_error

# ---------------------------------------------------------------------------
# SSE framing
# ---------------------------------------------------------------------------


class SSEBuffer:
    """Incrementally split a text stream into Server-Sent Events."""

    def __init__(self) -> None:
        self._buf = ""
        self._event_name: Optional[str] = None
        self._data_lines: List[str] = []

    def feed(self, chunk: str) -> List[Tuple[str, str]]:
        if not chunk:
            return []
        self._buf += chunk
        events: List[Tuple[str, str]] = []
        while True:
            idx = self._buf.find("\n")
            if idx < 0:
                break
            line = self._buf[:idx]
            self._buf = self._buf[idx + 1 :]
            if line.endswith("\r"):
                line = line[:-1]
            events.extend(self._process_line(line))
        return events

    def flush(self) -> List[Tuple[str, str]]:
        events: List[Tuple[str, str]] = []
        if self._buf:
            line = self._buf
            self._buf = ""
            if line.endswith("\r"):
                line = line[:-1]
            events.extend(self._process_line(line))
        events.extend(self._process_line(""))
        return events

    def _process_line(self, line: str) -> List[Tuple[str, str]]:
        if line == "":
            if not self._data_lines and self._event_name is None:
                return []
            name = self._event_name or "message"
            data = "\n".join(self._data_lines)
            self._event_name = None
            self._data_lines = []
            if data.strip():
                return [(name, data)]
            return []
        if line.startswith(":"):
            return []
        field, sep, value = line.partition(":")
        if sep and value.startswith(" "):
            value = value[1:]
        if field == "event":
            self._event_name = value
        elif field == "data":
            self._data_lines.append(value)
        return []


def _loads(data: str) -> Any:
    try:
        return json.loads(data)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _pick(mapping: Dict[str, Any], camel: str, snake: str) -> Any:
    if camel in mapping:
        return mapping[camel]
    return mapping.get(snake)


def _dumps(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return "{}"


def _sse_frame(event_name: Optional[str], payload: Any) -> str:
    data = _dumps(payload)
    if event_name:
        return f"event: {event_name}\ndata: {data}\n\n"
    return f"data: {data}\n\n"


# ---------------------------------------------------------------------------
# Usage helpers (wire usage dicts -> canonical usage dicts)
# ---------------------------------------------------------------------------


def _usage_from_anthropic(raw: Dict[str, Any]) -> Dict[str, Any]:
    usage: Dict[str, Any] = {}
    for key in (
        "input_tokens",
        "output_tokens",
        "cache_read_input_tokens",
        "cache_creation_input_tokens",
    ):
        value = raw.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            usage[key] = value
    return usage


def _usage_from_openai_chat(raw: Dict[str, Any]) -> Dict[str, Any]:
    prompt = _as_int(raw.get("prompt_tokens"))
    details = raw.get("prompt_tokens_details")
    cached = _as_int(details.get("cached_tokens")) if isinstance(details, dict) else 0
    if not cached:
        cached = _as_int(raw.get("cached_tokens"))
    cached = max(0, min(cached, prompt))
    usage: Dict[str, Any] = {
        "input_tokens": max(prompt - cached, 0),
        "output_tokens": _as_int(raw.get("completion_tokens")),
    }
    if cached:
        usage["cache_read_input_tokens"] = cached
    return usage


def _usage_from_responses(raw: Dict[str, Any]) -> Dict[str, Any]:
    total_input = _as_int(raw.get("input_tokens"))
    details = raw.get("input_tokens_details")
    cached = _as_int(details.get("cached_tokens")) if isinstance(details, dict) else 0
    cached = max(0, min(cached, total_input))
    usage: Dict[str, Any] = {
        "input_tokens": max(total_input - cached, 0),
        "output_tokens": _as_int(raw.get("output_tokens")),
    }
    if cached:
        usage["cache_read_input_tokens"] = cached
    return usage


def _usage_from_gemini(raw: Dict[str, Any]) -> Dict[str, Any]:
    prompt = _as_int(_pick(raw, "promptTokenCount", "prompt_token_count"))
    cached = _as_int(
        _pick(raw, "cachedContentTokenCount", "cached_content_token_count")
    )
    cached = max(0, min(cached, prompt))
    output_value = _pick(raw, "candidatesTokenCount", "candidates_token_count")
    if output_value is None:
        total = _as_int(_pick(raw, "totalTokenCount", "total_token_count"))
        output = max(total - prompt, 0)
    else:
        output = _as_int(output_value)
    usage: Dict[str, Any] = {
        "input_tokens": max(prompt - cached, 0),
        "output_tokens": output,
    }
    if cached:
        usage["cache_read_input_tokens"] = cached
    return usage


def _canonical_usage_parts(usage: Dict[str, Any]) -> Dict[str, int]:
    return {
        "input_tokens": _as_int(usage.get("input_tokens")),
        "output_tokens": _as_int(usage.get("output_tokens")),
        "cache_read_input_tokens": _as_int(usage.get("cache_read_input_tokens")),
        "cache_creation_input_tokens": _as_int(
            usage.get("cache_creation_input_tokens")
        ),
    }


def _anthropic_usage_payload(usage: Dict[str, Any]) -> Dict[str, Any]:
    parts = _canonical_usage_parts(usage)
    payload: Dict[str, Any] = {
        "input_tokens": parts["input_tokens"],
        "output_tokens": parts["output_tokens"],
    }
    if parts["cache_read_input_tokens"]:
        payload["cache_read_input_tokens"] = parts["cache_read_input_tokens"]
    if parts["cache_creation_input_tokens"]:
        payload["cache_creation_input_tokens"] = parts["cache_creation_input_tokens"]
    return payload


def _openai_chat_usage_payload(usage: Dict[str, Any]) -> Dict[str, Any]:
    parts = _canonical_usage_parts(usage)
    prompt = (
        parts["input_tokens"]
        + parts["cache_read_input_tokens"]
        + parts["cache_creation_input_tokens"]
    )
    output = parts["output_tokens"]
    payload: Dict[str, Any] = {
        "prompt_tokens": prompt,
        "completion_tokens": output,
        "total_tokens": prompt + output,
    }
    if parts["cache_read_input_tokens"]:
        payload["prompt_tokens_details"] = {
            "cached_tokens": parts["cache_read_input_tokens"]
        }
    return payload


def _responses_usage_payload(usage: Dict[str, Any]) -> Dict[str, Any]:
    parts = _canonical_usage_parts(usage)
    prompt = (
        parts["input_tokens"]
        + parts["cache_read_input_tokens"]
        + parts["cache_creation_input_tokens"]
    )
    output = parts["output_tokens"]
    payload: Dict[str, Any] = {
        "input_tokens": prompt,
        "output_tokens": output,
        "total_tokens": prompt + output,
    }
    if parts["cache_read_input_tokens"]:
        payload["input_tokens_details"] = {
            "cached_tokens": parts["cache_read_input_tokens"]
        }
    return payload


def _gemini_usage_payload(usage: Dict[str, Any]) -> Dict[str, Any]:
    parts = _canonical_usage_parts(usage)
    prompt = (
        parts["input_tokens"]
        + parts["cache_read_input_tokens"]
        + parts["cache_creation_input_tokens"]
    )
    output = parts["output_tokens"]
    payload: Dict[str, Any] = {
        "promptTokenCount": prompt,
        "candidatesTokenCount": output,
        "totalTokenCount": prompt + output,
    }
    if parts["cache_read_input_tokens"]:
        payload["cachedContentTokenCount"] = parts["cache_read_input_tokens"]
    return payload


def _parse_tool_args(raw: str) -> Dict[str, Any]:
    text = (raw or "").strip()
    if not text:
        return {}
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return {"result": text}
    return value if isinstance(value, dict) else {"result": value}


# ---------------------------------------------------------------------------
# Canonical stream event constructors
# ---------------------------------------------------------------------------


def start_event(
    id: str = "",
    model: str = "",
    created_at: Optional[int] = None,
) -> Dict[str, Any]:
    return {
        "type": "start",
        "id": str(id or ""),
        "model": str(model or ""),
        "created_at": created_at if isinstance(created_at, int) else None,
    }


def usage_event(usage: Dict[str, Any]) -> Dict[str, Any]:
    return {"type": "usage", "usage": dict(usage)}


def stop_event(
    stop_reason: str = "end_turn", stop_sequence: Optional[str] = None
) -> Dict[str, Any]:
    return {
        "type": "stop",
        "stop_reason": stop_reason,
        "stop_sequence": stop_sequence,
    }


def error_event(
    status: int = 500, message: str = "gateway error", code: Optional[str] = None
) -> Dict[str, Any]:
    return {
        "type": "error",
        "status": _as_int(status, 500),
        "message": str(message or "gateway error"),
        "code": code,
    }


# ---------------------------------------------------------------------------
# Stream parsers (wire SSE -> canonical events)
# ---------------------------------------------------------------------------


class StreamParser:
    format = ""

    def __init__(self) -> None:
        self.sse = SSEBuffer()
        self.finished = False

    def feed(self, chunk: str) -> List[Dict[str, Any]]:
        events: List[Dict[str, Any]] = []
        for name, data in self.sse.feed(chunk):
            events.extend(self.handle(name, data))
        return events

    def finish(self) -> List[Dict[str, Any]]:
        if self.finished:
            return []
        self.finished = True
        events: List[Dict[str, Any]] = []
        for name, data in self.sse.flush():
            events.extend(self.handle(name, data))
        events.extend(self.finalize())
        return events

    def handle(self, name: str, data: str) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def finalize(self) -> List[Dict[str, Any]]:
        return []


class AnthropicStreamParser(StreamParser):
    format = "anthropic_messages"

    def __init__(self) -> None:
        super().__init__()
        self._started = False
        self._stopped = False
        self._done = False
        self._tool_ids: Dict[int, str] = {}
        self._closed_tools: set = set()

    def handle(self, name: str, data: str) -> List[Dict[str, Any]]:
        payload = _loads(data)
        if not isinstance(payload, dict):
            return []
        kind = payload.get("type") or name
        events: List[Dict[str, Any]] = []
        if kind == "message_start":
            message = payload.get("message") if isinstance(payload.get("message"), dict) else {}
            self._started = True
            events.append(
                start_event(
                    str(message.get("id") or ""),
                    str(message.get("model") or ""),
                )
            )
            usage = message.get("usage")
            if isinstance(usage, dict) and usage:
                events.append(usage_event(_usage_from_anthropic(usage)))
        elif kind == "content_block_start":
            index = _as_int(payload.get("index"), 0)
            block = payload.get("content_block") if isinstance(payload.get("content_block"), dict) else {}
            btype = block.get("type")
            if btype == "tool_use":
                tool_id = str(block.get("id") or f"toolu_{index}")
                self._tool_ids[index] = tool_id
                events.append(
                    {
                        "type": "tool_use_start",
                        "id": tool_id,
                        "name": str(block.get("name") or ""),
                    }
                )
                initial = block.get("input")
                if isinstance(initial, dict) and initial:
                    events.append(
                        {
                            "type": "tool_use_delta",
                            "id": tool_id,
                            "arguments_delta": _dumps(initial),
                        }
                    )
        elif kind == "content_block_delta":
            index = _as_int(payload.get("index"), 0)
            delta = payload.get("delta") if isinstance(payload.get("delta"), dict) else {}
            dtype = delta.get("type")
            if dtype == "text_delta":
                events.append(
                    {"type": "text_delta", "text": str(delta.get("text") or "")}
                )
            elif dtype == "thinking_delta":
                events.append(
                    {
                        "type": "thinking_delta",
                        "text": str(delta.get("thinking") or ""),
                    }
                )
            elif dtype == "input_json_delta":
                tool_id = self._tool_ids.get(index)
                if tool_id is None:
                    tool_id = f"toolu_{index}"
                    self._tool_ids[index] = tool_id
                    events.append(
                        {"type": "tool_use_start", "id": tool_id, "name": ""}
                    )
                partial = delta.get("partial_json")
                if partial:
                    events.append(
                        {
                            "type": "tool_use_delta",
                            "id": tool_id,
                            "arguments_delta": str(partial),
                        }
                    )
        elif kind == "content_block_stop":
            index = _as_int(payload.get("index"), 0)
            tool_id = self._tool_ids.get(index)
            if tool_id is not None and tool_id not in self._closed_tools:
                self._closed_tools.add(tool_id)
                events.append({"type": "tool_use_stop", "id": tool_id})
        elif kind == "message_delta":
            delta = payload.get("delta") if isinstance(payload.get("delta"), dict) else {}
            usage = payload.get("usage")
            if isinstance(usage, dict) and usage:
                events.append(usage_event(_usage_from_anthropic(usage)))
            stop_reason = delta.get("stop_reason")
            if stop_reason and not self._stopped:
                self._stopped = True
                events.append(
                    stop_event(
                        anthropic_messages._STOP_TO_CANONICAL.get(
                            stop_reason, "end_turn"
                        ),
                        delta.get("stop_sequence"),
                    )
                )
        elif kind == "message_stop":
            if not self._done:
                self._done = True
                events.append({"type": "done"})
        elif kind == "error":
            error = payload.get("error") if isinstance(payload.get("error"), dict) else payload
            error_type = str(error.get("type") or "")
            status = 529 if "overload" in error_type else 500
            events.append(
                error_event(
                    status,
                    str(error.get("message") or "upstream error"),
                    error_type or None,
                )
            )
            self._done = True
        return events

    def finalize(self) -> List[Dict[str, Any]]:
        events: List[Dict[str, Any]] = []
        if self._started and not self._done:
            if not self._stopped:
                events.append(stop_event("end_turn", None))
            events.append({"type": "done"})
        return events


class OpenAIChatStreamParser(StreamParser):
    format = "openai_chat"

    def __init__(self) -> None:
        super().__init__()
        self._started = False
        self._stopped = False
        self._done = False
        self._failed = False
        self._tools_by_index: Dict[int, str] = {}

    def handle(self, name: str, data: str) -> List[Dict[str, Any]]:
        text = data.strip()
        events: List[Dict[str, Any]] = []
        if text == "[DONE]":
            if not self._done:
                if self._started and not self._stopped:
                    self._stopped = True
                    events.append(stop_event("end_turn", None))
                self._done = True
                events.append({"type": "done"})
            return events
        payload = _loads(text)
        if not isinstance(payload, dict):
            return events
        if isinstance(payload.get("error"), dict):
            error = payload["error"]
            status = _as_int(error.get("status"), 0)
            if status < 400 or status > 599:
                error_type = str(error.get("type") or "")
                if "rate" in error_type:
                    status = 429
                elif "auth" in error_type:
                    status = 401
                else:
                    status = 500
            events.append(
                error_event(
                    status,
                    str(error.get("message") or "upstream error"),
                    error.get("code") or error.get("type"),
                )
            )
            self._done = True
            self._failed = True
            return events
        if not self._started:
            self._started = True
            created = payload.get("created")
            events.append(
                start_event(
                    str(payload.get("id") or ""),
                    str(payload.get("model") or ""),
                    created if isinstance(created, int) else None,
                )
            )
        finish_reason: Optional[str] = None
        choices = payload.get("choices")
        if isinstance(choices, list):
            for choice in choices[:1]:
                if not isinstance(choice, dict):
                    continue
                delta = choice.get("delta") if isinstance(choice.get("delta"), dict) else {}
                reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                if isinstance(reasoning, str) and reasoning:
                    events.append({"type": "thinking_delta", "text": reasoning})
                content = delta.get("content")
                if isinstance(content, str) and content:
                    events.append({"type": "text_delta", "text": content})
                tool_calls = delta.get("tool_calls")
                if isinstance(tool_calls, list):
                    for call in tool_calls:
                        if not isinstance(call, dict):
                            continue
                        index = _as_int(call.get("index"), 0)
                        function = (
                            call.get("function")
                            if isinstance(call.get("function"), dict)
                            else {}
                        )
                        tool_id = self._tools_by_index.get(index)
                        if tool_id is None:
                            tool_id = str(call.get("id") or f"call_{index}")
                            self._tools_by_index[index] = tool_id
                            events.append(
                                {
                                    "type": "tool_use_start",
                                    "id": tool_id,
                                    "name": str(function.get("name") or ""),
                                }
                            )
                        arguments = function.get("arguments")
                        if isinstance(arguments, str) and arguments:
                            events.append(
                                {
                                    "type": "tool_use_delta",
                                    "id": tool_id,
                                    "arguments_delta": arguments,
                                }
                            )
                if choice.get("finish_reason") is not None:
                    finish_reason = str(choice.get("finish_reason"))
        usage = payload.get("usage")
        if isinstance(usage, dict) and usage:
            events.append(usage_event(_usage_from_openai_chat(usage)))
        if finish_reason is not None and not self._stopped:
            self._stopped = True
            events.append(
                stop_event(
                    openai_chat._STOP_TO_CANONICAL.get(finish_reason, "other"),
                    None,
                )
            )
        return events

    def finalize(self) -> List[Dict[str, Any]]:
        events: List[Dict[str, Any]] = []
        if self._started and not self._done and not self._failed:
            if not self._stopped:
                self._stopped = True
                events.append(stop_event("end_turn", None))
            self._done = True
            events.append({"type": "done"})
        return events


class OpenAIResponsesStreamParser(StreamParser):
    format = "openai_responses"

    def __init__(self) -> None:
        super().__init__()
        self._started = False
        self._stopped = False
        self._done = False
        self._failed = False
        self._saw_output = False
        self._call_ids: Dict[str, str] = {}
        self._closed_tools: set = set()

    def _start(self, response: Dict[str, Any]) -> List[Dict[str, Any]]:
        if self._started:
            return []
        self._started = True
        created = response.get("created_at")
        return [
            start_event(
                str(response.get("id") or ""),
                str(response.get("model") or ""),
                created if isinstance(created, int) else None,
            )
        ]

    def handle(self, name: str, data: str) -> List[Dict[str, Any]]:
        payload = _loads(data)
        if not isinstance(payload, dict):
            return []
        etype = payload.get("type") or name
        events: List[Dict[str, Any]] = []
        if etype in ("response.created", "response.in_progress"):
            response = (
                payload.get("response")
                if isinstance(payload.get("response"), dict)
                else {}
            )
            events.extend(self._start(response))
        elif etype == "response.output_item.added":
            item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
            if item.get("type") in ("function_call", "custom_tool_call"):
                item_id = str(item.get("id") or payload.get("output_index") or "")
                call_id = str(item.get("call_id") or item_id)
                if item_id:
                    self._call_ids[item_id] = call_id
                self._saw_output = True
                events.append(
                    {
                        "type": "tool_use_start",
                        "id": call_id,
                        "name": str(item.get("name") or ""),
                    }
                )
        elif etype == "response.output_text.delta":
            delta = payload.get("delta")
            if isinstance(delta, str) and delta:
                self._saw_output = True
                events.append({"type": "text_delta", "text": delta})
        elif etype in (
            "response.reasoning_summary_text.delta",
            "response.reasoning_text.delta",
        ):
            delta = payload.get("delta")
            if isinstance(delta, str) and delta:
                self._saw_output = True
                events.append({"type": "thinking_delta", "text": delta})
        elif etype == "response.function_call_arguments.delta":
            item_id = str(payload.get("item_id") or "")
            call_id = self._call_ids.get(item_id) or str(
                payload.get("call_id") or item_id
            )
            delta = payload.get("delta")
            if isinstance(delta, str) and delta:
                self._saw_output = True
                events.append(
                    {
                        "type": "tool_use_delta",
                        "id": call_id,
                        "arguments_delta": delta,
                    }
                )
        elif etype == "response.output_item.done":
            item = payload.get("item") if isinstance(payload.get("item"), dict) else {}
            if item.get("type") in ("function_call", "custom_tool_call"):
                item_id = str(item.get("id") or "")
                call_id = str(
                    item.get("call_id") or self._call_ids.get(item_id) or item_id
                )
                if call_id and call_id not in self._closed_tools:
                    self._closed_tools.add(call_id)
                    events.append({"type": "tool_use_stop", "id": call_id})
        elif etype in ("response.completed", "response.incomplete"):
            response = (
                payload.get("response")
                if isinstance(payload.get("response"), dict)
                else {}
            )
            events.extend(self._start(response))
            if not self._saw_output:
                events.extend(self._fallback_output(response))
            usage = response.get("usage")
            if isinstance(usage, dict) and usage:
                events.append(usage_event(_usage_from_responses(usage)))
            stop_reason = self._stop_reason(etype, response)
            if not self._stopped:
                self._stopped = True
                events.append(stop_event(stop_reason, None))
            if not self._done:
                self._done = True
                events.append({"type": "done"})
        elif etype == "response.failed":
            response = (
                payload.get("response")
                if isinstance(payload.get("response"), dict)
                else {}
            )
            error = response.get("error")
            if not isinstance(error, dict):
                error = payload.get("error") if isinstance(payload.get("error"), dict) else {}
            events.append(
                error_event(
                    500,
                    str(error.get("message") or "response failed"),
                    error.get("code"),
                )
            )
            self._done = True
            self._failed = True
        elif etype == "error":
            error = payload.get("error") if isinstance(payload.get("error"), dict) else payload
            events.append(
                error_event(
                    _as_int(payload.get("status"), 500) if _as_int(payload.get("status"), 0) >= 400 else 500,
                    str(error.get("message") or "stream error"),
                    error.get("code"),
                )
            )
            self._done = True
            self._failed = True
        return events

    def _fallback_output(self, response: Dict[str, Any]) -> List[Dict[str, Any]]:
        events: List[Dict[str, Any]] = []
        output = response.get("output") if isinstance(response.get("output"), list) else []
        for item in output:
            if not isinstance(item, dict):
                continue
            kind = item.get("type")
            if kind == "message":
                content = item.get("content") if isinstance(item.get("content"), list) else []
                for part in content:
                    if isinstance(part, dict) and part.get("type") == "output_text":
                        text = str(part.get("text") or "")
                        if text:
                            events.append({"type": "text_delta", "text": text})
            elif kind in ("function_call", "custom_tool_call"):
                call_id = str(item.get("call_id") or item.get("id") or "")
                events.append(
                    {
                        "type": "tool_use_start",
                        "id": call_id,
                        "name": str(item.get("name") or ""),
                    }
                )
                arguments = item.get("arguments")
                if isinstance(arguments, str) and arguments:
                    events.append(
                        {
                            "type": "tool_use_delta",
                            "id": call_id,
                            "arguments_delta": arguments,
                        }
                    )
                events.append({"type": "tool_use_stop", "id": call_id})
            elif kind == "reasoning":
                texts: List[str] = []
                for part in item.get("summary") or []:
                    if isinstance(part, dict):
                        texts.append(str(part.get("text") or ""))
                if texts:
                    events.append({"type": "thinking_delta", "text": "".join(texts)})
        return events

    @staticmethod
    def _stop_reason(etype: str, response: Dict[str, Any]) -> str:
        status = response.get("status")
        incomplete = (
            response.get("incomplete_details")
            if isinstance(response.get("incomplete_details"), dict)
            else {}
        )
        reason = incomplete.get("reason")
        if (etype == "response.incomplete" or status == "incomplete") and reason == "max_output_tokens":
            return "max_tokens"
        if (etype == "response.incomplete" or status == "incomplete") and reason == "content_filter":
            return "content_filter"
        output = response.get("output") if isinstance(response.get("output"), list) else []
        if any(
            isinstance(item, dict)
            and item.get("type") in ("function_call", "custom_tool_call")
            for item in output
        ):
            return "tool_use"
        return "end_turn"

    def finalize(self) -> List[Dict[str, Any]]:
        events: List[Dict[str, Any]] = []
        if self._started and not self._done and not self._failed:
            if not self._stopped:
                self._stopped = True
                events.append(stop_event("end_turn", None))
            self._done = True
            events.append({"type": "done"})
        return events


class GeminiStreamParser(StreamParser):
    format = "gemini_native"

    def __init__(self) -> None:
        super().__init__()
        self._started = False
        self._stopped = False
        self._done = False
        self._failed = False
        self._saw_tool = False
        self._tool_counter = 0

    def handle(self, name: str, data: str) -> List[Dict[str, Any]]:
        text = data.strip()
        events: List[Dict[str, Any]] = []
        if text == "[DONE]":
            if not self._done:
                self._done = True
                events.append({"type": "done"})
            return events
        payload = _loads(text)
        if not isinstance(payload, dict):
            return events
        if isinstance(payload.get("error"), dict):
            error = payload["error"]
            status = _as_int(error.get("code"), 500)
            if status < 400 or status > 599:
                status = 500
            events.append(
                error_event(
                    status,
                    str(error.get("message") or "gemini error"),
                    None,
                )
            )
            self._done = True
            self._failed = True
            return events
        if not self._started:
            self._started = True
            events.append(
                start_event(
                    str(payload.get("responseId") or payload.get("response_id") or ""),
                    str(payload.get("modelVersion") or payload.get("model_version") or ""),
                )
            )
        candidates = payload.get("candidates")
        if isinstance(candidates, list):
            for candidate in candidates[:1]:
                if not isinstance(candidate, dict):
                    continue
                content = (
                    candidate.get("content")
                    if isinstance(candidate.get("content"), dict)
                    else {}
                )
                parts = content.get("parts") if isinstance(content.get("parts"), list) else []
                for part in parts:
                    if not isinstance(part, dict):
                        continue
                    fc = part.get("functionCall") or part.get("function_call")
                    if isinstance(fc, dict):
                        self._tool_counter += 1
                        tool_id = str(fc.get("id") or f"call_{self._tool_counter}")
                        args = fc.get("args") if isinstance(fc.get("args"), dict) else {}
                        events.append(
                            {
                                "type": "tool_use_start",
                                "id": tool_id,
                                "name": str(fc.get("name") or ""),
                            }
                        )
                        events.append(
                            {
                                "type": "tool_use_delta",
                                "id": tool_id,
                                "arguments_delta": _dumps(args),
                            }
                        )
                        events.append({"type": "tool_use_stop", "id": tool_id})
                        self._saw_tool = True
                        continue
                    if part.get("thought") is True and "text" in part:
                        events.append(
                            {
                                "type": "thinking_delta",
                                "text": str(part.get("text") or ""),
                            }
                        )
                        continue
                    if "text" in part:
                        events.append(
                            {"type": "text_delta", "text": str(part.get("text") or "")}
                        )
                finish = candidate.get("finishReason") or candidate.get("finish_reason")
                if finish and not self._stopped:
                    mapped = gemini_native._GEMINI_STOP_TO_CANONICAL.get(
                        str(finish).upper(), "end_turn"
                    )
                    if mapped in ("end_turn", "other") and self._saw_tool:
                        mapped = "tool_use"
                    self._stopped = True
                    events.append(stop_event(mapped, None))
        usage = payload.get("usageMetadata")
        if not isinstance(usage, dict):
            usage = payload.get("usage_metadata")
        if isinstance(usage, dict) and usage:
            events.append(usage_event(_usage_from_gemini(usage)))
        return events

    def finalize(self) -> List[Dict[str, Any]]:
        events: List[Dict[str, Any]] = []
        if self._started and not self._done and not self._failed:
            if not self._stopped:
                self._stopped = True
                events.append(stop_event("end_turn", None))
            self._done = True
            events.append({"type": "done"})
        return events


# ---------------------------------------------------------------------------
# Stream renderers (canonical events -> client SSE)
# ---------------------------------------------------------------------------


class StreamRenderer:
    client_format = ""

    def __init__(self, client_model: Optional[str] = None) -> None:
        self.client_model = client_model

    def render(self, event: Dict[str, Any]) -> str:
        raise NotImplementedError

    def finish(self) -> str:
        return ""


class AnthropicStreamRenderer(StreamRenderer):
    client_format = "anthropic_messages"

    def __init__(self, client_model: Optional[str] = None) -> None:
        super().__init__(client_model)
        self._started = False
        self._ended = False
        self._error = False
        self._saw_any = False
        self._id = "msg_gateway"
        self._model = client_model or ""
        self._block_index = -1
        self._open_kind: Optional[str] = None
        self._open_tool_id: Optional[str] = None
        self._usage: Dict[str, Any] = {}
        self._stop_reason: Optional[str] = None
        self._stop_sequence: Optional[str] = None
        self._tool_order: List[str] = []
        self._tools: Dict[str, Dict[str, Any]] = {}

    def _frame(self, event_name: str, payload: Dict[str, Any]) -> str:
        return _sse_frame(event_name, payload)

    def _ensure_start(self) -> str:
        if self._started:
            return ""
        self._started = True
        usage = _anthropic_usage_payload(self._usage)
        usage["output_tokens"] = 0
        payload = {
            "type": "message_start",
            "message": {
                "id": self._id,
                "type": "message",
                "role": "assistant",
                "model": self._model,
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": usage,
            },
        }
        return self._frame("message_start", payload)

    def _close_block(self) -> str:
        if self._open_kind is None:
            return ""
        out = self._frame(
            "content_block_stop",
            {"type": "content_block_stop", "index": self._block_index},
        )
        self._open_kind = None
        self._open_tool_id = None
        return out

    def _ensure_block(self, kind: str) -> str:
        if self._open_kind == kind and kind in ("text", "thinking"):
            return ""
        out = self._close_block()
        out += self._ensure_start()
        self._block_index += 1
        self._open_kind = kind
        block = (
            {"type": "text", "text": ""}
            if kind == "text"
            else {"type": "thinking", "thinking": ""}
        )
        out += self._frame(
            "content_block_start",
            {
                "type": "content_block_start",
                "index": self._block_index,
                "content_block": block,
            },
        )
        return out

    def _flush_tool(self, tool_id: str) -> str:
        state = self._tools.get(tool_id)
        if state is None or state.get("flushed"):
            return ""
        state["flushed"] = True
        out = self._close_block()
        out += self._ensure_start()
        self._block_index += 1
        index = self._block_index
        out += self._frame(
            "content_block_start",
            {
                "type": "content_block_start",
                "index": index,
                "content_block": {
                    "type": "tool_use",
                    "id": tool_id,
                    "name": state["name"],
                    "input": {},
                },
            },
        )
        if state["args"]:
            out += self._frame(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": index,
                    "delta": {
                        "type": "input_json_delta",
                        "partial_json": state["args"],
                    },
                },
            )
        out += self._frame(
            "content_block_stop", {"type": "content_block_stop", "index": index}
        )
        return out

    def _flush_all_tools(self) -> str:
        out = ""
        for tool_id in self._tool_order:
            out += self._flush_tool(tool_id)
        return out

    def _finalize(self) -> str:
        if self._ended:
            return ""
        self._ended = True
        out = self._close_block()
        out += self._flush_all_tools()
        out += self._ensure_start()
        stop_reason = anthropic_messages._STOP_FROM_CANONICAL.get(
            self._stop_reason or "end_turn", "end_turn"
        )
        out += self._frame(
            "message_delta",
            {
                "type": "message_delta",
                "delta": {
                    "stop_reason": stop_reason,
                    "stop_sequence": self._stop_sequence,
                },
                "usage": _anthropic_usage_payload(self._usage),
            },
        )
        out += self._frame("message_stop", {"type": "message_stop"})
        return out

    def render(self, event: Dict[str, Any]) -> str:
        if not isinstance(event, dict):
            return ""
        kind = event.get("type")
        self._saw_any = True
        if kind == "start":
            if not self._started:
                self._id = str(event.get("id") or self._id)
                self._model = self.client_model or str(event.get("model") or self._model)
                return self._ensure_start()
            return ""
        if kind == "text_delta":
            out = self._ensure_block("text")
            out += self._frame(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": self._block_index,
                    "delta": {
                        "type": "text_delta",
                        "text": str(event.get("text") or ""),
                    },
                },
            )
            return out
        if kind == "thinking_delta":
            out = self._ensure_block("thinking")
            out += self._frame(
                "content_block_delta",
                {
                    "type": "content_block_delta",
                    "index": self._block_index,
                    "delta": {
                        "type": "thinking_delta",
                        "thinking": str(event.get("text") or ""),
                    },
                },
            )
            return out
        if kind == "tool_use_start":
            tool_id = str(event.get("id") or "")
            if tool_id and tool_id not in self._tools:
                self._tools[tool_id] = {
                    "name": str(event.get("name") or ""),
                    "args": "",
                    "flushed": False,
                }
                self._tool_order.append(tool_id)
            return ""
        if kind == "tool_use_delta":
            tool_id = str(event.get("id") or "")
            state = self._tools.get(tool_id)
            if state is not None:
                state["args"] += str(event.get("arguments_delta") or "")
            return ""
        if kind == "tool_use_stop":
            return self._flush_tool(str(event.get("id") or ""))
        if kind == "usage":
            usage = event.get("usage")
            if isinstance(usage, dict):
                self._usage.update(usage)
            return ""
        if kind == "stop":
            self._stop_reason = str(event.get("stop_reason") or "end_turn")
            stop_sequence = event.get("stop_sequence")
            self._stop_sequence = stop_sequence if isinstance(stop_sequence, str) else None
            return ""
        if kind == "done":
            return self._finalize()
        if kind == "error":
            self._error = True
            self._ended = True
            payload = normalize_error(
                "anthropic_messages",
                _as_int(event.get("status"), 500),
                str(event.get("message") or "gateway error"),
                event.get("code"),
            )
            return self._frame("error", payload)
        return ""

    def finish(self) -> str:
        if self._ended or not self._saw_any:
            return ""
        return self._finalize()


class OpenAIChatStreamRenderer(StreamRenderer):
    client_format = "openai_chat"

    def __init__(self, client_model: Optional[str] = None) -> None:
        super().__init__(client_model)
        self._started = False
        self._ended = False
        self._saw_any = False
        self._id = "chatcmpl_gateway"
        self._model = client_model or ""
        self._created = 0
        self._usage: Dict[str, Any] = {}
        self._has_usage = False
        self._finish_reason: Optional[str] = None
        self._tools: Dict[str, int] = {}

    def _chunk(
        self,
        delta: Dict[str, Any],
        finish_reason: Optional[str] = None,
        usage: Optional[Dict[str, Any]] = None,
    ) -> str:
        payload: Dict[str, Any] = {
            "id": self._id,
            "object": "chat.completion.chunk",
            "created": self._created,
            "model": self._model,
            "choices": [
                {"index": 0, "delta": delta, "finish_reason": finish_reason}
            ],
        }
        if usage is not None:
            payload["usage"] = usage
        return _sse_frame(None, payload)

    def _ensure_start(self) -> str:
        if self._started:
            return ""
        self._started = True
        return self._chunk({"role": "assistant", "content": ""})

    def _finalize(self) -> str:
        if self._ended:
            return ""
        self._ended = True
        out = self._ensure_start()
        reason = openai_chat._STOP_FROM_CANONICAL.get(
            self._finish_reason or "end_turn", "stop"
        )
        usage = (
            _openai_chat_usage_payload(self._usage) if self._has_usage else None
        )
        out += self._chunk({}, finish_reason=reason, usage=usage)
        out += "data: [DONE]\n\n"
        return out

    def render(self, event: Dict[str, Any]) -> str:
        if not isinstance(event, dict):
            return ""
        kind = event.get("type")
        self._saw_any = True
        if kind == "start":
            if not self._started:
                self._id = str(event.get("id") or self._id)
                self._model = self.client_model or str(event.get("model") or self._model)
                created = event.get("created_at")
                if isinstance(created, int):
                    self._created = created
                return self._ensure_start()
            return ""
        if kind == "text_delta":
            return self._ensure_start() + self._chunk(
                {"content": str(event.get("text") or "")}
            )
        if kind == "thinking_delta":
            return self._ensure_start() + self._chunk(
                {"reasoning_content": str(event.get("text") or "")}
            )
        if kind == "tool_use_start":
            tool_id = str(event.get("id") or "")
            if tool_id in self._tools:
                return ""
            index = len(self._tools)
            self._tools[tool_id] = index
            out = self._ensure_start()
            out += self._chunk(
                {
                    "tool_calls": [
                        {
                            "index": index,
                            "id": tool_id,
                            "type": "function",
                            "function": {
                                "name": str(event.get("name") or ""),
                                "arguments": "",
                            },
                        }
                    ]
                }
            )
            return out
        if kind == "tool_use_delta":
            tool_id = str(event.get("id") or "")
            out = ""
            if tool_id not in self._tools:
                index = len(self._tools)
                self._tools[tool_id] = index
                out += self._ensure_start()
                out += self._chunk(
                    {
                        "tool_calls": [
                            {
                                "index": index,
                                "id": tool_id,
                                "type": "function",
                                "function": {"name": "", "arguments": ""},
                            }
                        ]
                    }
                )
            index = self._tools[tool_id]
            out += self._chunk(
                {
                    "tool_calls": [
                        {
                            "index": index,
                            "function": {
                                "arguments": str(
                                    event.get("arguments_delta") or ""
                                )
                            },
                        }
                    ]
                }
            )
            return out
        if kind == "tool_use_stop":
            return ""
        if kind == "usage":
            usage = event.get("usage")
            if isinstance(usage, dict):
                self._usage.update(usage)
                self._has_usage = True
            return ""
        if kind == "stop":
            self._finish_reason = str(event.get("stop_reason") or "end_turn")
            return ""
        if kind == "done":
            return self._finalize()
        if kind == "error":
            self._ended = True
            payload = normalize_error(
                "openai_chat",
                _as_int(event.get("status"), 500),
                str(event.get("message") or "gateway error"),
                event.get("code"),
            )
            return _sse_frame(None, payload)
        return ""

    def finish(self) -> str:
        if self._ended or not self._saw_any:
            return ""
        return self._finalize()


class OpenAIResponsesStreamRenderer(StreamRenderer):
    client_format = "openai_responses"

    def __init__(self, client_model: Optional[str] = None) -> None:
        super().__init__(client_model)
        self._started = False
        self._ended = False
        self._saw_any = False
        self._id = "resp_gateway"
        self._model = client_model or ""
        self._created = 0
        self._seq = 0
        self._usage: Dict[str, Any] = {}
        self._has_usage = False
        self._stop_reason: Optional[str] = None
        self._items: List[Dict[str, Any]] = []
        self._text_state: Optional[Dict[str, Any]] = None
        self._tool_states: Dict[str, Dict[str, Any]] = {}
        self._text_all: List[str] = []

    def _emit(self, etype: str, fields: Dict[str, Any]) -> str:
        self._seq += 1
        payload: Dict[str, Any] = {"type": etype, "sequence_number": self._seq}
        payload.update(fields)
        return _sse_frame(etype, payload)

    def _ensure_start(self) -> str:
        if self._started:
            return ""
        self._started = True
        response = {
            "id": self._id,
            "object": "response",
            "created_at": self._created,
            "status": "in_progress",
            "model": self._model,
            "output": [],
        }
        return self._emit("response.created", {"response": response}) + self._emit(
            "response.in_progress", {"response": response}
        )

    def _close_state(self, state: Optional[Dict[str, Any]]) -> str:
        if state is None or state.get("closed"):
            return ""
        state["closed"] = True
        item = state["item"]
        item["status"] = "completed"
        out = ""
        kind = state["kind"]
        if kind == "text":
            item["content"][0]["text"] = state["text"]
            out += self._emit(
                "response.output_text.done",
                {
                    "item_id": item["id"],
                    "output_index": state["output_index"],
                    "content_index": 0,
                    "text": state["text"],
                },
            )
        elif kind == "thinking":
            item["summary"][0]["text"] = state["text"]
            out += self._emit(
                "response.reasoning_summary_text.done",
                {
                    "item_id": item["id"],
                    "output_index": state["output_index"],
                    "summary_index": 0,
                    "text": state["text"],
                },
            )
        elif kind == "tool":
            item["arguments"] = state["args"]
            out += self._emit(
                "response.function_call_arguments.done",
                {
                    "item_id": item["id"],
                    "output_index": state["output_index"],
                    "name": state["name"],
                    "arguments": state["args"],
                },
            )
        out += self._emit(
            "response.output_item.done",
            {
                "output_index": state["output_index"],
                "item": json.loads(_dumps(item)),
            },
        )
        return out

    def _open_text_state(self, kind: str) -> str:
        if self._text_state is not None and not self._text_state.get("closed"):
            if self._text_state["kind"] == kind:
                return ""
            out = self._close_state(self._text_state)
            self._text_state = None
        else:
            out = ""
        out += self._ensure_start()
        output_index = len(self._items)
        counter = output_index + 1
        if kind == "text":
            item = {
                "id": f"msg_{counter}",
                "type": "message",
                "role": "assistant",
                "status": "in_progress",
                "content": [
                    {"type": "output_text", "text": "", "annotations": []}
                ],
            }
        else:
            item = {
                "id": f"rs_{counter}",
                "type": "reasoning",
                "status": "in_progress",
                "summary": [{"type": "summary_text", "text": ""}],
            }
        self._items.append(item)
        state = {
            "kind": kind,
            "item": item,
            "output_index": output_index,
            "text": "",
            "closed": False,
        }
        self._text_state = state
        out += self._emit(
            "response.output_item.added",
            {"output_index": output_index, "item": json.loads(_dumps(item))},
        )
        if kind == "text":
            out += self._emit(
                "response.content_part.added",
                {
                    "item_id": item["id"],
                    "output_index": output_index,
                    "content_index": 0,
                    "part": {"type": "output_text", "text": "", "annotations": []},
                },
            )
        return out

    def _open_tool_state(self, tool_id: str, name: str) -> str:
        existing = self._tool_states.get(tool_id)
        if existing is not None and not existing.get("closed"):
            if not existing["name"] and name:
                existing["name"] = name
            return ""
        if existing is not None and existing.get("closed"):
            return ""
        out = ""
        if self._text_state is not None and not self._text_state.get("closed"):
            out += self._close_state(self._text_state)
            self._text_state = None
        out += self._ensure_start()
        output_index = len(self._items)
        counter = output_index + 1
        item = {
            "id": f"fc_{counter}",
            "type": "function_call",
            "call_id": tool_id,
            "name": name,
            "arguments": "",
            "status": "in_progress",
        }
        self._items.append(item)
        state = {
            "kind": "tool",
            "item": item,
            "output_index": output_index,
            "call_id": tool_id,
            "name": name,
            "args": "",
            "closed": False,
        }
        self._tool_states[tool_id] = state
        out += self._emit(
            "response.output_item.added",
            {"output_index": output_index, "item": json.loads(_dumps(item))},
        )
        return out

    def _close_all(self) -> str:
        out = ""
        if self._text_state is not None and not self._text_state.get("closed"):
            out += self._close_state(self._text_state)
        self._text_state = None
        states = sorted(
            self._tool_states.values(), key=lambda s: s["output_index"]
        )
        for state in states:
            out += self._close_state(state)
        return out

    def _finalize(self) -> str:
        if self._ended:
            return ""
        self._ended = True
        out = self._ensure_start()
        out += self._close_all()
        stop_reason = self._stop_reason or "end_turn"
        status = "completed"
        incomplete_details: Optional[Dict[str, Any]] = None
        if stop_reason == "max_tokens":
            status = "incomplete"
            incomplete_details = {"reason": "max_output_tokens"}
        elif stop_reason == "content_filter":
            status = "incomplete"
            incomplete_details = {"reason": "content_filter"}
        response: Dict[str, Any] = {
            "id": self._id,
            "object": "response",
            "created_at": self._created,
            "status": status,
            "model": self._model,
            "output": json.loads(_dumps(self._items)),
            "output_text": "".join(self._text_all),
        }
        if self._has_usage:
            response["usage"] = _responses_usage_payload(self._usage)
        if incomplete_details is not None:
            response["incomplete_details"] = incomplete_details
        out += self._emit("response.completed", {"response": response})
        return out

    def render(self, event: Dict[str, Any]) -> str:
        if not isinstance(event, dict):
            return ""
        kind = event.get("type")
        self._saw_any = True
        if kind == "start":
            if not self._started:
                self._id = str(event.get("id") or self._id)
                self._model = self.client_model or str(event.get("model") or self._model)
                created = event.get("created_at")
                if isinstance(created, int):
                    self._created = created
                return self._ensure_start()
            return ""
        if kind == "text_delta":
            text = str(event.get("text") or "")
            out = self._open_text_state("text")
            state = self._text_state
            assert state is not None
            state["text"] += text
            self._text_all.append(text)
            item = state["item"]
            item["content"][0]["text"] = state["text"]
            out += self._emit(
                "response.output_text.delta",
                {
                    "item_id": item["id"],
                    "output_index": state["output_index"],
                    "content_index": 0,
                    "delta": text,
                },
            )
            return out
        if kind == "thinking_delta":
            text = str(event.get("text") or "")
            out = self._open_text_state("thinking")
            state = self._text_state
            assert state is not None
            state["text"] += text
            item = state["item"]
            item["summary"][0]["text"] = state["text"]
            out += self._emit(
                "response.reasoning_summary_text.delta",
                {
                    "item_id": item["id"],
                    "output_index": state["output_index"],
                    "summary_index": 0,
                    "delta": text,
                },
            )
            return out
        if kind == "tool_use_start":
            tool_id = str(event.get("id") or "")
            return self._open_tool_state(tool_id, str(event.get("name") or ""))
        if kind == "tool_use_delta":
            tool_id = str(event.get("id") or "")
            out = ""
            if tool_id not in self._tool_states:
                out += self._open_tool_state(tool_id, "")
            state = self._tool_states.get(tool_id)
            if state is None or state.get("closed"):
                return out
            delta = str(event.get("arguments_delta") or "")
            state["args"] += delta
            state["item"]["arguments"] = state["args"]
            out += self._emit(
                "response.function_call_arguments.delta",
                {
                    "item_id": state["item"]["id"],
                    "output_index": state["output_index"],
                    "delta": delta,
                },
            )
            return out
        if kind == "tool_use_stop":
            state = self._tool_states.get(str(event.get("id") or ""))
            return self._close_state(state)
        if kind == "usage":
            usage = event.get("usage")
            if isinstance(usage, dict):
                self._usage.update(usage)
                self._has_usage = True
            return ""
        if kind == "stop":
            self._stop_reason = str(event.get("stop_reason") or "end_turn")
            return ""
        if kind == "done":
            return self._finalize()
        if kind == "error":
            self._ended = True
            error = normalize_error(
                "openai_responses",
                _as_int(event.get("status"), 500),
                str(event.get("message") or "gateway error"),
                event.get("code"),
            ).get("error", {})
            payload: Dict[str, Any] = {
                "code": error.get("code"),
                "message": error.get("message"),
                "param": None,
            }
            return self._emit("error", payload)
        return ""

    def finish(self) -> str:
        if self._ended or not self._saw_any:
            return ""
        return self._finalize()


class GeminiStreamRenderer(StreamRenderer):
    client_format = "gemini_native"

    def __init__(self, client_model: Optional[str] = None) -> None:
        super().__init__(client_model)
        self._started = False
        self._ended = False
        self._saw_any = False
        self._id = ""
        self._model = client_model or ""
        self._usage: Dict[str, Any] = {}
        self._has_usage = False
        self._finish_reason: Optional[str] = None
        self._tool_order: List[str] = []
        self._tools: Dict[str, Dict[str, Any]] = {}
        self._flushed: set = set()

    def _chunk(self, payload: Dict[str, Any]) -> str:
        if self._model:
            payload["modelVersion"] = self._model
        if self._id:
            payload["responseId"] = self._id
        return _sse_frame(None, payload)

    def _take_tool_parts(self) -> List[Dict[str, Any]]:
        parts: List[Dict[str, Any]] = []
        for tool_id in self._tool_order:
            if tool_id in self._flushed:
                continue
            self._flushed.add(tool_id)
            state = self._tools[tool_id]
            parts.append(
                {
                    "functionCall": {
                        "name": state["name"],
                        "args": _parse_tool_args(state["args"]),
                    }
                }
            )
        return parts

    def _render_content(self, parts: List[Dict[str, Any]]) -> str:
        self._started = True
        return self._chunk(
            {
                "candidates": [
                    {
                        "content": {"role": "model", "parts": parts},
                        "index": 0,
                    }
                ]
            }
        )

    def _finalize(self) -> str:
        if self._ended:
            return ""
        self._ended = True
        parts = self._take_tool_parts()
        candidate: Dict[str, Any] = {
            "finishReason": self._finish_reason or "STOP",
            "index": 0,
        }
        if parts:
            candidate["content"] = {"role": "model", "parts": parts}
        payload: Dict[str, Any] = {"candidates": [candidate]}
        if self._has_usage:
            payload["usageMetadata"] = _gemini_usage_payload(self._usage)
        return self._chunk(payload)

    def render(self, event: Dict[str, Any]) -> str:
        if not isinstance(event, dict):
            return ""
        kind = event.get("type")
        self._saw_any = True
        if kind == "start":
            if not self._started:
                if not self._id:
                    self._id = str(event.get("id") or "")
                if not self.client_model:
                    self._model = str(event.get("model") or self._model)
            return ""
        if kind == "text_delta":
            parts = self._take_tool_parts()
            parts.append({"text": str(event.get("text") or "")})
            return self._render_content(parts)
        if kind == "thinking_delta":
            parts = self._take_tool_parts()
            parts.append({"text": str(event.get("text") or ""), "thought": True})
            return self._render_content(parts)
        if kind == "tool_use_start":
            tool_id = str(event.get("id") or "")
            if tool_id and tool_id not in self._tools:
                self._tools[tool_id] = {
                    "name": str(event.get("name") or ""),
                    "args": "",
                }
                self._tool_order.append(tool_id)
            return ""
        if kind == "tool_use_delta":
            tool_id = str(event.get("id") or "")
            state = self._tools.get(tool_id)
            if state is None:
                state = {"name": "", "args": ""}
                self._tools[tool_id] = state
                self._tool_order.append(tool_id)
            state["args"] += str(event.get("arguments_delta") or "")
            return ""
        if kind == "tool_use_stop":
            return ""
        if kind == "usage":
            usage = event.get("usage")
            if isinstance(usage, dict):
                self._usage.update(usage)
                self._has_usage = True
            return ""
        if kind == "stop":
            self._finish_reason = gemini_native._STOP_FROM_CANONICAL.get(
                str(event.get("stop_reason") or "end_turn"), "STOP"
            )
            return ""
        if kind == "done":
            return self._finalize()
        if kind == "error":
            self._ended = True
            payload = normalize_error(
                "gemini_native",
                _as_int(event.get("status"), 500),
                str(event.get("message") or "gateway error"),
                event.get("code"),
            )
            return self._chunk(payload)
        return ""

    def finish(self) -> str:
        if self._ended or not self._saw_any:
            return ""
        return self._finalize()


# ---------------------------------------------------------------------------
# Converter wiring
# ---------------------------------------------------------------------------

PARSERS = {
    AnthropicStreamParser.format: AnthropicStreamParser,
    OpenAIChatStreamParser.format: OpenAIChatStreamParser,
    OpenAIResponsesStreamParser.format: OpenAIResponsesStreamParser,
    GeminiStreamParser.format: GeminiStreamParser,
}

RENDERERS = {
    AnthropicStreamRenderer.client_format: AnthropicStreamRenderer,
    OpenAIChatStreamRenderer.client_format: OpenAIChatStreamRenderer,
    OpenAIResponsesStreamRenderer.client_format: OpenAIResponsesStreamRenderer,
    GeminiStreamRenderer.client_format: GeminiStreamRenderer,
}


class StreamConverter:
    """Translate an upstream SSE stream into the client's SSE dialect."""

    def __init__(
        self,
        client_format: str,
        upstream_format: str,
        *,
        client_model: Optional[str] = None,
    ) -> None:
        adapter_for(client_format)
        adapter_for(upstream_format)
        parser_cls = PARSERS.get(upstream_format)
        renderer_cls = RENDERERS.get(client_format)
        if parser_cls is None or renderer_cls is None:
            raise UnknownFormatError(upstream_format)
        self.client_format = client_format
        self.upstream_format = upstream_format
        self.parser = parser_cls()
        self.renderer = renderer_cls(client_model=client_model)
        self.usage: Dict[str, Any] = {}
        self.stop_reason: Optional[str] = None
        self.response_id = ""
        self.response_model = ""

    def _observe(self, event: Dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "start":
            if event.get("id"):
                self.response_id = str(event["id"])
            if event.get("model"):
                self.response_model = str(event["model"])
        elif kind == "usage":
            usage = event.get("usage")
            if isinstance(usage, dict):
                self.usage.update(usage)
        elif kind == "stop":
            self.stop_reason = str(event.get("stop_reason") or "end_turn")

    def feed(self, chunk: str) -> str:
        pieces: List[str] = []
        for event in self.parser.feed(chunk):
            self._observe(event)
            pieces.append(self.renderer.render(event))
        return "".join(pieces)

    def finish(self) -> str:
        pieces: List[str] = []
        for event in self.parser.finish():
            self._observe(event)
            pieces.append(self.renderer.render(event))
        pieces.append(self.renderer.finish())
        return "".join(pieces)


def events_to_response(
    events: List[Dict[str, Any]], *, model: str = ""
) -> Dict[str, Any]:
    """Fold canonical stream events into a canonical non-streaming response."""
    content: List[Dict[str, Any]] = []
    tool_states: Dict[str, Dict[str, Any]] = {}
    usage: Dict[str, Any] = {}
    stop_reason = "end_turn"
    stop_sequence: Optional[str] = None
    response_id = ""
    response_model = model
    created_at: Optional[int] = None
    for event in events:
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "start":
            response_id = str(event.get("id") or response_id)
            if event.get("model"):
                response_model = str(event["model"])
            if isinstance(event.get("created_at"), int):
                created_at = event["created_at"]
        elif kind == "text_delta":
            text = str(event.get("text") or "")
            if content and content[-1].get("type") == "text":
                content[-1]["text"] += text
            else:
                content.append({"type": "text", "text": text})
        elif kind == "thinking_delta":
            text = str(event.get("text") or "")
            if content and content[-1].get("type") == "thinking":
                content[-1]["text"] += text
            else:
                content.append({"type": "thinking", "text": text})
        elif kind == "tool_use_start":
            tool_id = str(event.get("id") or "")
            state = {"index": len(content), "args": ""}
            tool_states[tool_id] = state
            content.append(
                {
                    "type": "tool_use",
                    "id": tool_id,
                    "name": str(event.get("name") or ""),
                    "input": {},
                }
            )
        elif kind == "tool_use_delta":
            tool_id = str(event.get("id") or "")
            state = tool_states.get(tool_id)
            if state is not None:
                state["args"] += str(event.get("arguments_delta") or "")
        elif kind == "usage":
            update = event.get("usage")
            if isinstance(update, dict):
                usage.update(update)
        elif kind == "stop":
            stop_reason = str(event.get("stop_reason") or "end_turn")
            sequence = event.get("stop_sequence")
            stop_sequence = sequence if isinstance(sequence, str) else None
    for state in tool_states.values():
        raw = state["args"]
        parsed: Dict[str, Any] = {}
        if raw.strip():
            try:
                value = json.loads(raw)
            except (TypeError, ValueError):
                value = None
            if isinstance(value, dict):
                parsed = value
        content[state["index"]]["input"] = parsed
    normalized_usage: Dict[str, Any] = {
        "input_tokens": _as_int(usage.get("input_tokens")),
        "output_tokens": _as_int(usage.get("output_tokens")),
    }
    for key in ("cache_read_input_tokens", "cache_creation_input_tokens"):
        if usage.get(key):
            normalized_usage[key] = _as_int(usage.get(key))
    response: Dict[str, Any] = {
        "id": response_id,
        "model": response_model,
        "created_at": created_at,
        "role": "assistant",
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": stop_sequence,
        "usage": normalized_usage,
        "extra": {},
    }
    return response


def response_to_events(canonical: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Expand a canonical non-streaming response into canonical stream events."""
    canonical = canonical if isinstance(canonical, dict) else {}
    events: List[Dict[str, Any]] = [
        {
            "type": "start",
            "id": str(canonical.get("id") or ""),
            "model": str(canonical.get("model") or ""),
            "created_at": canonical.get("created_at")
            if isinstance(canonical.get("created_at"), int)
            else None,
        }
    ]
    for block in canonical.get("content") or []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "thinking":
            events.append(
                {"type": "thinking_delta", "text": str(block.get("text") or "")}
            )
        elif kind == "text":
            events.append({"type": "text_delta", "text": str(block.get("text") or "")})
        elif kind == "tool_use":
            tool_id = str(block.get("id") or "")
            events.append(
                {
                    "type": "tool_use_start",
                    "id": tool_id,
                    "name": str(block.get("name") or ""),
                }
            )
            events.append(
                {
                    "type": "tool_use_delta",
                    "id": tool_id,
                    "arguments_delta": _dumps(block.get("input") or {}),
                }
            )
            events.append({"type": "tool_use_stop", "id": tool_id})
    usage = canonical.get("usage")
    if isinstance(usage, dict) and (
        usage.get("input_tokens")
        or usage.get("output_tokens")
        or usage.get("cache_read_input_tokens")
        or usage.get("cache_creation_input_tokens")
    ):
        events.append(usage_event(usage))
    events.append(
        stop_event(str(canonical.get("stop_reason") or "end_turn"), canonical.get("stop_sequence"))
    )
    events.append({"type": "done"})
    return events


def create_stream_converter(
    client_format: str,
    upstream_format: str,
    *,
    client_model: Optional[str] = None,
) -> StreamConverter:
    return StreamConverter(
        client_format,
        upstream_format,
        client_model=client_model,
    )


__all__ = [
    "AnthropicStreamParser",
    "AnthropicStreamRenderer",
    "GeminiStreamParser",
    "GeminiStreamRenderer",
    "OpenAIChatStreamParser",
    "OpenAIChatStreamRenderer",
    "OpenAIResponsesStreamParser",
    "OpenAIResponsesStreamRenderer",
    "PARSERS",
    "RENDERERS",
    "SSEBuffer",
    "StreamConverter",
    "StreamParser",
    "StreamRenderer",
    "create_stream_converter",
    "error_event",
    "events_to_response",
    "response_to_events",
    "start_event",
    "stop_event",
    "usage_event",
]
