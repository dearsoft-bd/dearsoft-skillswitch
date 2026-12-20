"""Client-format aware gateway errors (M2)."""

from __future__ import annotations

from typing import Any, Dict, Optional

_ANTHROPIC_TYPES = {
    400: "invalid_request_error",
    401: "authentication_error",
    403: "permission_error",
    404: "not_found_error",
    413: "request_too_large",
    429: "rate_limit_error",
    500: "api_error",
    529: "overloaded_error",
}

_OPENAI_TYPES = {
    400: "invalid_request_error",
    401: "authentication_error",
    403: "permission_error",
    404: "not_found_error",
    413: "invalid_request_error",
    429: "rate_limit_error",
    500: "server_error",
    503: "server_error",
}

_GEMINI_STATUS = {
    400: "INVALID_ARGUMENT",
    401: "UNAUTHENTICATED",
    403: "PERMISSION_DENIED",
    404: "NOT_FOUND",
    429: "RESOURCE_EXHAUSTED",
    500: "INTERNAL",
    503: "UNAVAILABLE",
    504: "DEADLINE_EXCEEDED",
}


def normalize_status(status: Any, default: int = 500) -> int:
    try:
        value = int(status)
    except (TypeError, ValueError):
        return default
    if value < 400 or value > 599:
        return default
    return value


def error_payload(
    client_format: str,
    status: int,
    message: str,
    code: Optional[str] = None,
) -> Dict[str, Any]:
    status = normalize_status(status, 500)
    text = str(message or "gateway error")
    if client_format == "anthropic_messages":
        error: Dict[str, Any] = {
            "type": _ANTHROPIC_TYPES.get(status, "api_error"),
            "message": text,
        }
        if code:
            error["code"] = code
        return {"type": "error", "error": error}
    if client_format == "openai_chat":
        error = {
            "message": text,
            "type": _OPENAI_TYPES.get(status, "server_error"),
            "code": code,
        }
        return {"error": error}
    if client_format == "openai_responses":
        error = {
            "message": text,
            "type": _OPENAI_TYPES.get(status, "server_error"),
            "code": code,
            "param": None,
        }
        return {"error": error}
    if client_format == "gemini_native":
        return {
            "error": {
                "code": status,
                "message": text,
                "status": _GEMINI_STATUS.get(status, "INTERNAL"),
            }
        }
    return {"error": {"message": text, "code": code}}


def is_context_window_error(status: Any, message: Any) -> bool:
    try:
        code = int(status)
    except (TypeError, ValueError):
        code = 0
    if code not in (400, 413, 422):
        return False
    text = str(message or "").lower()
    markers = (
        "context length",
        "context_length",
        "maximum context",
        "context window",
        "too many tokens",
        "prompt is too long",
        "input is too long",
        "max_tokens exceed",
    )
    return any(marker in text for marker in markers)


def context_window_payload(client_format: str, message: str, status: int = 400) -> Dict[str, Any]:
    text = str(message or "context window exceeded")
    return error_payload(client_format, status, text, code="context_length_exceeded")


__all__ = [
    "context_window_payload",
    "error_payload",
    "is_context_window_error",
    "normalize_status",
]
