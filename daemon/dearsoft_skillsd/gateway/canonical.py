"""Canonical request/response helpers shared by Gateway v2 converters.

All converters translate their wire format into plain dicts so the routing
pipeline can inspect, map models, apply rectifiers and record usage without
depending on any specific vendor SDK.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Optional

FORMATS = ("anthropic_messages", "openai_chat", "openai_responses", "gemini_native")

STOP_REASONS = (
    "end_turn",
    "max_tokens",
    "stop_sequence",
    "tool_use",
    "content_filter",
    "other",
)


def text_block(text: Any) -> Dict[str, Any]:
    return {"type": "text", "text": "" if text is None else str(text)}


def image_block_base64(media_type: str, data: str) -> Dict[str, Any]:
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": media_type, "data": data},
    }


def image_block_url(url: str) -> Dict[str, Any]:
    return {"type": "image", "source": {"type": "url", "url": url}}


def thinking_block(text: Any, signature: Optional[str] = None) -> Dict[str, Any]:
    block: Dict[str, Any] = {"type": "thinking", "text": "" if text is None else str(text)}
    if signature:
        block["signature"] = signature
    return block


def tool_use_block(tool_id: Any, name: Any, tool_input: Any) -> Dict[str, Any]:
    return {
        "type": "tool_use",
        "id": "" if tool_id is None else str(tool_id),
        "name": "" if name is None else str(name),
        "input": tool_input if isinstance(tool_input, dict) else {},
    }


def tool_result_block(
    tool_use_id: Any, content: Any = "", is_error: bool = False
) -> Dict[str, Any]:
    blocks: List[Dict[str, Any]] = []
    if isinstance(content, str):
        blocks.append(text_block(content))
    elif isinstance(content, list):
        for item in content:
            if isinstance(item, str):
                blocks.append(text_block(item))
            elif isinstance(item, dict):
                blocks.append(item)
    elif content is not None:
        blocks.append(text_block(content))
    return {
        "type": "tool_result",
        "tool_use_id": "" if tool_use_id is None else str(tool_use_id),
        "content": blocks,
        "is_error": bool(is_error),
    }


def event_block(event: Dict[str, Any]) -> Dict[str, Any]:
    """Opaque provider event (e.g. Responses reasoning/custom tool item)."""
    return {"type": "event", "event": dict(event)}


def join_text(blocks: Iterable[Dict[str, Any]]) -> str:
    parts: List[str] = []
    for block in blocks or []:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
    return "".join(parts)


def new_request(model: str = "") -> Dict[str, Any]:
    return {
        "model": model or "",
        "system": [],
        "messages": [],
        "tools": [],
        "tool_choice": None,
        "max_tokens": None,
        "temperature": None,
        "top_p": None,
        "stop": [],
        "stream": False,
        "metadata": {},
        "extra": {},
    }


def new_response(
    model: str = "",
    content: Optional[List[Dict[str, Any]]] = None,
    stop_reason: str = "end_turn",
    usage: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    return {
        "id": "",
        "model": model or "",
        "created_at": None,
        "role": "assistant",
        "content": list(content or []),
        "stop_reason": stop_reason if stop_reason in STOP_REASONS else "other",
        "stop_sequence": None,
        "usage": normalize_usage(usage),
        "extra": {},
    }


def normalize_usage(raw: Any) -> Dict[str, Any]:
    usage = {
        "input_tokens": 0,
        "output_tokens": 0,
    }
    if isinstance(raw, dict):
        for key in (
            "input_tokens",
            "output_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
        ):
            value = raw.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                if key in ("input_tokens", "output_tokens") or value:
                    usage[key] = value
    return usage


def usage_total_input(usage: Dict[str, Any]) -> int:
    return int(usage.get("input_tokens", 0)) + int(
        usage.get("cache_read_input_tokens", 0)
    ) + int(usage.get("cache_creation_input_tokens", 0))


def add_system_segments(request: Dict[str, Any], text: str) -> None:
    if text is None:
        return
    value = str(text)
    if value:
        request["system"].append(text_block(value))


def add_message(
    request: Dict[str, Any], role: str, blocks: List[Dict[str, Any]], *, merge: bool = True
) -> None:
    if not blocks:
        return
    messages = request["messages"]
    if merge and messages and messages[-1].get("role") == role:
        messages[-1]["content"].extend(blocks)
    else:
        messages.append({"role": role, "content": list(blocks)})


def parse_json_object(text: Any) -> Dict[str, Any]:
    if isinstance(text, dict):
        return text
    if isinstance(text, str):
        try:
            value = json.loads(text)
        except (TypeError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}
    return {}


def dump_json(value: Any) -> str:
    try:
        return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    except (TypeError, ValueError):
        return "{}"


def parse_data_url(url: str) -> Optional[Dict[str, str]]:
    """Split ``data:image/png;base64,....`` into media_type + data."""
    if not isinstance(url, str) or not url.startswith("data:"):
        return None
    try:
        header, data = url[5:].split(",", 1)
    except ValueError:
        return None
    parts = header.split(";")
    media_type = parts[0] or "application/octet-stream"
    if "base64" not in parts[1:]:
        return None
    return {"media_type": media_type, "data": data}


__all__ = [
    "FORMATS",
    "STOP_REASONS",
    "add_message",
    "add_system_segments",
    "dump_json",
    "event_block",
    "image_block_base64",
    "image_block_url",
    "join_text",
    "new_request",
    "new_response",
    "normalize_usage",
    "parse_data_url",
    "parse_json_object",
    "text_block",
    "thinking_block",
    "tool_result_block",
    "tool_use_block",
    "usage_total_input",
]
