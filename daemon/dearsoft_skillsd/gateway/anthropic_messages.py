"""Anthropic Messages wire format <-> canonical (Gateway v2)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .canonical import (
    add_message,
    add_system_segments,
    image_block_base64,
    image_block_url,
    new_request,
    new_response,
    text_block,
    thinking_block,
    tool_result_block,
    tool_use_block,
)
from .errors import error_payload

FORMAT = "anthropic_messages"

_STOP_TO_CANONICAL = {
    "end_turn": "end_turn",
    "stop_sequence": "stop_sequence",
    "max_tokens": "max_tokens",
    "tool_use": "tool_use",
    "pause_turn": "end_turn",
    "refusal": "content_filter",
}

_STOP_FROM_CANONICAL = {
    "end_turn": "end_turn",
    "stop_sequence": "stop_sequence",
    "max_tokens": "max_tokens",
    "tool_use": "tool_use",
    "content_filter": "refusal",
    "other": "end_turn",
}


def _parse_image(block: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    source = block.get("source")
    if not isinstance(source, dict):
        return None
    source_type = source.get("type")
    if source_type == "base64":
        return image_block_base64(
            str(source.get("media_type") or "image/png"),
            str(source.get("data") or ""),
        )
    if source_type == "url":
        return image_block_url(str(source.get("url") or ""))
    return None


def _parse_content_blocks(content: Any) -> List[Dict[str, Any]]:
    if isinstance(content, str):
        return [text_block(content)]
    if not isinstance(content, list):
        return []
    blocks: List[Dict[str, Any]] = []
    for raw in content:
        if isinstance(raw, str):
            blocks.append(text_block(raw))
            continue
        if not isinstance(raw, dict):
            continue
        kind = raw.get("type")
        if kind == "text":
            block = text_block(raw.get("text", ""))
            if raw.get("cache_control") is not None:
                block["cache_control"] = raw.get("cache_control")
            blocks.append(block)
        elif kind == "image":
            image = _parse_image(raw)
            if image is not None:
                blocks.append(image)
        elif kind == "tool_use":
            blocks.append(
                tool_use_block(raw.get("id"), raw.get("name"), raw.get("input"))
            )
        elif kind == "tool_result":
            inner = raw.get("content")
            if isinstance(inner, str):
                inner_blocks = [text_block(inner)]
            else:
                inner_blocks = _parse_content_blocks(inner)
            blocks.append(
                {
                    "type": "tool_result",
                    "tool_use_id": str(raw.get("tool_use_id") or ""),
                    "content": inner_blocks,
                    "is_error": bool(raw.get("is_error")),
                }
            )
        elif kind == "thinking":
            blocks.append(
                thinking_block(raw.get("thinking", ""), raw.get("signature"))
            )
        elif kind == "redacted_thinking":
            blocks.append(
                thinking_block("", raw.get("data") if isinstance(raw.get("data"), str) else None)
            )
    return blocks


def parse_request(body: Dict[str, Any], model: Optional[str] = None) -> Dict[str, Any]:
    body = body if isinstance(body, dict) else {}
    request = new_request(str(body.get("model") or model or ""))

    system = body.get("system")
    if isinstance(system, str):
        add_system_segments(request, system)
    elif isinstance(system, list):
        for block in system:
            if isinstance(block, str):
                request["system"].append(text_block(block))
            elif isinstance(block, dict) and block.get("type") == "text":
                item = text_block(block.get("text", ""))
                if block.get("cache_control") is not None:
                    item["cache_control"] = block.get("cache_control")
                request["system"].append(item)

    for message in body.get("messages") or []:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        if role not in ("user", "assistant"):
            continue
        add_message(request, role, _parse_content_blocks(message.get("content")))

    tools: List[Dict[str, Any]] = []
    for raw_tool in body.get("tools") or []:
        if not isinstance(raw_tool, dict):
            continue
        name = raw_tool.get("name")
        if not name:
            continue
        schema = raw_tool.get("input_schema")
        tools.append(
            {
                "name": str(name),
                "description": str(raw_tool.get("description") or ""),
                "input_schema": schema if isinstance(schema, dict) else {},
            }
        )
    request["tools"] = tools

    choice = body.get("tool_choice")
    if isinstance(choice, dict):
        kind = choice.get("type")
        if kind == "auto":
            request["tool_choice"] = {"mode": "auto"}
        elif kind == "any":
            request["tool_choice"] = {"mode": "required"}
        elif kind == "none":
            request["tool_choice"] = {"mode": "none"}
        elif kind == "tool":
            request["tool_choice"] = {"mode": "tool", "name": str(choice.get("name") or "")}

    if isinstance(body.get("max_tokens"), int):
        request["max_tokens"] = body["max_tokens"]
    if isinstance(body.get("temperature"), (int, float)):
        request["temperature"] = float(body["temperature"])
    if isinstance(body.get("top_p"), (int, float)):
        request["top_p"] = float(body["top_p"])
    if body.get("top_k") is not None:
        request["extra"]["top_k"] = body.get("top_k")
    stop_sequences = body.get("stop_sequences")
    if isinstance(stop_sequences, list):
        request["stop"] = [str(item) for item in stop_sequences if item is not None]
    elif isinstance(stop_sequences, str):
        request["stop"] = [stop_sequences]
    request["stream"] = bool(body.get("stream"))
    if isinstance(body.get("metadata"), dict):
        request["metadata"] = dict(body["metadata"])
    if isinstance(body.get("thinking"), dict):
        request["extra"]["thinking"] = dict(body["thinking"])
    if body.get("service_tier"):
        request["extra"]["service_tier"] = body.get("service_tier")
    return request


def _render_block(block: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not isinstance(block, dict):
        return None
    kind = block.get("type")
    if kind == "text":
        rendered: Dict[str, Any] = {"type": "text", "text": str(block.get("text") or "")}
        if block.get("cache_control") is not None:
            rendered["cache_control"] = block.get("cache_control")
        return rendered
    if kind == "image":
        source = block.get("source")
        if not isinstance(source, dict):
            return None
        if source.get("type") == "base64":
            return {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": str(source.get("media_type") or "image/png"),
                    "data": str(source.get("data") or ""),
                },
            }
        if source.get("type") == "url":
            return {"type": "image", "source": {"type": "url", "url": str(source.get("url") or "")}}
        return None
    if kind == "tool_use":
        return {
            "type": "tool_use",
            "id": str(block.get("id") or ""),
            "name": str(block.get("name") or ""),
            "input": block.get("input") if isinstance(block.get("input"), dict) else {},
        }
    if kind == "tool_result":
        inner = block.get("content")
        rendered_content: List[Dict[str, Any]] = []
        if isinstance(inner, str):
            rendered_content.append({"type": "text", "text": inner})
        elif isinstance(inner, list):
            for item in inner:
                rendered_inner = _render_block(item) if isinstance(item, dict) else None
                if rendered_inner is not None:
                    rendered_content.append(rendered_inner)
        result: Dict[str, Any] = {
            "type": "tool_result",
            "tool_use_id": str(block.get("tool_use_id") or ""),
            "content": rendered_content,
        }
        if block.get("is_error"):
            result["is_error"] = True
        return result
    if kind == "thinking":
        signature = block.get("signature")
        if not signature:
            return None
        return {
            "type": "thinking",
            "thinking": str(block.get("text") or ""),
            "signature": str(signature),
        }
    return None


def render_request(canonical: Dict[str, Any], upstream_model: Optional[str] = None) -> Dict[str, Any]:
    canonical = canonical if isinstance(canonical, dict) else {}
    body: Dict[str, Any] = {
        "model": upstream_model or canonical.get("model") or "",
        "max_tokens": canonical.get("max_tokens")
        if isinstance(canonical.get("max_tokens"), int)
        else 4096,
        "messages": [],
    }
    system = [b for b in canonical.get("system") or [] if isinstance(b, dict)]
    if system:
        rendered_system = []
        for block in system:
            if block.get("type") != "text":
                continue
            item = {"type": "text", "text": str(block.get("text") or "")}
            if block.get("cache_control") is not None:
                item["cache_control"] = block.get("cache_control")
            rendered_system.append(item)
        if rendered_system:
            body["system"] = rendered_system

    outgoing_messages: List[Dict[str, Any]] = []
    for message in canonical.get("messages") or []:
        if not isinstance(message, dict):
            continue
        source_role = message.get("role")
        role = "assistant" if source_role == "assistant" else "user"
        blocks: List[Dict[str, Any]] = []
        for block in message.get("content") or []:
            rendered = _render_block(block)
            if rendered is not None:
                blocks.append(rendered)
        if not blocks:
            continue
        if outgoing_messages and outgoing_messages[-1]["role"] == role:
            outgoing_messages[-1]["content"].extend(blocks)
        else:
            outgoing_messages.append({"role": role, "content": blocks})
    body["messages"] = outgoing_messages

    tools: List[Dict[str, Any]] = []
    for tool in canonical.get("tools") or []:
        if not isinstance(tool, dict) or not tool.get("name"):
            continue
        tools.append(
            {
                "name": str(tool.get("name")),
                "description": str(tool.get("description") or ""),
                "input_schema": tool.get("input_schema")
                if isinstance(tool.get("input_schema"), dict)
                else {},
            }
        )
    if tools:
        body["tools"] = tools

    choice = canonical.get("tool_choice")
    if isinstance(choice, dict):
        mode = choice.get("mode")
        if mode == "auto":
            body["tool_choice"] = {"type": "auto"}
        elif mode == "none":
            body["tool_choice"] = {"type": "none"}
        elif mode == "required":
            body["tool_choice"] = {"type": "any"}
        elif mode == "tool" and choice.get("name"):
            body["tool_choice"] = {"type": "tool", "name": str(choice["name"])}

    if isinstance(canonical.get("temperature"), (int, float)):
        body["temperature"] = canonical["temperature"]
    if isinstance(canonical.get("top_p"), (int, float)):
        body["top_p"] = canonical["top_p"]
    extra = canonical.get("extra") if isinstance(canonical.get("extra"), dict) else {}
    if extra.get("top_k") is not None:
        body["top_k"] = extra["top_k"]
    if canonical.get("stop"):
        body["stop_sequences"] = list(canonical["stop"])
    if canonical.get("stream"):
        body["stream"] = True
    if isinstance(canonical.get("metadata"), dict) and canonical["metadata"]:
        body["metadata"] = dict(canonical["metadata"])
    if isinstance(extra.get("thinking"), dict):
        body["thinking"] = dict(extra["thinking"])
    if extra.get("service_tier"):
        body["service_tier"] = extra["service_tier"]
    return body


def parse_response(body: Dict[str, Any], requested_model: Optional[str] = None) -> Dict[str, Any]:
    body = body if isinstance(body, dict) else {}
    raw_stop = body.get("stop_reason")
    stop_reason = _STOP_TO_CANONICAL.get(raw_stop, "end_turn" if not raw_stop else "other")
    if stop_reason == "end_turn" and any(
        isinstance(block, dict) and block.get("type") == "tool_use"
        for block in body.get("content") or []
    ):
        stop_reason = "tool_use"
    response = new_response(
        model=str(body.get("model") or requested_model or ""),
        content=[],
        stop_reason=stop_reason,
        usage=body.get("usage") if isinstance(body.get("usage"), dict) else {},
    )
    response["id"] = str(body.get("id") or "")
    response["stop_sequence"] = body.get("stop_sequence")
    content: List[Dict[str, Any]] = []
    for block in body.get("content") or []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text":
            content.append(text_block(block.get("text", "")))
        elif kind == "tool_use":
            content.append(
                tool_use_block(block.get("id"), block.get("name"), block.get("input"))
            )
        elif kind == "thinking":
            content.append(thinking_block(block.get("thinking", ""), block.get("signature")))
        elif kind == "redacted_thinking":
            content.append(thinking_block("", block.get("data")))
    response["content"] = content
    return response


def render_response(canonical: Dict[str, Any], client_model: Optional[str] = None) -> Dict[str, Any]:
    canonical = canonical if isinstance(canonical, dict) else {}
    content: List[Dict[str, Any]] = []
    for block in canonical.get("content") or []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text":
            content.append({"type": "text", "text": str(block.get("text") or "")})
        elif kind == "tool_use":
            content.append(
                {
                    "type": "tool_use",
                    "id": str(block.get("id") or f"toolu_{len(content)}"),
                    "name": str(block.get("name") or ""),
                    "input": block.get("input") if isinstance(block.get("input"), dict) else {},
                }
            )
        elif kind == "thinking":
            content.append(
                {
                    "type": "thinking",
                    "thinking": str(block.get("text") or ""),
                    "signature": str(block.get("signature") or ""),
                }
            )
    stop_reason = _STOP_FROM_CANONICAL.get(canonical.get("stop_reason"), "end_turn")
    usage_raw = canonical.get("usage") if isinstance(canonical.get("usage"), dict) else {}
    usage: Dict[str, Any] = {
        "input_tokens": int(usage_raw.get("input_tokens") or 0),
        "output_tokens": int(usage_raw.get("output_tokens") or 0),
    }
    if usage_raw.get("cache_read_input_tokens"):
        usage["cache_read_input_tokens"] = int(usage_raw["cache_read_input_tokens"])
    if usage_raw.get("cache_creation_input_tokens"):
        usage["cache_creation_input_tokens"] = int(usage_raw["cache_creation_input_tokens"])
    return {
        "id": str(canonical.get("id") or "msg_gateway"),
        "type": "message",
        "role": "assistant",
        "model": client_model or canonical.get("model") or "",
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": canonical.get("stop_sequence"),
        "usage": usage,
    }


__all__ = ["FORMAT", "parse_request", "render_request", "parse_response", "render_response", "error_payload"]
