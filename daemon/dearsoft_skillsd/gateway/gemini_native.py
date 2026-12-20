"""Gemini native generateContent wire format <-> canonical (Gateway v2)."""

from __future__ import annotations

import json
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
    text_block,
    thinking_block,
    tool_use_block,
)

FORMAT = "gemini_native"

_GEMINI_STOP_TO_CANONICAL = {
    "STOP": "end_turn",
    "MAX_TOKENS": "max_tokens",
    "SAFETY": "content_filter",
    "RECITATION": "content_filter",
    "BLOCKLIST": "content_filter",
    "PROHIBITED_CONTENT": "content_filter",
    "SPII": "content_filter",
    "MALFORMED_FUNCTION_CALL": "tool_use",
    "OTHER": "other",
}

_STOP_FROM_CANONICAL = {
    "end_turn": "STOP",
    "stop_sequence": "STOP",
    "tool_use": "STOP",
    "max_tokens": "MAX_TOKENS",
    "content_filter": "SAFETY",
    "other": "OTHER",
}


def _get(d: Any, camel: str, snake: str) -> Any:
    if not isinstance(d, dict):
        return None
    if camel in d:
        return d[camel]
    return d.get(snake)


def _parse_inline_image(data: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(data, dict):
        return None
    mime = data.get("mimeType") or data.get("mime_type") or "image/png"
    return image_block_base64(str(mime), str(data.get("data") or ""))


def _parse_file_image(data: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(data, dict):
        return None
    uri = data.get("fileUri") or data.get("file_uri") or ""
    if not uri:
        return None
    return image_block_url(str(uri))


def parse_request(
    body: Dict[str, Any],
    model: Optional[str] = None,
    stream: bool = False,
) -> Dict[str, Any]:
    body = body if isinstance(body, dict) else {}
    request = new_request(str(body.get("model") or model or ""))
    request["stream"] = bool(stream or body.get("stream"))

    system = body.get("systemInstruction")
    if system is None:
        system = body.get("system_instruction")
    if isinstance(system, str):
        add_system_segments(request, system)
    elif isinstance(system, dict):
        texts: List[str] = []
        for part in system.get("parts") or []:
            if isinstance(part, dict) and part.get("text") is not None:
                texts.append(str(part.get("text") or ""))
            elif isinstance(part, str):
                texts.append(part)
        add_system_segments(request, "".join(texts))

    call_ids_by_name: Dict[str, List[str]] = {}
    call_counter = 0

    for content in body.get("contents") or []:
        if not isinstance(content, dict):
            continue
        role = content.get("role") or "user"
        parts = content.get("parts") or []
        if role == "model":
            blocks: List[Dict[str, Any]] = []
            for part in parts:
                if not isinstance(part, dict):
                    continue
                fc = _get(part, "functionCall", "function_call")
                if isinstance(fc, dict):
                    call_counter += 1
                    call_id = str(fc.get("id") or f"call_{call_counter}")
                    name = str(fc.get("name") or "")
                    args = fc.get("args") if isinstance(fc.get("args"), dict) else {}
                    blocks.append(tool_use_block(call_id, name, args))
                    call_ids_by_name.setdefault(name, []).append(call_id)
                    continue
                if part.get("thought") is True:
                    blocks.append(thinking_block(part.get("text", "")))
                    continue
                inline = _get(part, "inlineData", "inline_data")
                if inline is not None:
                    image = _parse_inline_image(inline)
                    if image is not None:
                        blocks.append(image)
                    continue
                file_data = _get(part, "fileData", "file_data")
                if file_data is not None:
                    image = _parse_file_image(file_data)
                    if image is not None:
                        blocks.append(image)
                    continue
                if "text" in part:
                    blocks.append(text_block(part.get("text")))
            add_message(request, "assistant", blocks)
        else:
            user_blocks: List[Dict[str, Any]] = []
            tool_results: List[Dict[str, Any]] = []
            for part in parts:
                if not isinstance(part, dict):
                    continue
                fr = _get(part, "functionResponse", "function_response")
                if isinstance(fr, dict):
                    name = str(fr.get("name") or "")
                    pending = call_ids_by_name.get(name) or []
                    if pending:
                        tool_use_id = pending.pop(0)
                    else:
                        tool_use_id = f"call_{name or call_counter}"
                    response = fr.get("response")
                    if isinstance(response, dict):
                        if isinstance(response.get("result"), str):
                            text = response["result"]
                        elif isinstance(response.get("content"), str):
                            text = response["content"]
                        else:
                            text = dump_json(response)
                    elif isinstance(response, str):
                        text = response
                    else:
                        text = dump_json(response if response is not None else {})
                    tool_results.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": tool_use_id,
                            "content": [text_block(text)],
                            "is_error": False,
                        }
                    )
                    continue
                if part.get("thought") is True:
                    user_blocks.append(thinking_block(part.get("text", "")))
                    continue
                inline = _get(part, "inlineData", "inline_data")
                if inline is not None:
                    image = _parse_inline_image(inline)
                    if image is not None:
                        user_blocks.append(image)
                    continue
                file_data = _get(part, "fileData", "file_data")
                if file_data is not None:
                    image = _parse_file_image(file_data)
                    if image is not None:
                        user_blocks.append(image)
                    continue
                if "text" in part:
                    user_blocks.append(text_block(part.get("text")))
            if user_blocks:
                add_message(request, "user", user_blocks)
            if tool_results:
                add_message(request, "tool", tool_results)

    tools: List[Dict[str, Any]] = []
    for raw_tool in body.get("tools") or []:
        if not isinstance(raw_tool, dict):
            continue
        declarations = raw_tool.get("functionDeclarations")
        if declarations is None:
            declarations = raw_tool.get("function_declarations")
        if declarations is None and raw_tool.get("name"):
            declarations = [raw_tool]
        for decl in declarations or []:
            if not isinstance(decl, dict) or not decl.get("name"):
                continue
            parameters = decl.get("parameters")
            tools.append(
                {
                    "name": str(decl.get("name")),
                    "description": str(decl.get("description") or ""),
                    "input_schema": parameters if isinstance(parameters, dict) else {},
                }
            )
    request["tools"] = tools

    tool_config = body.get("toolConfig")
    if tool_config is None:
        tool_config = body.get("tool_config")
    if isinstance(tool_config, dict):
        calling = tool_config.get("functionCallingConfig")
        if calling is None:
            calling = tool_config.get("function_calling_config")
        if isinstance(calling, dict):
            mode = str(calling.get("mode") or "").upper()
            allowed = calling.get("allowedFunctionNames")
            if allowed is None:
                allowed = calling.get("allowed_function_names")
            if mode == "AUTO":
                request["tool_choice"] = {"mode": "auto"}
            elif mode == "NONE":
                request["tool_choice"] = {"mode": "none"}
            elif mode == "ANY":
                if isinstance(allowed, list) and len(allowed) == 1:
                    request["tool_choice"] = {"mode": "tool", "name": str(allowed[0])}
                else:
                    request["tool_choice"] = {"mode": "required"}
                    if isinstance(allowed, list) and allowed:
                        request["extra"]["allowed_function_names"] = [str(x) for x in allowed]

    gc = body.get("generationConfig")
    if gc is None:
        gc = body.get("generation_config")
    if isinstance(gc, dict):
        max_tokens = _get(gc, "maxOutputTokens", "max_output_tokens")
        if isinstance(max_tokens, int):
            request["max_tokens"] = max_tokens
        if isinstance(gc.get("temperature"), (int, float)):
            request["temperature"] = float(gc["temperature"])
        top_p = _get(gc, "topP", "top_p")
        if isinstance(top_p, (int, float)):
            request["top_p"] = float(top_p)
        top_k = _get(gc, "topK", "top_k")
        if top_k is not None:
            request["extra"]["top_k"] = top_k
        stop = _get(gc, "stopSequences", "stop_sequences")
        if isinstance(stop, list):
            request["stop"] = [str(item) for item in stop if item is not None]
        candidate_count = _get(gc, "candidateCount", "candidate_count")
        if candidate_count is not None:
            request["extra"]["candidate_count"] = candidate_count
        mime = _get(gc, "responseMimeType", "response_mime_type")
        if mime:
            request["extra"]["response_mime_type"] = mime
        thinking = _get(gc, "thinkingConfig", "thinking_config")
        if isinstance(thinking, dict):
            request["extra"]["thinking_config"] = dict(thinking)

    safety = body.get("safetySettings")
    if safety is None:
        safety = body.get("safety_settings")
    if isinstance(safety, list):
        request["extra"]["safety_settings"] = list(safety)
    if body.get("cachedContent") or body.get("cached_content"):
        request["extra"]["cached_content"] = body.get("cachedContent") or body.get("cached_content")
    return request


def _render_image_part(block: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    source = block.get("source")
    if not isinstance(source, dict):
        return None
    if source.get("type") == "base64":
        return {
            "inlineData": {
                "mimeType": str(source.get("media_type") or "image/png"),
                "data": str(source.get("data") or ""),
            }
        }
    url = str(source.get("url") or "")
    if url:
        return {"fileData": {"mimeType": str(source.get("media_type") or "image/jpeg"), "fileUri": url}}
    return None


def _tool_response_object(content_blocks: Any) -> Dict[str, Any]:
    if isinstance(content_blocks, str):
        text = content_blocks
    else:
        text = join_text(content_blocks or [])
    if not text:
        return {}
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return {"result": text}
    return value if isinstance(value, dict) else {"result": value}


def render_request(canonical: Dict[str, Any], upstream_model: Optional[str] = None) -> Dict[str, Any]:
    canonical = canonical if isinstance(canonical, dict) else {}
    body: Dict[str, Any] = {"contents": []}
    contents: List[Dict[str, Any]] = body["contents"]

    def append_content(role: str, parts: List[Dict[str, Any]]) -> None:
        if not parts:
            return
        if contents and contents[-1].get("role") == role:
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": role, "parts": list(parts)})

    system_text = join_text(canonical.get("system") or [])
    if system_text:
        body["systemInstruction"] = {"parts": [{"text": system_text}]}

    tool_names_by_id: Dict[str, str] = {}
    for message in canonical.get("messages") or []:
        if not isinstance(message, dict):
            continue
        role = message.get("role")
        blocks = [b for b in message.get("content") or [] if isinstance(b, dict)]
        if role == "tool":
            parts: List[Dict[str, Any]] = []
            for block in blocks:
                if block.get("type") != "tool_result":
                    continue
                tool_id = str(block.get("tool_use_id") or "")
                name = tool_names_by_id.get(tool_id) or tool_id or "tool"
                parts.append(
                    {
                        "functionResponse": {
                            "name": name,
                            "response": _tool_response_object(block.get("content")),
                        }
                    }
                )
            append_content("user", parts)
            continue
        if role == "assistant":
            parts = []
            for block in blocks:
                kind = block.get("type")
                if kind == "text":
                    parts.append({"text": str(block.get("text") or "")})
                elif kind == "tool_use":
                    tool_id = str(block.get("id") or f"call_{len(tool_names_by_id)}")
                    name = str(block.get("name") or "")
                    tool_names_by_id[tool_id] = name
                    parts.append(
                        {
                            "functionCall": {
                                "name": name,
                                "args": block.get("input")
                                if isinstance(block.get("input"), dict)
                                else {},
                            }
                        }
                    )
                elif kind == "thinking":
                    parts.append({"text": str(block.get("text") or ""), "thought": True})
            append_content("model", parts)
            continue
        # user message
        parts = []
        pending_results: List[Dict[str, Any]] = []
        for block in blocks:
            kind = block.get("type")
            if kind == "text":
                parts.append({"text": str(block.get("text") or "")})
            elif kind == "image":
                image_part = _render_image_part(block)
                if image_part is not None:
                    parts.append(image_part)
            elif kind == "tool_result":
                tool_id = str(block.get("tool_use_id") or "")
                name = tool_names_by_id.get(tool_id) or tool_id or "tool"
                pending_results.append(
                    {
                        "functionResponse": {
                            "name": name,
                            "response": _tool_response_object(block.get("content")),
                        }
                    }
                )
        append_content("user", pending_results)
        append_content("user", parts)

    tools: List[Dict[str, Any]] = []
    for tool in canonical.get("tools") or []:
        if not isinstance(tool, dict) or not tool.get("name"):
            continue
        declaration: Dict[str, Any] = {
            "name": str(tool["name"]),
            "description": str(tool.get("description") or ""),
            "parameters": tool.get("input_schema")
            if isinstance(tool.get("input_schema"), dict)
            else {},
        }
        tools.append(declaration)
    if tools:
        body["tools"] = [{"functionDeclarations": tools}]

    choice = canonical.get("tool_choice")
    extra = canonical.get("extra") if isinstance(canonical.get("extra"), dict) else {}
    if isinstance(choice, dict):
        mode = choice.get("mode")
        calling: Dict[str, Any] = {}
        if mode == "auto":
            calling["mode"] = "AUTO"
        elif mode == "none":
            calling["mode"] = "NONE"
        elif mode == "required":
            calling["mode"] = "ANY"
        elif mode == "tool" and choice.get("name"):
            calling["mode"] = "ANY"
            calling["allowedFunctionNames"] = [str(choice["name"])]
        if calling:
            body["toolConfig"] = {"functionCallingConfig": calling}
    elif isinstance(extra.get("allowed_function_names"), list) and extra["allowed_function_names"]:
        body["toolConfig"] = {
            "functionCallingConfig": {
                "mode": "ANY",
                "allowedFunctionNames": [str(x) for x in extra["allowed_function_names"]],
            }
        }

    gc: Dict[str, Any] = {}
    if isinstance(canonical.get("temperature"), (int, float)):
        gc["temperature"] = canonical["temperature"]
    if isinstance(canonical.get("top_p"), (int, float)):
        gc["topP"] = canonical["top_p"]
    if extra.get("top_k") is not None:
        gc["topK"] = extra["top_k"]
    if isinstance(canonical.get("max_tokens"), int):
        gc["maxOutputTokens"] = canonical["max_tokens"]
    if canonical.get("stop"):
        gc["stopSequences"] = list(canonical["stop"])
    if extra.get("candidate_count") is not None:
        gc["candidateCount"] = extra["candidate_count"]
    if extra.get("response_mime_type"):
        gc["responseMimeType"] = extra["response_mime_type"]
    if isinstance(extra.get("thinking_config"), dict):
        gc["thinkingConfig"] = dict(extra["thinking_config"])
    if gc:
        body["generationConfig"] = gc
    if isinstance(extra.get("safety_settings"), list):
        body["safetySettings"] = list(extra["safety_settings"])
    if extra.get("cached_content"):
        body["cachedContent"] = extra["cached_content"]
    return body


def parse_response(body: Dict[str, Any], requested_model: Optional[str] = None) -> Dict[str, Any]:
    body = body if isinstance(body, dict) else {}
    candidates = body.get("candidates") if isinstance(body.get("candidates"), list) else []
    candidate = candidates[0] if candidates and isinstance(candidates[0], dict) else {}
    content = candidate.get("content") if isinstance(candidate.get("content"), dict) else {}
    parts = content.get("parts") if isinstance(content.get("parts"), list) else []
    blocks: List[Dict[str, Any]] = []
    tool_counter = 0
    has_tool = False
    for part in parts:
        if not isinstance(part, dict):
            continue
        fc = _get(part, "functionCall", "function_call")
        if isinstance(fc, dict):
            tool_counter += 1
            has_tool = True
            blocks.append(
                tool_use_block(
                    fc.get("id") or f"call_{tool_counter}",
                    fc.get("name"),
                    fc.get("args") if isinstance(fc.get("args"), dict) else {},
                )
            )
        elif part.get("thought") is True:
            blocks.append(thinking_block(part.get("text", "")))
        elif "text" in part:
            blocks.append(text_block(part.get("text")))

    finish_raw = str(candidate.get("finishReason") or candidate.get("finish_reason") or "").upper()
    if finish_raw in _GEMINI_STOP_TO_CANONICAL:
        stop_reason = _GEMINI_STOP_TO_CANONICAL[finish_raw]
    else:
        stop_reason = "end_turn"
    if finish_raw == "MALFORMED_FUNCTION_CALL" or (has_tool and stop_reason in ("end_turn", "other")):
        stop_reason = "tool_use"
    elif has_tool and not finish_raw:
        stop_reason = "tool_use"

    usage_raw = body.get("usageMetadata")
    if not isinstance(usage_raw, dict):
        usage_raw = body.get("usage_metadata") if isinstance(body.get("usage_metadata"), dict) else {}
    prompt = int(_get(usage_raw, "promptTokenCount", "prompt_token_count") or 0)
    cached = int(_get(usage_raw, "cachedContentTokenCount", "cached_content_token_count") or 0)
    cached = max(0, min(cached, prompt))
    output_tokens = _get(usage_raw, "candidatesTokenCount", "candidates_token_count")
    if output_tokens is None:
        total = int(_get(usage_raw, "totalTokenCount", "total_token_count") or 0)
        output_tokens = max(total - prompt, 0)
    usage = {
        "input_tokens": max(prompt - cached, 0),
        "output_tokens": int(output_tokens or 0),
    }
    if cached:
        usage["cache_read_input_tokens"] = cached

    response = new_response(
        model=str(body.get("modelVersion") or requested_model or ""),
        content=blocks,
        stop_reason=stop_reason,
        usage=usage,
    )
    response["id"] = str(body.get("responseId") or body.get("response_id") or "")
    return response


def render_response(canonical: Dict[str, Any], client_model: Optional[str] = None) -> Dict[str, Any]:
    canonical = canonical if isinstance(canonical, dict) else {}
    parts: List[Dict[str, Any]] = []
    for block in canonical.get("content") or []:
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind == "text":
            parts.append({"text": str(block.get("text") or "")})
        elif kind == "tool_use":
            parts.append(
                {
                    "functionCall": {
                        "name": str(block.get("name") or ""),
                        "args": block.get("input")
                        if isinstance(block.get("input"), dict)
                        else {},
                    }
                }
            )
        elif kind == "thinking":
            parts.append({"text": str(block.get("text") or ""), "thought": True})
    if not parts:
        parts.append({"text": ""})
    finish_reason = _STOP_FROM_CANONICAL.get(canonical.get("stop_reason"), "STOP")
    usage_raw = canonical.get("usage") if isinstance(canonical.get("usage"), dict) else {}
    input_tokens = int(usage_raw.get("input_tokens") or 0)
    cache_read = int(usage_raw.get("cache_read_input_tokens") or 0)
    cache_creation = int(usage_raw.get("cache_creation_input_tokens") or 0)
    prompt_tokens = input_tokens + cache_read + cache_creation
    output_tokens = int(usage_raw.get("output_tokens") or 0)
    usage_metadata: Dict[str, Any] = {
        "promptTokenCount": prompt_tokens,
        "candidatesTokenCount": output_tokens,
        "totalTokenCount": prompt_tokens + output_tokens,
    }
    if cache_read:
        usage_metadata["cachedContentTokenCount"] = cache_read
    response: Dict[str, Any] = {
        "candidates": [
            {
                "content": {"role": "model", "parts": parts},
                "finishReason": finish_reason,
                "index": 0,
            }
        ],
        "usageMetadata": usage_metadata,
        "modelVersion": client_model or canonical.get("model") or "",
    }
    if canonical.get("id"):
        response["responseId"] = str(canonical.get("id"))
    return response


__all__ = ["FORMAT", "parse_request", "render_request", "parse_response", "render_response"]
