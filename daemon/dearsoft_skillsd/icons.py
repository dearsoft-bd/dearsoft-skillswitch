"""Custom icon library (M1a-13, CC Switch parity B9).

Stores user-uploaded 96×96 PNG icons in the ``custom_icons`` table (migration
v2). The renderer converts PNG/JPG/WebP/SVG uploads to a 96×96 PNG via canvas
before calling the API; the daemon validates the PNG signature, size (2 MB
limit) and dimensions (up to 1024×1024) and never accepts arbitrary bytes.

A card references an icon with the stable string ``custom:<icon id>``. The
built-in icon set is exposed alongside My Icons for the picker. Deleting an
icon removes it from My Icons only; existing cards keep their reference and
are not modified.
"""

from __future__ import annotations

import base64
import binascii
import re
import sqlite3
import struct
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

MAX_ICON_BYTES = 2 * 1024 * 1024
MAX_ICON_DIMENSION = 1024
MAX_CUSTOM_ICONS = 200
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
CUSTOM_ICON_PREFIX = "custom:"
ICON_NAME_MAX = 80

BUILTIN_ICONS: tuple[str, ...] = (
    "dearsoft-ai",
    "anthropic",
    "openai",
    "gemini",
    "deepseek",
    "kimi",
    "zhipu",
    "minimax",
    "qwen",
    "siliconflow",
    "xai",
    "groq",
    "mistral",
    "volcengine",
    "xiaomi",
    "baidu",
    "tencent",
    "stepfun",
    "01ai",
    "baichuan",
    "sensenova",
    "spark",
    "modelscope",
    "qiniu",
    "ppio",
    "longcat",
    "opencode",
    "nvidia",
    "together",
    "fireworks",
    "cerebras",
    "sambanova",
    "nebius",
    "deepinfra",
    "novita",
    "hyperbolic",
    "lambda",
    "perplexity",
    "cohere",
    "upstage",
    "baseten",
    "featherless",
    "ai21",
    "cometapi",
    "packycode",
    "openrouter",
    "github",
    "huggingface",
    "vercel",
    "requesty",
    "unify",
    "chutes",
    "aimlapi",
    "302ai",
    "aihubmix",
    "dmxapi",
    "newapi",
    "oneapi",
    "cloudflare",
    "nanogpt",
    "venice",
    "electronhub",
    "redpill",
    "kluster",
    "runpod",
    "azure",
    "bedrock",
    "vertex",
    "databricks",
    "ollama",
    "lmstudio",
    "llamacpp",
    "vllm",
    "localai",
    "litellm",
    "claude",
    "codex",
    "copilot",
    "workbuddy",
    "codebuddy",
    "qoder",
)


def icon_ref(icon_id: str) -> str:
    return f"{CUSTOM_ICON_PREFIX}{icon_id}"


def _png_dimensions(data: bytes) -> tuple[int, int]:
    if len(data) < 24 or data[12:16] != b"IHDR":
        raise ValueError("invalid PNG image")
    width, height = struct.unpack(">II", data[16:24])
    if width <= 0 or height <= 0:
        raise ValueError("invalid PNG dimensions")
    return width, height


def decode_icon_data(data: Any) -> bytes:
    if isinstance(data, (bytes, bytearray)):
        raw = bytes(data)
    elif isinstance(data, str):
        text = data.strip()
        if not text:
            raise ValueError("icon data is empty")
        if text.startswith("data:"):
            if "," not in text:
                raise ValueError("invalid icon data URL")
            header, payload = text.split(",", 1)
            header_parts = [part.strip().lower() for part in header.split(";")]
            if not header_parts or header_parts[0] != "data:image/png" or "base64" not in header_parts:
                raise ValueError("icon must be a PNG data URL")
            compact = "".join(payload.split())
        else:
            compact = "".join(text.split())
        if not compact:
            raise ValueError("icon data is empty")
        try:
            raw = base64.b64decode(compact, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("invalid base64 icon data") from exc
    else:
        raise ValueError("icon data must be a PNG data URL or base64 string")
    if not raw:
        raise ValueError("icon data is empty")
    if len(raw) > MAX_ICON_BYTES:
        raise ValueError("icon is too large (maximum 2 MB)")
    if not raw.startswith(PNG_SIGNATURE):
        raise ValueError("icon must be a PNG image")
    return raw


def _validate_name(name: Any) -> str:
    if not isinstance(name, str):
        raise ValueError("name must be a string")
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("name is required")
    if len(cleaned) > ICON_NAME_MAX:
        raise ValueError(f"name must be at most {ICON_NAME_MAX} characters")
    return cleaned


class CustomIconStore:
    def __init__(self, store: Any) -> None:
        self.store = store

    @staticmethod
    def _metadata(row: Any, *, include_data: bool = False) -> Dict[str, Any]:
        blob = bytes(row["png_blob"])
        width, height = _png_dimensions(blob)
        result: Dict[str, Any] = {
            "id": row["id"],
            "ref": icon_ref(row["id"]),
            "name": row["name"],
            "width": width,
            "height": height,
            "size_bytes": len(blob),
            "created_at": row["created_at"],
        }
        if include_data:
            result["data_url"] = (
                "data:image/png;base64," + base64.b64encode(blob).decode("ascii")
            )
        return result

    def list_icons(self) -> List[Dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM custom_icons ORDER BY created_at, name, id"
            ).fetchall()
        return [self._metadata(dict(row)) for row in rows]

    def list_payload(self) -> Dict[str, Any]:
        return {
            "icons": self.list_icons(),
            "builtin": list(BUILTIN_ICONS),
            "max_bytes": MAX_ICON_BYTES,
            "max_dimension": MAX_ICON_DIMENSION,
            "ref_prefix": CUSTOM_ICON_PREFIX,
        }

    def get_icon(self, icon_id: str, *, include_data: bool = False) -> Optional[Dict[str, Any]]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM custom_icons WHERE id=?", (icon_id,)
            ).fetchone()
        if row is None:
            return None
        return self._metadata(dict(row), include_data=include_data)

    def create_icon(self, name: Any, data: Any) -> Dict[str, Any]:
        cleaned_name = _validate_name(name)
        raw = decode_icon_data(data)
        width, height = _png_dimensions(raw)
        if width > MAX_ICON_DIMENSION or height > MAX_ICON_DIMENSION:
            raise ValueError(
                f"icon dimensions must be at most {MAX_ICON_DIMENSION}x{MAX_ICON_DIMENSION}"
            )
        icon_id = f"icon-{uuid.uuid4().hex[:12]}"
        now = time.time()
        with self.store._lock:
            count = self.store._conn.execute(
                "SELECT COUNT(*) FROM custom_icons"
            ).fetchone()[0]
            if int(count) >= MAX_CUSTOM_ICONS:
                raise ValueError("too many custom icons")
            try:
                self.store._conn.execute(
                    "INSERT INTO custom_icons (id, name, png_blob, created_at) VALUES (?,?,?,?)",
                    (icon_id, cleaned_name, sqlite3.Binary(raw), now),
                )
                self.store._conn.commit()
            except Exception:
                self.store._conn.rollback()
                raise
        return self.get_icon(icon_id)  # type: ignore[return-value]

    def rename_icon(self, icon_id: str, name: Any) -> Dict[str, Any]:
        cleaned_name = _validate_name(name)
        with self.store._lock:
            cursor = self.store._conn.execute(
                "UPDATE custom_icons SET name=? WHERE id=?", (cleaned_name, icon_id)
            )
            self.store._conn.commit()
        if cursor.rowcount == 0:
            raise KeyError("icon_not_found")
        return self.get_icon(icon_id)  # type: ignore[return-value]

    def count_usage(self, icon_id: str) -> int:
        ref = icon_ref(icon_id)
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT COUNT(*) FROM app_providers WHERE icon=?", (ref,)
            ).fetchone()
        return int(row[0]) if row is not None else 0

    def delete_icon(self, icon_id: str) -> bool:
        with self.store._lock:
            cursor = self.store._conn.execute(
                "DELETE FROM custom_icons WHERE id=?", (icon_id,)
            )
            self.store._conn.commit()
        return cursor.rowcount > 0


__all__ = [
    "BUILTIN_ICONS",
    "CUSTOM_ICON_PREFIX",
    "CustomIconStore",
    "MAX_CUSTOM_ICONS",
    "MAX_ICON_BYTES",
    "MAX_ICON_DIMENSION",
    "PNG_SIGNATURE",
    "decode_icon_data",
    "icon_ref",
]
