"""Session-log usage scanners (M6a).

Reads local app session logs for supported apps, extracts token usage from
Claude Code / Codex / generic JSON+JSONL session records, and inserts
idempotent ``source='session'`` usage_events via UsageService.record.
Deduplication uses deterministic request ids (app + relative file + line/index)
checked against existing session events before insert. Files are size-capped
and read-only; no session content is stored beyond token/model/timestamp.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

MAX_FILES_PER_APP = 1500
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_EVENTS_PER_FILE = 50000

APP_ROOTS: Dict[str, List[str]] = {
    "claude": ["~/.claude/projects"],
    "codex": ["~/.codex/sessions", "~/.codex/archived_sessions"],
    "gemini": ["~/.gemini/tmp", "~/.gemini/sessions"],
    "grokbuild": ["~/.grok/sessions", "~/.grokbuild/sessions"],
    "opencode": ["~/.local/share/opencode/storage", "~/.opencode"],
    "openclaw": ["~/.openclaw/agents", "~/.openclaw/sessions"],
    "hermes": ["~/.hermes/sessions"],
    "pi": ["~/.pi/sessions"],
    "mcode": ["~/.mcode/sessions", "~/.minimax/sessions"],
    "qoder": ["~/.qoder/projects", "~/.qoder/sessions"],
}
FILE_PATTERNS = {
    ".jsonl": True,
    ".json": True,
    ".log": False,
}
GENERIC_FILE_HINTS = ("session", "chat", "history", "conversation", "usage", "transcript", "rollout")


def _int_value(value: Any) -> int:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return 0
    return number if number > 0 else 0


def _parse_ts(value: Any) -> float:
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        number = float(value)
        if number > 1e12:
            number /= 1000.0
        return number if number > 0 else 0.0
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return 0.0
        try:
            number = float(text)
            if number > 1e12:
                number /= 1000.0
            return number if number > 0 else 0.0
        except ValueError:
            pass
        try:
            normalized = text.replace("Z", "+00:00")
            dt = datetime.fromisoformat(normalized)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            return 0.0
    return 0.0


def _first(d: Dict[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in d and d[key] not in (None, ""):
            return d[key]
    return None


def _extract_usage_dict(usage: Any, keys: Dict[str, Iterable[str]]) -> Optional[Dict[str, int]]:
    if not isinstance(usage, dict):
        return None
    input_tokens = _int_value(_first(usage, keys["input"]))
    output_tokens = _int_value(_first(usage, keys["output"]))
    cache_read = _int_value(_first(usage, keys["cache_read"]))
    cache_write = _int_value(_first(usage, keys["cache_write"]))
    if not (input_tokens or output_tokens or cache_read or cache_write):
        return None
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_tokens": cache_read,
        "cache_write_tokens": cache_write,
    }


CLAUDE_KEYS = {
    "input": ("input_tokens",),
    "output": ("output_tokens",),
    "cache_read": ("cache_read_input_tokens", "cache_read_tokens"),
    "cache_write": ("cache_creation_input_tokens", "cache_write_tokens"),
}
CODEX_KEYS = {
    "input": ("input_tokens", "prompt_tokens"),
    "output": ("output_tokens", "completion_tokens"),
    "cache_read": ("cached_input_tokens", "cache_read_input_tokens", "cached_tokens"),
    "cache_write": ("cache_write_input_tokens", "cache_write_tokens"),
}
GENERIC_KEYS = {
    "input": ("input_tokens", "prompt_tokens", "tokens_in", "input"),
    "output": ("output_tokens", "completion_tokens", "tokens_out", "output"),
    "cache_read": ("cache_read_input_tokens", "cache_read_tokens", "cached_input_tokens", "cached_tokens"),
    "cache_write": ("cache_creation_input_tokens", "cache_write_tokens", "cache_creation_tokens"),
}


def _scan_text(app_id: str, rel: str, text: str, is_jsonl: bool) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    if app_id == "claude":
        return _scan_claude(rel, text, events)
    if app_id == "codex":
        return _scan_codex(rel, text, events)
    return _scan_generic(app_id, rel, text, is_jsonl, events)


def _scan_claude(rel: str, text: str, events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    for line_no, line in enumerate(text.splitlines()):
        line = line.strip()
        if not line or line[0] != "{":
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        message = obj.get("message") if isinstance(obj.get("message"), dict) else obj
        usage = message.get("usage") if isinstance(message, dict) else None
        if not isinstance(usage, dict):
            usage = obj.get("usage")
        tokens = _extract_usage_dict(usage, CLAUDE_KEYS)
        if not tokens:
            continue
        model = str(message.get("model") or obj.get("model") or "")
        ts = _parse_ts(obj.get("timestamp") or message.get("timestamp"))
        rid = str(obj.get("requestId") or obj.get("uuid") or message.get("id") or "line-%d" % line_no)
        events.append(
            {
                "app_id": "claude",
                "source": "session",
                "request_id": f"session:claude:{rel}:{rid}",
                "ts": ts,
                "model": model,
                "requested_model": model,
                "provider_label": "Claude Code",
                "status_code": 200,
                "details": {"session_file": rel},
                **tokens,
            }
        )
    return events


def _walk_codex_tokens(obj: Any, out: List[Tuple[Dict[str, Any], Dict[str, Any]]]) -> None:
    if isinstance(obj, dict):
        if obj.get("type") == "token_count":
            info = obj.get("info") if isinstance(obj.get("info"), dict) else {}
            last = info.get("last_token_usage") if isinstance(info.get("last_token_usage"), dict) else None
            if last is not None:
                out.append((obj, last))
        for value in obj.values():
            if isinstance(value, (dict, list)):
                _walk_codex_tokens(value, out)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                _walk_codex_tokens(item, out)


def _scan_codex(rel: str, text: str, events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    for line_no, line in enumerate(text.splitlines()):
        line = line.strip()
        if not line or line[0] != "{":
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        found: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        _walk_codex_tokens(obj, found)
        index = 0
        for parent, last in found:
            tokens = _extract_usage_dict(last, CODEX_KEYS)
            if not tokens:
                continue
            cached = tokens["cache_read_tokens"]
            raw_input = tokens["input_tokens"]
            tokens["input_tokens"] = max(0, raw_input - cached) if cached and cached <= raw_input else raw_input
            model = str(parent.get("model") or obj.get("model") or "")
            ts = _parse_ts(obj.get("timestamp") or parent.get("timestamp"))
            events.append(
                {
                    "app_id": "codex",
                    "source": "session",
                    "request_id": f"session:codex:{rel}:{line_no}:{index}",
                    "ts": ts,
                    "model": model,
                    "requested_model": model,
                    "provider_label": "Codex",
                    "status_code": 200,
                    "details": {"session_file": rel},
                    **tokens,
                }
            )
            index += 1
    return events


def _walk_generic_usage(
    node: Any,
    parent_meta: Dict[str, Any],
    path_ids: str,
    out: List[Tuple[Dict[str, int], Dict[str, Any], str]],
) -> None:
    if isinstance(node, dict):
        meta = dict(parent_meta)
        for key in ("model", "model_id", "requested_model"):
            if isinstance(node.get(key), str) and node.get(key):
                meta["model"] = node[key]
        for key in ("ts", "timestamp", "created_at", "time"):
            if key in node and node[key] not in (None, ""):
                meta["ts"] = node[key]
                break
        for key in ("id", "requestId", "uuid", "message_id"):
            if isinstance(node.get(key), str) and node.get(key):
                meta["id"] = node[key]
                break
        for usage_key in ("usage", "tokens", "token_usage", "usage_stats"):
            usage = node.get(usage_key)
            if isinstance(usage, dict):
                tokens = _extract_usage_dict(usage, GENERIC_KEYS)
                if tokens:
                    out.append((tokens, dict(meta), path_ids))
        for key, value in node.items():
            if key in ("usage", "tokens", "token_usage", "usage_stats", "total_token_usage"):
                continue
            if isinstance(value, (dict, list)):
                _walk_generic_usage(value, meta, path_ids + "/" + str(key), out)
    elif isinstance(node, list):
        for index, item in enumerate(node):
            if isinstance(item, (dict, list)):
                _walk_generic_usage(item, parent_meta, path_ids + f"[{index}]", out)


def _scan_generic(
    app_id: str, rel: str, text: str, is_jsonl: bool, events: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    records: List[Any] = []
    if is_jsonl:
        for line_no, line in enumerate(text.splitlines()):
            line = line.strip()
            if not line or line[0] not in "{[":
                continue
            try:
                records.append((line_no, json.loads(line)))
            except ValueError:
                continue
    else:
        try:
            parsed = json.loads(text)
        except ValueError:
            return events
        if isinstance(parsed, list):
            for index, item in enumerate(parsed[:MAX_EVENTS_PER_FILE]):
                records.append((index, item))
        elif isinstance(parsed, dict):
            records.append((0, parsed))
    for line_no, obj in records:
        found: List[Tuple[Dict[str, int], Dict[str, Any], str]] = []
        _walk_generic_usage(obj, {}, f"line{line_no}", found)
        seen_positions = {}
        for tokens, meta, path_ids in found:
            position = seen_positions.get(path_ids, 0)
            seen_positions[path_ids] = position + 1
            model = str(meta.get("model") or "")
            rid = str(meta.get("id") or f"{path_ids}:{position}")
            events.append(
                {
                    "app_id": app_id,
                    "source": "session",
                    "request_id": f"session:{app_id}:{rel}:{rid}:{position}",
                    "ts": _parse_ts(meta.get("ts")),
                    "model": model,
                    "requested_model": model,
                    "provider_label": app_id,
                    "status_code": 200,
                    "details": {"session_file": rel},
                    **tokens,
                }
            )
    return events


class UsageScanner:
    def __init__(
        self,
        store: Any,
        usage_service: Any,
        *,
        home: Optional[Path] = None,
        roots: Optional[Dict[str, List[Path]]] = None,
        clock: Any = None,
    ) -> None:
        self.store = store
        self.usage = usage_service
        self.home = Path(home) if home is not None else Path.home()
        self.clock = clock or time.time
        self.roots = roots if roots is not None else self.default_roots()

    def _now(self) -> float:
        try:
            return float(self.clock())
        except Exception:  # noqa: BLE001
            return time.time()

    def default_roots(self) -> Dict[str, List[Path]]:
        result: Dict[str, List[Path]] = {}
        for app_id, patterns in APP_ROOTS.items():
            paths: List[Path] = []
            for pattern in patterns:
                if pattern.startswith("~/"):
                    paths.append(self.home / pattern[2:])
                else:
                    paths.append(Path(pattern))
            result[app_id] = paths
        return result

    def _iter_files(self, app_id: str) -> List[Path]:
        files: List[Path] = []
        for root in self.roots.get(app_id, []):
            if not root or not root.exists():
                continue
            try:
                if root.is_file():
                    candidates = [root]
                else:
                    candidates = []
                    for dirpath, _dirnames, filenames in os.walk(root):
                        for filename in filenames:
                            suffix = Path(filename).suffix.lower()
                            if suffix not in (".jsonl", ".json"):
                                continue
                            if app_id not in ("claude", "codex") and not any(
                                hint in filename.lower() or hint in dirpath.lower()
                                for hint in GENERIC_FILE_HINTS
                            ):
                                continue
                            candidates.append(Path(dirpath) / filename)
                            if len(candidates) >= MAX_FILES_PER_APP:
                                break
                        if len(candidates) >= MAX_FILES_PER_APP:
                            break
            except OSError:
                continue
            for path in candidates:
                if path not in files and path.is_file():
                    files.append(path)
                if len(files) >= MAX_FILES_PER_APP:
                    break
        files.sort(key=lambda item: str(item))
        return files[:MAX_FILES_PER_APP]

    def _existing_request_ids(self) -> set:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT request_id FROM usage_events WHERE source='session' "
                "AND request_id IS NOT NULL"
            ).fetchall()
        return {row["request_id"] for row in rows}

    def scan(self, app_id: Optional[str] = None) -> Dict[str, Any]:
        apps = [app_id] if app_id else sorted(self.roots.keys())
        existing = self._existing_request_ids()
        inserted = 0
        scanned_sessions = 0
        scanned_files = 0
        sources: List[str] = []
        skipped_duplicates = 0
        skipped_invalid = 0
        now = self._now()
        for current_app in apps:
            if current_app not in self.roots:
                continue
            app_inserted = 0
            files = self._iter_files(current_app)
            for path in files:
                try:
                    stat = path.stat()
                    if stat.st_size <= 0 or stat.st_size > MAX_FILE_BYTES:
                        continue
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                try:
                    rel = str(path.relative_to(self.home))
                except ValueError:
                    rel = str(path)
                is_jsonl = path.suffix.lower() == ".jsonl"
                events = _scan_text(current_app, rel, text, is_jsonl)
                scanned_files += 1
                file_had_event = False
                for event in events[:MAX_EVENTS_PER_FILE]:
                    rid = event.get("request_id") or ""
                    if not rid:
                        skipped_invalid += 1
                        continue
                    if rid in existing:
                        skipped_duplicates += 1
                        continue
                    if not event.get("ts"):
                        event["ts"] = now
                    event.setdefault("details", {})["scanned_at"] = now
                    try:
                        self.usage.record(event)
                    except Exception:  # noqa: BLE001
                        skipped_invalid += 1
                        continue
                    existing.add(rid)
                    inserted += 1
                    app_inserted += 1
                    file_had_event = True
                if file_had_event:
                    scanned_sessions += 1
            if app_inserted or files:
                if current_app not in sources:
                    sources.append(current_app)
        return {
            "ok": True,
            "scanned_sessions": scanned_sessions,
            "scanned_files": scanned_files,
            "inserted": inserted,
            "skipped_duplicates": skipped_duplicates,
            "skipped_invalid": skipped_invalid,
            "sources": sources,
            "app_id": app_id or None,
        }


__all__ = ["UsageScanner", "APP_ROOTS", "default_roots"]

def default_roots(home: Optional[Path] = None) -> Dict[str, List[Path]]:
    return UsageScanner(None, None, home=home).default_roots()
