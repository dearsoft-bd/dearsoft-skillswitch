"""Composable canonical-request rectifiers for Gateway v2 (M2e).

The pipeline applies :class:`RectifierChain` to every canonical request before
it is rendered for the upstream format.  Each rectifier is a small pure
transformation and can be toggled per provider card / app route through the
``rectifiers`` settings object, e.g.::

    {"rectifiers": {
        "thinking": true,
        "thinking_budget": 4000,
        "opaque_state": true,
        "media_sanitizer": true,
        "max_image_bytes": 8388608,
        "classifier_guard": true,
        "cache_injector": true,
        "cache_ttl": "1h",
        "adaptive_thinking_retry": true
    }}
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Optional

THINKING_ERROR_MARKERS = (
    "thinking",
    "signature",
    "budget_tokens",
    "reasoning_content",
    "encrypted_content",
)

_CROSS_FORMAT_OPAQUE_EXTRA = (
    "previous_response_id",
    "store",
    "conversation",
    "cached_content",
)


def is_thinking_error(status: Any, message: Any) -> bool:
    try:
        code = int(status)
    except (TypeError, ValueError):
        return False
    if code not in (400, 422):
        return False
    text = str(message or "").lower()
    return any(marker in text for marker in THINKING_ERROR_MARKERS)


def _rectifier_config(settings: Any) -> Dict[str, Any]:
    if not isinstance(settings, dict):
        return {}
    nested = settings.get("rectifiers")
    config: Dict[str, Any] = {}
    if isinstance(nested, dict):
        config.update(nested)
    for key in (
        "thinking_budget",
        "max_image_bytes",
        "cache_injector",
        "cache_ttl",
        "strip_images",
        "adaptive_thinking_retry",
    ):
        if key in settings and key not in config:
            config[key] = settings[key]
    return config


def _drop_thinking_blocks(messages: List[Dict[str, Any]]) -> None:
    for message in messages:
        if not isinstance(message, dict):
            continue
        blocks = message.get("content")
        if not isinstance(blocks, list):
            continue
        filtered = [
            block
            for block in blocks
            if not (isinstance(block, dict) and block.get("type") == "thinking")
        ]
        message["content"] = filtered


def _rectify_thinking(
    canonical: Dict[str, Any],
    context: Dict[str, Any],
    config: Dict[str, Any],
) -> Dict[str, Any]:
    messages = canonical.get("messages")
    if not isinstance(messages, list):
        messages = []
    upstream_format = context.get("upstream_format")
    drop_unsigned = bool(config.get("drop_unsigned_thinking", True))
    if upstream_format == "anthropic_messages" and drop_unsigned:
        for message in messages:
            if not isinstance(message, dict) or message.get("role") != "assistant":
                continue
            blocks = message.get("content")
            if not isinstance(blocks, list):
                continue
            kept = []
            for block in blocks:
                if (
                    isinstance(block, dict)
                    and block.get("type") == "thinking"
                    and not block.get("signature")
                ):
                    continue
                kept.append(block)
            message["content"] = kept

    extra = canonical.get("extra")
    if not isinstance(extra, dict):
        extra = {}
        canonical["extra"] = extra
    budget_raw = config.get("thinking_budget")
    thinking = extra.get("thinking") if isinstance(extra.get("thinking"), dict) else None
    if isinstance(budget_raw, int) and not isinstance(budget_raw, bool) and budget_raw > 0:
        thinking = dict(thinking or {"type": "enabled"})
        thinking.setdefault("type", "enabled")
        thinking["budget_tokens"] = budget_raw
        extra["thinking"] = thinking
    if isinstance(thinking, dict) and thinking.get("type") == "enabled":
        budget = thinking.get("budget_tokens")
        if isinstance(budget, int) and not isinstance(budget, bool) and budget > 0:
            max_tokens = canonical.get("max_tokens")
            if not isinstance(max_tokens, int) or isinstance(max_tokens, bool):
                canonical["max_tokens"] = budget + 1024
            elif max_tokens <= budget:
                canonical["max_tokens"] = budget + 1024
    return canonical


def _rectify_opaque_state(
    canonical: Dict[str, Any],
    context: Dict[str, Any],
    config: Dict[str, Any],
) -> Dict[str, Any]:
    client_format = context.get("client_format")
    upstream_format = context.get("upstream_format")
    if client_format and upstream_format and client_format != upstream_format:
        extra = canonical.get("extra")
        if isinstance(extra, dict):
            for key in _CROSS_FORMAT_OPAQUE_EXTRA:
                extra.pop(key, None)
    return canonical


def _image_too_large(block: Dict[str, Any], max_bytes: int) -> bool:
    source = block.get("source")
    if not isinstance(source, dict):
        return True
    if source.get("type") == "base64":
        data = source.get("data")
        if not isinstance(data, str) or not data:
            return True
        estimated = (len(data) * 3) // 4
        return estimated > max_bytes
    if source.get("type") == "url":
        url = source.get("url")
        if not isinstance(url, str) or not url:
            return True
        if url.startswith("data:"):
            _, _, payload = url.partition(",")
            estimated = (len(payload) * 3) // 4
            return estimated > max_bytes
        return not (url.startswith("http://") or url.startswith("https://"))
    return True


def _rectify_media(
    canonical: Dict[str, Any],
    context: Dict[str, Any],
    config: Dict[str, Any],
) -> Dict[str, Any]:
    max_bytes_raw = config.get("max_image_bytes", 8 * 1024 * 1024)
    try:
        max_bytes = int(max_bytes_raw)
    except (TypeError, ValueError):
        max_bytes = 8 * 1024 * 1024
    strip_images = bool(config.get("strip_images", False))
    messages = canonical.get("messages")
    if not isinstance(messages, list):
        return canonical
    for message in messages:
        if not isinstance(message, dict):
            continue
        blocks = message.get("content")
        if not isinstance(blocks, list):
            continue
        kept = []
        for block in blocks:
            if isinstance(block, dict) and block.get("type") == "image":
                if strip_images or _image_too_large(block, max_bytes):
                    continue
            kept.append(block)
        message["content"] = kept
    return canonical


def _rectify_classifier_guard(
    canonical: Dict[str, Any],
    context: Dict[str, Any],
    config: Dict[str, Any],
) -> Dict[str, Any]:
    system = canonical.get("system")
    if isinstance(system, list):
        canonical["system"] = [
            block
            for block in system
            if not (
                isinstance(block, dict)
                and block.get("type") == "text"
                and not str(block.get("text") or "").strip()
            )
        ]
    messages = canonical.get("messages")
    if isinstance(messages, list):
        cleaned = []
        for message in messages:
            if not isinstance(message, dict):
                continue
            blocks = message.get("content")
            if isinstance(blocks, list):
                filtered = [
                    block
                    for block in blocks
                    if not (
                        isinstance(block, dict)
                        and block.get("type") == "text"
                        and not str(block.get("text") or "").strip()
                    )
                ]
                message["content"] = filtered
                if not filtered:
                    continue
            cleaned.append(message)
        canonical["messages"] = cleaned
    return canonical


def _cache_control(config: Dict[str, Any]) -> Dict[str, Any]:
    marker: Dict[str, Any] = {"type": "ephemeral"}
    ttl = config.get("cache_ttl")
    if ttl == "1h":
        marker["ttl"] = "1h"
    return marker


def _rectify_cache_injector(
    canonical: Dict[str, Any],
    context: Dict[str, Any],
    config: Dict[str, Any],
) -> Dict[str, Any]:
    if context.get("upstream_format") != "anthropic_messages":
        return canonical
    marker = _cache_control(config)
    breakpoints = 0
    system = canonical.get("system")
    if isinstance(system, list) and system:
        last = system[-1]
        if isinstance(last, dict) and last.get("type") == "text" and not last.get("cache_control"):
            last["cache_control"] = dict(marker)
            breakpoints += 1
    tools = canonical.get("tools")
    if isinstance(tools, list) and tools and breakpoints < 4:
        last_tool = tools[-1]
        if isinstance(last_tool, dict) and not last_tool.get("cache_control"):
            last_tool["cache_control"] = dict(marker)
            breakpoints += 1
    messages = canonical.get("messages")
    if isinstance(messages, list) and breakpoints < 4:
        for message in reversed(messages):
            if not isinstance(message, dict) or message.get("role") != "user":
                continue
            blocks = message.get("content")
            if isinstance(blocks, list) and blocks:
                last_block = blocks[-1]
                if isinstance(last_block, dict) and not last_block.get("cache_control"):
                    last_block["cache_control"] = dict(marker)
                    breakpoints += 1
            break
    return canonical


class RectifierChain:
    def __init__(self, settings: Any = None) -> None:
        if isinstance(settings, dict) and isinstance(settings.get("rectifiers"), dict):
            self.config = _rectifier_config(settings)
        else:
            self.config = _rectifier_config(settings)

    def _enabled(self, name: str, default: bool = True) -> bool:
        value = self.config.get(name, default)
        return bool(value)

    @property
    def adaptive_thinking_enabled(self) -> bool:
        return bool(self.config.get("adaptive_thinking_retry", True))

    def apply_request(
        self,
        canonical: Dict[str, Any],
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        ctx = context if isinstance(context, dict) else {}
        out = copy.deepcopy(canonical)
        if self._enabled("thinking", True):
            out = _rectify_thinking(out, ctx, self.config)
        if self._enabled("opaque_state", True):
            out = _rectify_opaque_state(out, ctx, self.config)
        if self._enabled("media_sanitizer", True):
            out = _rectify_media(out, ctx, self.config)
        if self._enabled("classifier_guard", True):
            out = _rectify_classifier_guard(out, ctx, self.config)
        if bool(self.config.get("cache_injector", False)):
            out = _rectify_cache_injector(out, ctx, self.config)
        return out

    def apply_response(
        self,
        canonical: Dict[str, Any],
        context: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        return copy.deepcopy(canonical)

    def retry_request(
        self,
        canonical: Dict[str, Any],
        error_message: str = "",
    ) -> Optional[Dict[str, Any]]:
        """Strip thinking state/budget after an upstream thinking error."""
        out = copy.deepcopy(canonical)
        changed = False
        extra = out.get("extra")
        if isinstance(extra, dict) and "thinking" in extra:
            extra.pop("thinking", None)
            changed = True
        messages = out.get("messages")
        if isinstance(messages, list):
            for message in messages:
                if not isinstance(message, dict):
                    continue
                blocks = message.get("content")
                if not isinstance(blocks, list):
                    continue
                filtered = [
                    block
                    for block in blocks
                    if not (
                        isinstance(block, dict)
                        and block.get("type") == "thinking"
                    )
                ]
                if len(filtered) != len(blocks):
                    changed = True
                    message["content"] = filtered
        if not changed:
            return None
        return out


__all__ = [
    "RectifierChain",
    "THINKING_ERROR_MARKERS",
    "is_thinking_error",
]
