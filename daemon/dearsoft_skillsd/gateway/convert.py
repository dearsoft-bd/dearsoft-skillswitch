"""Format-agnostic conversion helpers for Gateway v2 (M2)."""

from __future__ import annotations

import re
from typing import Any, Dict, Optional
from urllib.parse import unquote

from . import anthropic_messages, gemini_native, openai_chat, openai_responses
from .errors import (
    context_window_payload,
    error_payload,
    is_context_window_error,
)

ADAPTERS = {
    anthropic_messages.FORMAT: anthropic_messages,
    openai_chat.FORMAT: openai_chat,
    openai_responses.FORMAT: openai_responses,
    gemini_native.FORMAT: gemini_native,
}

MOUNT_PREFIXES = (
    "/grokbuild",
    "/claude-desktop",
    "/claude",
    "/codex",
    "/gemini",
    "/agy",
)

_GEMINI_PATH_RE = re.compile(
    r"^/v1(?:beta)?/models/([^/:]+):(generateContent|streamGenerateContent)$"
)


class UnknownFormatError(ValueError):
    pass


def adapter_for(name: str):
    adapter = ADAPTERS.get(name)
    if adapter is None:
        raise UnknownFormatError(f"unknown format: {name}")
    return adapter


def parse_request(
    client_format: str,
    body: Dict[str, Any],
    *,
    model: Optional[str] = None,
    stream: bool = False,
) -> Dict[str, Any]:
    adapter = adapter_for(client_format)
    if client_format == "gemini_native":
        canonical = adapter.parse_request(body, model=model, stream=stream)
    else:
        canonical = adapter.parse_request(body, model=model)
    if stream:
        canonical["stream"] = True
    return canonical


def render_request(
    upstream_format: str,
    canonical: Dict[str, Any],
    *,
    upstream_model: Optional[str] = None,
) -> Dict[str, Any]:
    adapter = adapter_for(upstream_format)
    return adapter.render_request(canonical, upstream_model=upstream_model)


def parse_response(
    upstream_format: str,
    body: Dict[str, Any],
    *,
    requested_model: Optional[str] = None,
) -> Dict[str, Any]:
    adapter = adapter_for(upstream_format)
    return adapter.parse_response(body, requested_model=requested_model)


def render_response(
    client_format: str,
    canonical: Dict[str, Any],
    *,
    client_model: Optional[str] = None,
) -> Dict[str, Any]:
    adapter = adapter_for(client_format)
    return adapter.render_response(canonical, client_model=client_model)


def convert_request(
    client_format: str,
    upstream_format: str,
    body: Dict[str, Any],
    *,
    model: Optional[str] = None,
    upstream_model: Optional[str] = None,
    stream: bool = False,
) -> Dict[str, Any]:
    canonical = parse_request(
        client_format, body, model=model, stream=stream
    )
    return render_request(
        upstream_format, canonical, upstream_model=upstream_model
    )


def convert_response(
    client_format: str,
    upstream_format: str,
    body: Dict[str, Any],
    *,
    client_model: Optional[str] = None,
    requested_model: Optional[str] = None,
) -> Dict[str, Any]:
    canonical = parse_response(
        upstream_format, body, requested_model=requested_model
    )
    return render_response(
        client_format,
        canonical,
        client_model=client_model or requested_model,
    )


def normalize_error(
    client_format: str,
    status: int,
    message: str,
    code: Optional[str] = None,
) -> Dict[str, Any]:
    if is_context_window_error(status, message):
        return context_window_payload(client_format, message, status=status)
    return error_payload(client_format, status, message, code=code)


def classify_path(path: str) -> Optional[Dict[str, Any]]:
    """Map an incoming gateway path (with optional mount prefix) to a format."""
    clean = str(path or "").split("?", 1)[0]
    mount = None
    for prefix in MOUNT_PREFIXES:
        if clean == prefix or clean.startswith(prefix + "/"):
            mount = prefix
            clean = clean[len(prefix):] or "/"
            break
    base = {
        "client_format": None,
        "operation": None,
        "model": None,
        "stream": False,
        "mount": mount,
        "path": clean,
    }
    if clean == "/v1/messages" or clean == "/messages":
        return dict(base, client_format="anthropic_messages", operation="messages")
    if clean in ("/v1/chat/completions", "/chat/completions", "/v1beta/openai/chat/completions"):
        return dict(base, client_format="openai_chat", operation="chat")
    if clean in ("/v1/responses", "/responses"):
        return dict(base, client_format="openai_responses", operation="responses")
    if clean in ("/v1/models", "/models"):
        return dict(base, operation="models")
    match = _GEMINI_PATH_RE.match(clean)
    if match:
        model = unquote(match.group(1))
        stream = match.group(2) == "streamGenerateContent"
        return dict(
            base,
            client_format="gemini_native",
            operation="gemini_generate",
            model=model,
            stream=stream,
        )
    return None


__all__ = [
    "ADAPTERS",
    "MOUNT_PREFIXES",
    "UnknownFormatError",
    "adapter_for",
    "classify_path",
    "convert_request",
    "convert_response",
    "normalize_error",
    "parse_request",
    "parse_response",
    "render_request",
    "render_response",
]
