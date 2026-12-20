"""OpenAI Responses API wire format <-> canonical (Gateway v2)."""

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

FORMAT = "openai_responses"


def _parse_content(content: Any) -> List[Dict[str, Any]]:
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
        if kind in ("input_text", "output_text", "text", "refusal"):
            blocks.append(text_block(raw.get("text", raw.get("refusal", ""))))
        elif kind == "input_image":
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
    if isinstance(body.get("instructions"), str):
        add_system_segments(request, body["instructions"])

    raw_input = body.get("input")
    if isinstance(raw_input, str):
        add_message(request, "user", [text_block(raw_input)])
    elif isinstance(raw_input, list):
        for item in raw_input:
            if isinstance(item, str):
                add_message(request, "user", [text_block(item)])
                continue
            if not isinstance(item, dict):
                continue
            kind = item.get("type")
            if kind is None and item.get("role"):
                kind = "message"
            if kind == "message":
                role = item.get("role") or "user"
                blocks = _parse_content(item.get("content"))
                if role in ("system", "developer"):
                    add_system_segments(request, join_text(blocks))
                elif role in ("user", "assistant"):
                    add_message(request, role, blocks)
            elif kind == "function_call":
                add_message(
                    request,
                    "assistant",
                    [
                        tool_use_block(
                            item.get("call_id") or item.get("id"),
                            item.get("name"),
                            parse_json_object(item.get("arguments")),
                        )
                    ],
                )
            elif kind == "function_call_output":
                output = item.get("output")
                if isinstance(output, str):
                    output_blocks = [text_block(output)]
                else:
                    output_blocks = _parse_content(output)
                add_message(
                    request,
                    "tool",
                    [
                        {
                            "type": "tool_result",
                            "tool_use_id": str(item.get("call_id") or item.get("id") or ""),
                            "content": output_blocks,
                            "is_error": False,
                        }
                    ],
                )
            elif kind == "reasoning":
                texts: List[str] = []
                summary = item.get("summary")
                if isinstance(summary, list):
                    for part in summary:
                        if isinstance(part, dict):
                            texts.append(str(part.get("text") or ""))
                        elif isinstance(part, str):
                            texts.append(part)
                if not texts:
                    for part in _parse_content(item.get("content")):
                        if part.get("type") == "text":
                            texts.append(part.get("text") or "")
                signature = item.get("encrypted_content") if isinstance(item.get("encrypted_content"), str) else None
                add_message(
                    request,
                    "assistant",
                    [thinking_block("".join(texts), signature)],
                )
            # custom_tool_call, item_reference and hosted tools are ignored here.

    tools: List[Dict[str, Any]] = []
    for raw_tool in body.get("tools") or []:
        if not isinstance(raw_tool, dict):
            continue
        tool_type = raw_tool.get("type")
        if tool_type not in (None, "function"):
            continue
        name = raw_tool.get("name")
        if not name:
            continue
        parameters = raw_tool.get("parameters")
        tools.append(
            {
                "name": str(name),
                "description": str(raw_tool.get("description") or ""),
                "input_schema": parameters if isinstance(parameters, dict) else {},
            }
        )
    request["tools"] = tools

    choice = body.get("tool_choice")
    if isinstance(choice, str) and choice in ("auto", "none", "required"):
        request["tool_choice"] = {"mode": choice}
    elif isinstance(choice, dict):
        name = choice.get("name")
        if not name and isinstance(choice.get("function"), dict):
            name = choice["function"].get("name")
        if name:
            request["tool_choice"] = {"mode": "tool", "name": str(name)}

    if isinstance(body.get("max_output_tokens"), int):
        request["max_tokens"] = body["max_output_tokens"]
    if isinstance(body.get("temperature"), (int, float)):
        request["temperature"] = float(body["temperature"])
    if isinstance(body.get("top_p"), (int, float)):
        request["top_p"] = float(body["top_p"])
    request["stream"] = bool(body.get("stream"))
    reasoning = body.get("reasoning")
    if isinstance(reasoning, dict) and reasoning.get("effort"):
        request["extra"]["reasoning_effort"] = reasoning.get("effort")
    if isinstance(body.get("text"), dict):
        request["extra"]["text"] = body["text"]
    for key in ("parallel_tool_calls", "metadata", "previous_response_id", "service_tier", "store"):
        if body.get(key) is not None:
            request["extra"][key] = body[key]
    return request


def _image_url_from_block(block: Dict[str, Any]) -> str:
    source = block.get("source")
    if not isinstance(source, dict):
        return ""
    if source.get("type") == "base64":
        return f"data:{source.get('media_type') or 'image/png'};base64,{source.get('data') or ''}"
    return str(source.get("url") or "")


def render_request(canonical: Dict[str, Any], upstream_model: Optional[str] = None) -> Dict[str, Any]:
    canonical = canonical if isinstance(canonical, dict) else {}
    body: Dict[str, Any] = {
        "model": upstream_model or canonical.get("model") or "",
        "input": [],
    }
    instructions = join_text(canonical.get("system") or [])
    if instructions:
        body["instructions"] = instructions
    items: List[Dict[str, Any]] = body["input"]

    for message in canonical.get("messages") or []:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        blocks = [b for b in message.get("content") or [] if isinstance(b, dict)]
        if role == "tool":
            for block in blocks:
                if block.get("type") != "tool_result":
                    continue
                content = block.get("content")
                output = content if isinstance(content, str) else join_text(content or [])
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": str(block.get("tool_use_id") or ""),
                        "output": output,
                    }
                )
            continue
        if role == "user":
            parts: List[Dict[str, Any]] = []
            pending_outputs: List[Dict[str, Any]] = []
            for block in blocks:
                kind = block.get("type")
                if kind == "text":
                    parts.append({"type": "input_text", "text": str(block.get("text") or "")})
                elif kind == "image":
                    url = _image_url_from_block(block)
                    if url:
                        parts.append({"type": "input_image", "image_url": url})
                elif kind == "tool_result":
                    content = block.get("content")
                    output = content if isinstance(content, str) else join_text(content or [])
                    pending_outputs.append(
                        {
                            "type": "function_call_output",
                            "call_id": str(block.get("tool_use_id") or ""),
                            "output": output,
                        }
                    )
            items.extend(pending_outputs)
            if parts:
                items.append({"type": "message", "role": "user", "content": parts})
            continue
        if role == "assistant":
            pending_text: List[str] = []

            def flush_text() -> None:
                if pending_text:
                    items.append(
                        {
                            "type": "message",
                            "role": "assistant",
                            "content": [{"type": "output_text", "text": "".join(pending_text)}],
                        }
                    )
                    pending_text.clear()

            for block in blocks:
                kind = block.get("type")
                if kind == "text":
                    pending_text.append(str(block.get("text") or ""))
                elif kind == "tool_use":
                    flush_text()
                    tool_id = str(block.get("id") or f"call_{len(items)}")
                    items.append(
                        {
                            "type": "function_call",
                            "call_id": tool_id,
                            "name": str(block.get("name") or ""),
                            "arguments": dump_json(block.get("input") or {}),
                        }
                    )
                elif kind == "thinking":
                    flush_text()
                    items.append(
                        {
                            "type": "reasoning",
                            "summary": [{"type": "summary_text", "text": str(block.get("text") or "")}],
                        }
                    )
                elif kind == "event" and isinstance(block.get("event"), dict):
                    flush_text()
                    items.append(dict(block["event"]))
            flush_text()

    tools: List[Dict[str, Any]] = []
    for tool in canonical.get("tools") or []:
        if not isinstance(tool, dict) or not tool.get("name"):
            continue
        tools.append(
            {
                "type": "function",
                "name": str(tool["name"]),
                "description": str(tool.get("description") or ""),
                "parameters": tool.get("input_schema")
                if isinstance(tool.get("input_schema"), dict)
                else {},
            }
        )
    if tools:
        body["tools"] = tools

    choice = canonical.get("tool_choice")
    if isinstance(choice, dict):
        mode = choice.get("mode")
        if mode in ("auto", "none", "required"):
            body["tool_choice"] = mode
        elif mode == "tool" and choice.get("name"):
            body["tool_choice"] = {"type": "function", "name": str(choice["name"])}

    extra = canonical.get("extra") if isinstance(canonical.get("extra"), dict) else {}
    if isinstance(canonical.get("max_tokens"), int):
        body["max_output_tokens"] = canonical["max_tokens"]
    if isinstance(canonical.get("temperature"), (int, float)):
        body["temperature"] = canonical["temperature"]
    if isinstance(canonical.get("top_p"), (int, float)):
        body["top_p"] = canonical["top_p"]
    if canonical.get("stream"):
        body["stream"] = True
    if extra.get("reasoning_effort"):
        body["reasoning"] = {"effort": extra["reasoning_effort"]}
    if isinstance(extra.get("text"), dict):
        body["text"] = dict(extra["text"])
    for key in ("parallel_tool_calls", "metadata", "previous_response_id", "service_tier", "store"):
        if extra.get(key) is not None:
            body[key] = extra[key]
    return body


def parse_response(body: Dict[str, Any], requested_model: Optional[str] = None) -> Dict[str, Any]:
    body = body if isinstance(body, dict) else {}
    content: List[Dict[str, Any]] = []
    has_tool_use = False
    output = body.get("output") if isinstance(body.get("output"), list) else []
    for item in output:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "message" or (kind is None and item.get("role") == "assistant"):
            for part in _parse_content(item.get("content")):
                content.append(part)
        elif kind == "function_call":
            has_tool_use = True
            content.append(
                tool_use_block(
                    item.get("call_id") or item.get("id"),
                    item.get("name"),
                    parse_json_object(item.get("arguments")),
                )
            )
        elif kind == "reasoning":
            texts: List[str] = []
            for part in item.get("summary") or []:
                if isinstance(part, dict):
                    texts.append(str(part.get("text") or ""))
                elif isinstance(part, str):
                    texts.append(part)
            if not texts:
                for part in _parse_content(item.get("content")):
                    if part.get("type") == "text":
                        texts.append(part.get("text") or "")
            signature = item.get("encrypted_content") if isinstance(item.get("encrypted_content"), str) else None
            content.append(thinking_block("".join(texts), signature))
        elif kind:
            content.append({"type": "event", "event": dict(item)})
    if not content and isinstance(body.get("output_text"), str) and body["output_text"]:
        content.append(text_block(body["output_text"]))

    status = body.get("status")
    incomplete = body.get("incomplete_details") if isinstance(body.get("incomplete_details"), dict) else {}
    reason = incomplete.get("reason")
    if status == "incomplete" and reason == "max_output_tokens":
        stop_reason = "max_tokens"
    elif status == "incomplete" and reason == "content_filter":
        stop_reason = "content_filter"
    elif has_tool_use:
        stop_reason = "tool_use"
    elif status == "failed":
        stop_reason = "other"
    else:
        stop_reason = "end_turn"

    usage_raw = body.get("usage") if isinstance(body.get("usage"), dict) else {}
    input_total = int(usage_raw.get("input_tokens") or 0)
    details = usage_raw.get("input_tokens_details")
    cached = 0
    if isinstance(details, dict) and isinstance(details.get("cached_tokens"), int):
        cached = details["cached_tokens"]
    cached = max(0, min(cached, input_total))
    usage = {
        "input_tokens": max(input_total - cached, 0),
        "output_tokens": int(usage_raw.get("output_tokens") or 0),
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
    created = body.get("created_at")
    if isinstance(created, int):
        response["created_at"] = created
    return response


def render_response(canonical: Dict[str, Any], client_model: Optional[str] = None) -> Dict[str, Any]:
    canonical = canonical if isinstance(canonical, dict) else {}
    output: List[Dict[str, Any]] = []
    pending_text: List[str] = []
    counter = 0

    def flush_text() -> None:
        nonlocal counter
        if pending_text:
            counter += 1
            output.append(
                {
                    "type": "message",
                    "id": f"msg_{counter}",
                    "role": "assistant",
                    "status": "completed",
                    "content": [
                        {"type": "output_text", "text": "".join(pending_text), "annotations": []}
                    ],
                }
            )
            pending_text.clear()

    for block in canonical.get("content") or []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text":
            pending_text.append(str(block.get("text") or ""))
        elif kind == "tool_use":
            flush_text()
            counter += 1
            tool_id = str(block.get("id") or f"call_{counter}")
            output.append(
                {
                    "type": "function_call",
                    "id": f"fc_{tool_id}",
                    "call_id": tool_id,
                    "name": str(block.get("name") or ""),
                    "arguments": dump_json(block.get("input") or {}),
                    "status": "completed",
                }
            )
        elif kind == "thinking":
            flush_text()
            counter += 1
            output.append(
                {
                    "type": "reasoning",
                    "id": f"rs_{counter}",
                    "status": "completed",
                    "summary": [{"type": "summary_text", "text": str(block.get("text") or "")}],
                }
            )
        elif kind == "event" and isinstance(block.get("event"), dict):
            flush_text()
            output.append(dict(block["event"]))
    flush_text()

    stop_reason = canonical.get("stop_reason")
    status = "completed"
    incomplete_details = None
    if stop_reason == "max_tokens":
        status = "incomplete"
        incomplete_details = {"reason": "max_output_tokens"}
    elif stop_reason == "content_filter":
        status = "incomplete"
        incomplete_details = {"reason": "content_filter"}

    usage_raw = canonical.get("usage") if isinstance(canonical.get("usage"), dict) else {}
    input_tokens = int(usage_raw.get("input_tokens") or 0)
    cache_read = int(usage_raw.get("cache_read_input_tokens") or 0)
    cache_creation = int(usage_raw.get("cache_creation_input_tokens") or 0)
    input_total = input_tokens + cache_read + cache_creation
    output_tokens = int(usage_raw.get("output_tokens") or 0)
    usage: Dict[str, Any] = {
        "input_tokens": input_total,
        "output_tokens": output_tokens,
        "total_tokens": input_total + output_tokens,
    }
    if cache_read:
        usage["input_tokens_details"] = {"cached_tokens": cache_read}
    output_text = join_text(canonical.get("content") or [])
    response: Dict[str, Any] = {
        "id": str(canonical.get("id") or "resp_gateway"),
        "object": "response",
        "created_at": int(canonical.get("created_at") or 0),
        "status": status,
        "model": client_model or canonical.get("model") or "",
        "output": output,
        "output_text": output_text,
        "usage": usage,
        "error": None,
    }
    if incomplete_details is not None:
        response["incomplete_details"] = incomplete_details
    return response


__all__ = ["FORMAT", "parse_request", "render_request", "parse_response", "render_response"]
