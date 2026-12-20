"""OpenAI Chat Completions wire format <-> canonical (Gateway v2)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .canonical import (
    add_message,
    add_system_segments,
    dump_json,
    image_block_base64,
    image_block_url,
    join_text,
    new_request,
    new_response,
    parse_data_url,
    parse_json_object,
    text_block,
    thinking_block,
    tool_use_block,
)

FORMAT = "openai_chat"

_STOP_TO_CANONICAL = {
    "stop": "end_turn",
    "length": "max_tokens",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "content_filter": "content_filter",
    None: "end_turn",
}

_STOP_FROM_CANONICAL = {
    "end_turn": "stop",
    "max_tokens": "length",
    "stop_sequence": "stop",
    "tool_use": "tool_calls",
    "content_filter": "content_filter",
    "other": "stop",
}


def _parse_parts(content: Any) -> List[Dict[str, Any]]:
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
        if kind in ("text", "input_text", "output_text", "refusal"):
            blocks.append(text_block(raw.get("text", raw.get("refusal", ""))))
        elif kind in ("image_url", "input_image"):
            image = raw.get("image_url")
            url = image.get("url") if isinstance(image, dict) else image
            if not isinstance(url, str):
                continue
            data = parse_data_url(url)
            if data is not None:
                blocks.append(image_block_base64(data["media_type"], data["data"]))
            else:
                blocks.append(image_block_url(url))
    return blocks


def parse_request(body: Dict[str, Any], model: Optional[str] = None) -> Dict[str, Any]:
    body = body if isinstance(body, dict) else {}
    request = new_request(str(body.get("model") or model or ""))

    for message in body.get("messages") or []:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        content = message.get("content")
        if role in ("system", "developer"):
            if isinstance(content, str):
                add_system_segments(request, content)
            elif isinstance(content, list):
                add_system_segments(request, join_text(_parse_parts(content)))
        elif role == "user":
            add_message(request, "user", _parse_parts(content))
        elif role == "assistant":
            blocks: List[Dict[str, Any]] = []
            reasoning = message.get("reasoning_content") or message.get("reasoning")
            if isinstance(reasoning, str) and reasoning:
                blocks.append(thinking_block(reasoning))
            if isinstance(content, str):
                if content:
                    blocks.append(text_block(content))
            else:
                blocks.extend(_parse_parts(content))
            for call in message.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                function = call.get("function") if isinstance(call.get("function"), dict) else {}
                blocks.append(
                    tool_use_block(
                        call.get("id"),
                        function.get("name"),
                        parse_json_object(function.get("arguments")),
                    )
                )
            legacy = message.get("function_call")
            if isinstance(legacy, dict) and not message.get("tool_calls"):
                blocks.append(
                    tool_use_block(
                        "call_0",
                        legacy.get("name"),
                        parse_json_object(legacy.get("arguments")),
                    )
                )
            add_message(request, "assistant", blocks)
        elif role == "tool":
            if isinstance(content, str):
                result_blocks = [text_block(content)]
            else:
                result_blocks = _parse_parts(content)
            tool_call_id = message.get("tool_call_id") or message.get("name") or ""
            add_message(
                request,
                "tool",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": str(tool_call_id),
                        "content": result_blocks,
                        "is_error": False,
                    }
                ],
            )

    tools: List[Dict[str, Any]] = []
    for raw_tool in body.get("tools") or []:
        if not isinstance(raw_tool, dict):
            continue
        function = raw_tool.get("function") if isinstance(raw_tool.get("function"), dict) else raw_tool
        name = function.get("name")
        if not name:
            continue
        parameters = function.get("parameters")
        tools.append(
            {
                "name": str(name),
                "description": str(function.get("description") or ""),
                "input_schema": parameters if isinstance(parameters, dict) else {},
            }
        )
    request["tools"] = tools

    choice = body.get("tool_choice")
    if isinstance(choice, str):
        if choice in ("auto", "none", "required"):
            request["tool_choice"] = {"mode": choice}
    elif isinstance(choice, dict):
        function = choice.get("function") if isinstance(choice.get("function"), dict) else {}
        name = function.get("name") or choice.get("name")
        if name:
            request["tool_choice"] = {"mode": "tool", "name": str(name)}

    max_tokens = body.get("max_completion_tokens")
    if isinstance(max_tokens, int):
        request["max_tokens"] = max_tokens
        request["extra"]["use_max_completion_tokens"] = True
    elif isinstance(body.get("max_tokens"), int):
        request["max_tokens"] = body["max_tokens"]
    if isinstance(body.get("temperature"), (int, float)):
        request["temperature"] = float(body["temperature"])
    if isinstance(body.get("top_p"), (int, float)):
        request["top_p"] = float(body["top_p"])
    stop = body.get("stop")
    if isinstance(stop, str):
        request["stop"] = [stop]
    elif isinstance(stop, list):
        request["stop"] = [str(item) for item in stop if item is not None]
    request["stream"] = bool(body.get("stream"))
    if body.get("user"):
        request["metadata"]["user"] = str(body["user"])
    for key in (
        "reasoning_effort",
        "response_format",
        "parallel_tool_calls",
        "stream_options",
        "seed",
        "n",
        "service_tier",
        "presence_penalty",
        "frequency_penalty",
    ):
        if body.get(key) is not None:
            request["extra"][key] = body[key]
    return request


def _render_content_parts(blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    parts: List[Dict[str, Any]] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            parts.append({"type": "text", "text": str(block.get("text") or "")})
        elif block.get("type") == "image":
            source = block.get("source")
            if not isinstance(source, dict):
                continue
            if source.get("type") == "base64":
                url = f"data:{source.get('media_type') or 'image/png'};base64,{source.get('data') or ''}"
            else:
                url = str(source.get("url") or "")
            if url:
                parts.append({"type": "image_url", "image_url": {"url": url}})
    return parts


def render_request(canonical: Dict[str, Any], upstream_model: Optional[str] = None) -> Dict[str, Any]:
    canonical = canonical if isinstance(canonical, dict) else {}
    body: Dict[str, Any] = {
        "model": upstream_model or canonical.get("model") or "",
        "messages": [],
    }
    system_text = join_text(canonical.get("system") or [])
    if system_text:
        body["messages"].append({"role": "system", "content": system_text})

    for message in canonical.get("messages") or []:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        blocks = [b for b in message.get("content") or [] if isinstance(b, dict)]
        if role == "tool":
            for block in blocks:
                if block.get("type") != "tool_result":
                    continue
                content_blocks = block.get("content")
                if isinstance(content_blocks, str):
                    text = content_blocks
                else:
                    text = join_text(content_blocks or [])
                body["messages"].append(
                    {
                        "role": "tool",
                        "tool_call_id": str(block.get("tool_use_id") or ""),
                        "content": text,
                    }
                )
            continue
        if role == "assistant":
            texts: List[str] = []
            reasoning: List[str] = []
            tool_calls: List[Dict[str, Any]] = []
            for block in blocks:
                kind = block.get("type")
                if kind == "text":
                    texts.append(str(block.get("text") or ""))
                elif kind == "thinking":
                    reasoning.append(str(block.get("text") or ""))
                elif kind == "tool_use":
                    tool_calls.append(
                        {
                            "id": str(block.get("id") or ""),
                            "type": "function",
                            "function": {
                                "name": str(block.get("name") or ""),
                                "arguments": dump_json(block.get("input") or {}),
                            },
                        }
                    )
            entry: Dict[str, Any] = {
                "role": "assistant",
                "content": "".join(texts) if texts else None,
            }
            if reasoning:
                entry["reasoning_content"] = "".join(reasoning)
            if tool_calls:
                entry["tool_calls"] = tool_calls
            body["messages"].append(entry)
            continue
        # user (tool_result blocks, if any, are emitted as tool messages first)
        tool_messages: List[Dict[str, Any]] = []
        other_blocks: List[Dict[str, Any]] = []
        for block in blocks:
            if block.get("type") == "tool_result":
                content_blocks = block.get("content")
                text = content_blocks if isinstance(content_blocks, str) else join_text(content_blocks or [])
                tool_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(block.get("tool_use_id") or ""),
                        "content": text,
                    }
                )
            else:
                other_blocks.append(block)
        body["messages"].extend(tool_messages)
        parts = _render_content_parts(other_blocks)
        if parts:
            if all(part["type"] == "text" for part in parts):
                content: Any = "".join(part["text"] for part in parts)
            else:
                content = parts
            body["messages"].append({"role": "user", "content": content})

    tools: List[Dict[str, Any]] = []
    for tool in canonical.get("tools") or []:
        if not isinstance(tool, dict) or not tool.get("name"):
            continue
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": str(tool["name"]),
                    "description": str(tool.get("description") or ""),
                    "parameters": tool.get("input_schema")
                    if isinstance(tool.get("input_schema"), dict)
                    else {},
                },
            }
        )
    if tools:
        body["tools"] = tools

    choice = canonical.get("tool_choice")
    if isinstance(choice, dict):
        mode = choice.get("mode")
        if mode == "auto":
            body["tool_choice"] = "auto"
        elif mode == "none":
            body["tool_choice"] = "none"
        elif mode == "required":
            body["tool_choice"] = "required"
        elif mode == "tool" and choice.get("name"):
            body["tool_choice"] = {
                "type": "function",
                "function": {"name": str(choice["name"])},
            }

    extra = canonical.get("extra") if isinstance(canonical.get("extra"), dict) else {}
    if isinstance(canonical.get("max_tokens"), int):
        if extra.get("use_max_completion_tokens"):
            body["max_completion_tokens"] = canonical["max_tokens"]
        else:
            body["max_tokens"] = canonical["max_tokens"]
    if isinstance(canonical.get("temperature"), (int, float)):
        body["temperature"] = canonical["temperature"]
    if isinstance(canonical.get("top_p"), (int, float)):
        body["top_p"] = canonical["top_p"]
    if canonical.get("stop"):
        body["stop"] = list(canonical["stop"])
    if canonical.get("stream"):
        body["stream"] = True
    metadata = canonical.get("metadata") if isinstance(canonical.get("metadata"), dict) else {}
    if metadata.get("user"):
        body["user"] = metadata["user"]
    for key in (
        "reasoning_effort",
        "response_format",
        "parallel_tool_calls",
        "stream_options",
        "seed",
        "n",
        "service_tier",
        "presence_penalty",
        "frequency_penalty",
    ):
        if extra.get(key) is not None:
            body[key] = extra[key]
    return body


def parse_response(body: Dict[str, Any], requested_model: Optional[str] = None) -> Dict[str, Any]:
    body = body if isinstance(body, dict) else {}
    choices = body.get("choices") if isinstance(body.get("choices"), list) else []
    choice = choices[0] if choices and isinstance(choices[0], dict) else {}
    message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    content: List[Dict[str, Any]] = []
    reasoning = message.get("reasoning_content") or message.get("reasoning")
    if isinstance(reasoning, str) and reasoning:
        content.append(thinking_block(reasoning))
    raw_content = message.get("content")
    if isinstance(raw_content, str):
        if raw_content:
            content.append(text_block(raw_content))
    elif isinstance(raw_content, list):
        content.extend(_parse_parts(raw_content))
    tool_calls = message.get("tool_calls") if isinstance(message.get("tool_calls"), list) else []
    for call in tool_calls:
        if not isinstance(call, dict):
            continue
        function = call.get("function") if isinstance(call.get("function"), dict) else {}
        content.append(
            tool_use_block(
                call.get("id"),
                function.get("name"),
                parse_json_object(function.get("arguments")),
            )
        )
    legacy = message.get("function_call")
    if isinstance(legacy, dict) and not tool_calls:
        content.append(
            tool_use_block("call_0", legacy.get("name"), parse_json_object(legacy.get("arguments")))
        )

    raw_finish = choice.get("finish_reason")
    stop_reason = _STOP_TO_CANONICAL.get(raw_finish, "other")
    if raw_finish is None and any(block.get("type") == "tool_use" for block in content):
        stop_reason = "tool_use"

    usage_raw = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    prompt_tokens = int(usage_raw.get("prompt_tokens") or 0)
    details = usage_raw.get("prompt_tokens_details")
    cached = 0
    if isinstance(details, dict) and isinstance(details.get("cached_tokens"), int):
        cached = details["cached_tokens"]
    elif isinstance(usage_raw.get("cached_tokens"), int):
        cached = usage_raw["cached_tokens"]
    cached = max(0, min(cached, prompt_tokens))
    usage = {
        "input_tokens": max(prompt_tokens - cached, 0),
        "output_tokens": int(usage_raw.get("completion_tokens") or 0),
    }
    if cached:
        usage["cache_read_input_tokens"] = cached

    response = new_response(
        model=str(body.get("model") or requested_model or ""),
        content=content,
        stop_reason=stop_reason,
        usage=usage,
    )
    response["id"] = str(body.get("id") or "")
    created = body.get("created")
    if isinstance(created, int):
        response["created_at"] = created
    return response


def render_response(canonical: Dict[str, Any], client_model: Optional[str] = None) -> Dict[str, Any]:
    canonical = canonical if isinstance(canonical, dict) else {}
    blocks = [b for b in canonical.get("content") or [] if isinstance(b, dict)]
    texts: List[str] = []
    reasoning: List[str] = []
    tool_calls: List[Dict[str, Any]] = []
    for block in blocks:
        kind = block.get("type")
        if kind == "text":
            texts.append(str(block.get("text") or ""))
        elif kind == "thinking":
            reasoning.append(str(block.get("text") or ""))
        elif kind == "tool_use":
            tool_calls.append(
                {
                    "id": str(block.get("id") or f"call_{len(tool_calls)}"),
                    "type": "function",
                    "function": {
                        "name": str(block.get("name") or ""),
                        "arguments": dump_json(block.get("input") or {}),
                    },
                }
            )
    message: Dict[str, Any] = {
        "role": "assistant",
        "content": "".join(texts) if texts else None,
    }
    if reasoning:
        message["reasoning_content"] = "".join(reasoning)
    if tool_calls:
        message["tool_calls"] = tool_calls
    finish_reason = _STOP_FROM_CANONICAL.get(canonical.get("stop_reason"), "stop")
    usage_raw = canonical.get("usage") if isinstance(canonical.get("usage"), dict) else {}
    input_tokens = int(usage_raw.get("input_tokens") or 0)
    cache_read = int(usage_raw.get("cache_read_input_tokens") or 0)
    cache_creation = int(usage_raw.get("cache_creation_input_tokens") or 0)
    prompt_tokens = input_tokens + cache_read + cache_creation
    completion_tokens = int(usage_raw.get("output_tokens") or 0)
    usage: Dict[str, Any] = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
    }
    if cache_read:
        usage["prompt_tokens_details"] = {"cached_tokens": cache_read}
    return {
        "id": str(canonical.get("id") or "chatcmpl_gateway"),
        "object": "chat.completion",
        "created": int(canonical.get("created_at") or 0),
        "model": client_model or canonical.get("model") or "",
        "choices": [
            {
                "index": 0,
                "message": message,
                "finish_reason": finish_reason,
            }
        ],
        "usage": usage,
    }


__all__ = ["FORMAT", "parse_request", "render_request", "parse_response", "render_response"]
