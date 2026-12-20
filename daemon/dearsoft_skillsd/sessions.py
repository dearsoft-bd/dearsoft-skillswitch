"""Session Manager backend (M3j): scan, index, search, read, export and delete
conversation sessions from supported AI coding CLIs.

Clean-room implementation: parsers handle the documented JSON/JSONL session
layouts for the supported apps, normalize messages into a common shape, and
maintain a separate local SQLite text index (never part of app backups).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

SESSION_APPS: Dict[str, Dict[str, Any]] = {
    "claude": {
        "label": "Claude Code",
        "config_dir": ".claude",
        "subdirs": ["projects"],
        "extensions": [".jsonl"],
        "resume": "claude --resume {id}",
        "delete": True,
    },
    "codex": {
        "label": "Codex",
        "config_dir": ".codex",
        "subdirs": ["sessions", "archived_sessions"],
        "extensions": [".jsonl"],
        "resume": "codex resume {id}",
        "delete": True,
        "archived_roots": ["archived_sessions"],
    },
    "gemini": {
        "label": "Gemini CLI",
        "config_dir": ".gemini",
        "subdirs": ["tmp"],
        "extensions": [".json", ".jsonl"],
        "resume": "gemini --resume {id}",
        "delete": True,
    },
    "grokbuild": {
        "label": "Grok Build",
        "config_dir": ".grok",
        "subdirs": ["sessions", "archived_sessions"],
        "extensions": [".jsonl"],
        "resume": "grok --resume {id}",
        "delete": True,
        "archived_roots": ["archived_sessions"],
    },
    "opencode": {
        "label": "OpenCode",
        "config_dir": ".config/opencode",
        "subdirs": ["storage"],
        "extra_roots": ["~/.local/share/opencode"],
        "extensions": [".jsonl", ".json"],
        "resume": "opencode --session {id}",
        "delete": True,
    },
    "openclaw": {
        "label": "OpenClaw",
        "config_dir": ".openclaw",
        "subdirs": ["agents"],
        "extensions": [".jsonl"],
        "resume": "",
        "delete": True,
    },
    "hermes": {
        "label": "Hermes",
        "config_dir": ".hermes",
        "subdirs": ["sessions"],
        "extensions": [".jsonl"],
        "resume": "",
        "delete": True,
    },
    "pi": {
        "label": "Pi",
        "config_dir": ".pi",
        "subdirs": ["agent/sessions"],
        "extensions": [".jsonl"],
        "resume": "pi --session {id}",
        "delete": True,
    },
    "mcode": {
        "label": "MiniMax Code",
        "config_dir": ".minimax",
        "subdirs": ["v2/sqlite"],
        "extensions": [],
        "resume": "",
        "delete": False,
    },
    "qoder": {
        "label": "Qoder CLI",
        "config_dir": ".qoder",
        "subdirs": ["projects"],
        "extra_roots": ["~/.qoder-cn/projects"],
        "extensions": [".jsonl", ".json"],
        "resume": "qoder --resume {id}",
        "delete": True,
    },
}
SESSION_APP_IDS = tuple(SESSION_APPS)
INDEX_SETTING_KEY = "sessions.index_enabled"
MAX_MESSAGE_INDEX_CHARS = 20000
MAX_FILE_BYTES = 20 * 1024 * 1024
EXCERPT_RADIUS = 90


def _parse_ts(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        if number > 1e12:
            number /= 1000.0
        if number <= 0:
            return None
        return number
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            number = float(text)
            if number > 1e12:
                number /= 1000.0
            return number if number > 0 else None
        except ValueError:
            pass
        try:
            cleaned = text.replace("Z", "+00:00")
            parsed = datetime.fromisoformat(cleaned)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.timestamp()
        except ValueError:
            return None
    return None


def _collapse(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _append_message(messages: List[Dict[str, Any]], message: Dict[str, Any]) -> None:
    text = message.get("text")
    if "text" in message and not str(text or "").strip():
        return
    if (
        messages
        and messages[-1].get("role") == message.get("role")
        and messages[-1].get("kind") == message.get("kind")
        and messages[-1].get("text") == message.get("text")
    ):
        return
    messages.append(message)


def _messages_from_content(
    role: str, content: Any, ts: Optional[float]
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []

    def add_text(text: Any) -> None:
        if text is None:
            return
        value = str(text)
        if value.strip():
            _append_message(out, {"role": role, "text": value, "ts": ts})

    def add_block(block: Any) -> None:
        if isinstance(block, str):
            add_text(block)
            return
        if not isinstance(block, dict):
            return
        btype = str(block.get("type") or "").lower()
        if btype in ("text", "input_text", "output_text", "content", "markdown"):
            add_text(block.get("text") if "text" in block else block.get("content"))
            return
        if btype in ("thinking", "reasoning", "thought", "summary_text"):
            thought = block.get("thinking")
            if thought is None:
                thought = block.get("text")
            if thought is None:
                thought = block.get("summary")
            if isinstance(thought, list):
                thought = "\n".join(
                    str(item.get("text") or "") for item in thought if isinstance(item, dict)
                )
            if str(thought or "").strip():
                _append_message(
                    out,
                    {"role": "assistant", "kind": "thinking", "text": str(thought), "ts": ts},
                )
            return
        if btype in ("tool_use", "function_call", "tool_call", "custom_tool_call"):
            name = block.get("name")
            if not name and isinstance(block.get("function"), dict):
                name = block["function"].get("name")
            payload = block.get("input")
            if payload is None:
                payload = block.get("arguments")
            if payload is None:
                payload = block.get("args")
            if isinstance(payload, (dict, list)):
                serialized = json.dumps(payload, ensure_ascii=False)
            else:
                serialized = str(payload if payload is not None else "")
            out.append(
                {
                    "role": "tool",
                    "kind": "call",
                    "name": str(name or "tool"),
                    "call_id": str(block.get("id") or block.get("call_id") or ""),
                    "input": serialized,
                    "ts": ts,
                }
            )
            return
        if btype in ("tool_result", "function_call_output", "tool_call_output"):
            output = block.get("content")
            if output is None:
                output = block.get("output")
            if isinstance(output, list):
                parts = []
                for item in output:
                    if isinstance(item, dict):
                        parts.append(str(item.get("text") or item.get("content") or ""))
                    else:
                        parts.append(str(item))
                output = "\n".join(part for part in parts if part)
            out.append(
                {
                    "role": "tool",
                    "kind": "result",
                    "call_id": str(
                        block.get("tool_use_id") or block.get("call_id") or ""
                    ),
                    "output": str(output if output is not None else ""),
                    "ts": ts,
                }
            )
            return
        # Unknown block type: keep any text-like field.
        if isinstance(block.get("text"), str):
            add_text(block["text"])
        elif isinstance(block.get("content"), str):
            add_text(block["content"])

    if isinstance(content, str):
        add_text(content)
    elif isinstance(content, list):
        for block in content:
            add_block(block)
    elif isinstance(content, dict):
        add_block(content)
    return out


def _parse_claude(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    messages: List[Dict[str, Any]] = []
    meta: Dict[str, Any] = {}
    summary = ""
    for record in records:
        if not isinstance(record, dict):
            continue
        rtype = str(record.get("type") or "").lower()
        ts = _parse_ts(
            record.get("timestamp")
            or record.get("ts")
            or record.get("createdAt")
            or record.get("time")
        )
        if rtype == "summary":
            text = record.get("summary") or record.get("title") or ""
            if str(text).strip():
                summary = str(text).strip()
            continue
        if not meta.get("native_id"):
            for key in ("sessionId", "session_id", "id"):
                if record.get(key):
                    meta["native_id"] = str(record[key])
                    break
        if not meta.get("project_dir"):
            cwd = record.get("cwd") or record.get("projectDir") or record.get("project_dir")
            if isinstance(cwd, str) and cwd:
                meta["project_dir"] = cwd
        if ts and not meta.get("created_at"):
            meta["created_at"] = ts
        if rtype in ("user", "assistant", "system") or isinstance(
            record.get("message"), dict
        ):
            wrapper = record.get("message")
            if isinstance(wrapper, dict):
                role = str(wrapper.get("role") or rtype or "user")
                content = wrapper.get("content")
            else:
                role = rtype if rtype in ("user", "assistant", "system") else "user"
                content = record.get("content")
            if role in ("user", "assistant", "system"):
                for msg in _messages_from_content(role, content, ts):
                    _append_message(messages, msg)
    meta["summary"] = summary
    meta["messages"] = messages
    return meta


def _parse_codex(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    messages: List[Dict[str, Any]] = []
    meta: Dict[str, Any] = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        ts = _parse_ts(
            record.get("timestamp")
            or record.get("ts")
            or record.get("created_at")
            or record.get("time")
        )
        rtype = str(record.get("type") or "").lower()
        payload = record.get("payload")
        if not isinstance(payload, dict):
            payload = {}
        if rtype == "session_meta":
            meta["native_id"] = str(payload.get("id") or payload.get("session_id") or "")
            cwd = payload.get("cwd") or payload.get("workdir")
            if cwd:
                meta["project_dir"] = str(cwd)
            created = _parse_ts(payload.get("timestamp") or payload.get("created_at"))
            if created:
                meta["created_at"] = created
            continue
        if rtype == "response_item":
            ptype = str(payload.get("type") or "").lower()
            if ptype == "message":
                role = str(payload.get("role") or "assistant")
                if role == "developer":
                    role = "system"
                if role in ("user", "assistant", "system"):
                    for msg in _messages_from_content(role, payload.get("content"), ts):
                        _append_message(messages, msg)
            elif ptype in ("function_call", "custom_tool_call", "local_shell_call"):
                name = payload.get("name") or payload.get("tool_name") or "tool"
                args = payload.get("arguments") or payload.get("input") or payload.get("command")
                if isinstance(args, (dict, list)):
                    args = json.dumps(args, ensure_ascii=False)
                messages.append(
                    {
                        "role": "tool",
                        "kind": "call",
                        "name": str(name),
                        "call_id": str(payload.get("call_id") or payload.get("id") or ""),
                        "input": str(args if args is not None else ""),
                        "ts": ts,
                    }
                )
            elif ptype in ("function_call_output", "custom_tool_call_output"):
                messages.append(
                    {
                        "role": "tool",
                        "kind": "result",
                        "call_id": str(payload.get("call_id") or payload.get("id") or ""),
                        "output": str(payload.get("output") or payload.get("content") or ""),
                        "ts": ts,
                    }
                )
            elif ptype == "reasoning":
                summary = payload.get("summary") or payload.get("content")
                if isinstance(summary, list):
                    text = "\n".join(
                        str(item.get("text") or "")
                        for item in summary
                        if isinstance(item, dict)
                    )
                else:
                    text = str(summary or "")
                if text.strip():
                    _append_message(
                        messages,
                        {"role": "assistant", "kind": "thinking", "text": text, "ts": ts},
                    )
            continue
        if rtype == "event_msg":
            ptype = str(payload.get("type") or "").lower()
            if ptype in ("user_message", "agent_message"):
                role = "user" if ptype == "user_message" else "assistant"
                text = payload.get("message") or payload.get("text")
                if text is not None:
                    for msg in _messages_from_content(role, text, ts):
                        _append_message(messages, msg)
            continue
        if rtype in ("user", "assistant") and not payload:
            wrapper = record.get("message")
            if isinstance(wrapper, dict):
                content = wrapper.get("content")
            else:
                content = record.get("content")
            for msg in _messages_from_content(rtype, content, ts):
                _append_message(messages, msg)
    meta["messages"] = messages
    return meta


def _parse_gemini(records: List[Dict[str, Any]], wrapper: Dict[str, Any]) -> Dict[str, Any]:
    messages: List[Dict[str, Any]] = []
    meta: Dict[str, Any] = {}
    for key in ("sessionId", "session_id", "id"):
        if wrapper.get(key):
            meta["native_id"] = str(wrapper[key])
            break
    for key in ("projectDir", "project_dir", "cwd", "workdir"):
        if wrapper.get(key):
            meta["project_dir"] = str(wrapper[key])
            break
    started = _parse_ts(
        wrapper.get("startTime")
        or wrapper.get("start_time")
        or wrapper.get("createdAt")
        or wrapper.get("timestamp")
    )
    if started:
        meta["created_at"] = started
    for record in records:
        if not isinstance(record, dict):
            continue
        ts = _parse_ts(
            record.get("timestamp")
            or record.get("ts")
            or record.get("time")
            or record.get("createdAt")
        )
        rtype = str(record.get("type") or record.get("role") or "").lower()
        role = {
            "user": "user",
            "human": "user",
            "gemini": "assistant",
            "model": "assistant",
            "assistant": "assistant",
            "system": "system",
            "info": "system",
        }.get(rtype)
        if role is None:
            continue
        content = record.get("content")
        if content is None:
            content = record.get("message")
        if content is None:
            content = record.get("parts")
        if content is None:
            content = record.get("text")
        for msg in _messages_from_content(role, content, ts):
            _append_message(messages, msg)
    meta["messages"] = messages
    return meta


def _parse_generic(
    records: List[Dict[str, Any]], wrapper: Dict[str, Any]
) -> Dict[str, Any]:
    messages: List[Dict[str, Any]] = []
    meta: Dict[str, Any] = {}
    for key in ("sessionId", "session_id", "id", "conversationId"):
        if wrapper.get(key):
            meta["native_id"] = str(wrapper[key])
            break
    for key in ("projectDir", "project_dir", "cwd", "workdir", "directory"):
        if wrapper.get(key):
            meta["project_dir"] = str(wrapper[key])
            break
    started = _parse_ts(
        wrapper.get("startTime")
        or wrapper.get("start_time")
        or wrapper.get("createdAt")
        or wrapper.get("created_at")
        or wrapper.get("timestamp")
    )
    if started:
        meta["created_at"] = started
    role_map = {
        "user": "user",
        "human": "user",
        "assistant": "assistant",
        "model": "assistant",
        "gemini": "assistant",
        "ai": "assistant",
        "agent": "assistant",
        "tool": "tool",
        "function": "tool",
        "system": "system",
        "developer": "system",
    }
    for record in records:
        if not isinstance(record, dict):
            continue
        ts = _parse_ts(
            record.get("timestamp")
            or record.get("ts")
            or record.get("time")
            or record.get("createdAt")
            or record.get("created_at")
        )
        if not meta.get("native_id"):
            record_type = str(record.get("type") or "").lower()
            for key in ("sessionId", "session_id", "sessionID", "conversationId", "id"):
                value = record.get(key)
                if not value:
                    continue
                if key == "id" and record_type not in (
                    "session",
                    "meta",
                    "session_meta",
                    "thread",
                    "",
                ):
                    continue
                meta["native_id"] = str(value)
                break
        if not meta.get("project_dir"):
            for key in ("cwd", "projectDir", "project_dir", "workdir", "directory"):
                value = record.get(key)
                if isinstance(value, str) and value:
                    meta["project_dir"] = value
                    break
        candidate = record.get("message") if isinstance(record.get("message"), dict) else record
        raw_role = candidate.get("role") or record.get("role")
        if not raw_role:
            raw_type = str(record.get("type") or record.get("kind") or "").lower()
            if raw_type in role_map:
                raw_role = raw_type
        role = role_map.get(str(raw_role or "").lower())
        if role is None:
            continue
        if not meta.get("native_id"):
            for key in ("sessionId", "session_id", "sessionID", "conversationId"):
                value = record.get(key) or candidate.get(key)
                if value:
                    meta["native_id"] = str(value)
                    break
        if not meta.get("project_dir"):
            for key in ("cwd", "projectDir", "project_dir", "workdir", "directory"):
                value = record.get(key) or candidate.get(key)
                if isinstance(value, str) and value:
                    meta["project_dir"] = value
                    break
        content = candidate.get("content")
        if content is None:
            content = candidate.get("text")
        if content is None:
            content = candidate.get("parts")
        if content is None:
            content = record.get("content")
        if content is None:
            content = record.get("text")
        if content is None and isinstance(record.get("message"), str):
            content = record.get("message")
        if content is None:
            continue
        for msg in _messages_from_content(role, content, ts):
            _append_message(messages, msg)
    meta["messages"] = messages
    return meta


class SessionService:
    def __init__(
        self,
        store: Any = None,
        *,
        home: Optional[Any] = None,
        platform: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        index_path: Optional[Any] = None,
        clock: Any = None,
    ) -> None:
        self.store = store
        self.home = Path(home) if home is not None else Path.home()
        self.platform = platform
        self.env = env if env is not None else os.environ
        self.clock = clock or time.time
        default_index = self.home / ".dearsoft-skillswitch" / "session-index.db"
        self.index_path = Path(index_path) if index_path is not None else default_index
        self._lock = threading.RLock()
        self._conn: Optional[sqlite3.Connection] = None

    # -- index db --------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            self.index_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.index_path), timeout=5.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS sessions ("
                "id TEXT PRIMARY KEY, app_id TEXT, native_id TEXT, title TEXT, "
                "project_dir TEXT, source_path TEXT, created_at REAL, updated_at REAL, "
                "archived INTEGER, preview TEXT, resume_command TEXT, "
                "can_delete INTEGER, file_size INTEGER, mtime REAL, message_count INTEGER)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS messages ("
                "session_id TEXT, seq INTEGER, role TEXT, text TEXT, ts REAL, "
                "PRIMARY KEY(session_id, seq))"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)"
            )
            conn.commit()
            self._conn = conn
        return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:  # noqa: BLE001
                    pass
                self._conn = None

    def _meta_get(self, key: str) -> Optional[str]:
        conn = self._connect()
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row is not None else None

    def _meta_set(self, key: str, value: str) -> None:
        conn = self._connect()
        conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        conn.commit()

    # -- index toggle ----------------------------------------------------

    def index_enabled(self) -> bool:
        if self.store is not None:
            with self.store._lock:
                row = self.store._conn.execute(
                    "SELECT value FROM daemon_settings WHERE key=?",
                    (INDEX_SETTING_KEY,),
                ).fetchone()
            if row is not None:
                return str(row["value"]).strip().lower() not in ("0", "false", "off", "no")
            return True
        value = self._meta_get("index_enabled")
        return value is None or value != "0"

    def set_index_enabled(self, enabled: Any) -> Dict[str, Any]:
        if not isinstance(enabled, bool):
            raise ValueError("enabled must be a boolean")
        if self.store is not None:
            with self.store._lock:
                self.store._conn.execute(
                    "INSERT INTO daemon_settings (key, value) VALUES (?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (INDEX_SETTING_KEY, "1" if enabled else "0"),
                )
                self.store._conn.commit()
        else:
            self._meta_set("index_enabled", "1" if enabled else "0")
        with self._lock:
            conn = self._connect()
            if not enabled:
                conn.execute("DELETE FROM messages")
                conn.commit()
            elif self._meta_get("last_scan_at") is not None:
                self.rescan()
        return self.index_status()

    def index_status(self) -> Dict[str, Any]:
        with self._lock:
            conn = self._connect()
            row = conn.execute("SELECT COUNT(*) AS c FROM sessions").fetchone()
            msg_row = conn.execute("SELECT COUNT(*) AS c FROM messages").fetchone()
            return {
                "enabled": self.index_enabled(),
                "ready": self._meta_get("last_scan_at") is not None,
                "sessions": int(row["c"] if row else 0),
                "messages": int(msg_row["c"] if msg_row else 0),
                "path": str(self.index_path),
            }

    # -- paths -----------------------------------------------------------

    def _config_dir(self, app_id: str) -> Path:
        spec = SESSION_APPS[app_id]
        default = self.home / str(spec["config_dir"])
        if self.store is not None:
            try:
                with self.store._lock:
                    row = self.store._conn.execute(
                        "SELECT config_dir FROM app_settings WHERE app_id=?",
                        (app_id,),
                    ).fetchone()
                if row is not None and row["config_dir"]:
                    override = str(row["config_dir"])
                    if override.startswith("~"):
                        override = str(self.home) + override[1:]
                    return Path(override)
            except Exception:  # noqa: BLE001
                pass
        return default

    def _roots(self, app_id: str) -> List[Path]:
        spec = SESSION_APPS[app_id]
        base = self._config_dir(app_id)
        roots: List[Path] = []
        for sub in spec.get("subdirs", [""]):
            roots.append(base / sub if sub else base)
        for extra in spec.get("extra_roots", []):
            text = str(extra)
            if text.startswith("~"):
                text = str(self.home) + text[1:]
            roots.append(Path(text))
        return roots

    def locations(self) -> List[Dict[str, Any]]:
        result = []
        for app_id in SESSION_APP_IDS:
            spec = SESSION_APPS[app_id]
            result.append(
                {
                    "app_id": app_id,
                    "label": spec["label"],
                    "roots": [str(path) for path in self._roots(app_id)],
                    "archived": bool(spec.get("archived_roots")),
                    "delete_supported": bool(spec.get("delete", True)),
                    "resume_supported": bool(spec.get("resume")),
                }
            )
        return result

    # -- parsing ---------------------------------------------------------

    def _parse_file(
        self, app_id: str, path: Path, archived_flag: bool
    ) -> Optional[Dict[str, Any]]:
        try:
            stat = path.stat()
            if not path.is_file() or stat.st_size > MAX_FILE_BYTES:
                return None
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        suffix = path.suffix.lower()
        records: List[Dict[str, Any]] = []
        wrapper: Dict[str, Any] = {}
        if suffix == ".jsonl":
            for line in raw.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    records.append(item)
        else:
            try:
                data = json.loads(raw)
            except ValueError:
                data = None
            if isinstance(data, list):
                records = [item for item in data if isinstance(item, dict)]
            elif isinstance(data, dict):
                wrapper = data
                nested = None
                for key in ("messages", "history", "turns", "items"):
                    if isinstance(data.get(key), list):
                        nested = data[key]
                        break
                if nested is not None:
                    records = [item for item in nested if isinstance(item, dict)]
                else:
                    records = [data]
        if not records:
            return None

        if app_id == "claude":
            parsed = _parse_claude(records)
        elif app_id == "codex":
            parsed = _parse_codex(records)
        elif app_id == "gemini":
            parsed = _parse_gemini(records, wrapper)
        else:
            parsed = _parse_generic(records, wrapper)

        messages: List[Dict[str, Any]] = parsed.get("messages") or []
        if not messages and not parsed.get("summary"):
            return None
        spec = SESSION_APPS[app_id]
        native_id = str(parsed.get("native_id") or path.stem)
        summary = str(parsed.get("summary") or "").strip()
        first_user = ""
        for msg in messages:
            if msg.get("role") == "user" and msg.get("kind") is None and msg.get("text"):
                first_user = _collapse(msg["text"])
                if first_user:
                    break
        title = summary or first_user or native_id
        if len(title) > 120:
            title = title[:117] + "…"
        preview = ""
        for msg in reversed(messages):
            if msg.get("role") in ("assistant", "user") and msg.get("kind") is None and msg.get("text"):
                preview = _collapse(msg["text"])
                break
        if len(preview) > 200:
            preview = preview[:197] + "…"

        timestamps = [m.get("ts") for m in messages if isinstance(m.get("ts"), (int, float))]
        if parsed.get("created_at"):
            timestamps.append(parsed["created_at"])
        created_at = min(timestamps) if timestamps else float(stat.st_mtime)
        updated_at = max(timestamps) if timestamps else float(stat.st_mtime)
        if parsed.get("created_at"):
            created_at = min(created_at, float(parsed["created_at"]))
        project_dir = str(parsed.get("project_dir") or "")
        resume_template = str(spec.get("resume") or "")
        token = re.sub(r"[^A-Za-z0-9._-]+", "", native_id)[:120]
        resume_command = resume_template.format(id=token) if resume_template and token else ""
        can_delete = bool(spec.get("delete", True)) and path.is_file()
        digest = hashlib.sha1(f"{app_id}:{path}".encode("utf-8")).hexdigest()[:12]
        session_id = f"{app_id}-{digest}"
        return {
            "id": session_id,
            "app_id": app_id,
            "label": spec["label"],
            "native_id": native_id,
            "title": title,
            "project_dir": project_dir,
            "source_path": str(path),
            "created_at": created_at,
            "updated_at": updated_at,
            "archived": bool(archived_flag),
            "preview": preview,
            "resume_command": resume_command,
            "resume_cwd": project_dir or str(path.parent),
            "can_delete": can_delete,
            "file_size": int(stat.st_size),
            "mtime": float(stat.st_mtime),
            "message_count": len(messages),
            "messages": messages,
        }

    def _iter_files(self, app_id: str) -> Iterable[Tuple[Path, Path, bool]]:
        spec = SESSION_APPS[app_id]
        extensions = tuple(spec.get("extensions", []))
        if not extensions:
            return
        archived_names = set(spec.get("archived_roots", []))
        base = self._config_dir(app_id)
        for root in self._roots(app_id):
            if not root.exists():
                continue
            try:
                is_archived_root = root.name in archived_names or (
                    root.parent == base and root.name in archived_names
                )
                if root.is_file():
                    if root.suffix.lower() in extensions:
                        yield root, root, is_archived_root
                    continue
                for dirpath, dirnames, filenames in os.walk(root):
                    dirnames[:] = [
                        name
                        for name in dirnames
                        if name not in (".git", "node_modules", "__pycache__")
                    ]
                    current = Path(dirpath)
                    for filename in filenames:
                        path = current / filename
                        if path.suffix.lower() not in extensions:
                            continue
                        try:
                            if path.stat().st_size > MAX_FILE_BYTES:
                                continue
                        except OSError:
                            continue
                        archived = is_archived_root or "archived_sessions" in path.parts
                        yield root, path, archived
            except OSError:
                continue

    # -- scanning --------------------------------------------------------

    def rescan(self, app_id: Optional[str] = None) -> Dict[str, Any]:
        if app_id is not None and app_id not in SESSION_APPS:
            raise ValueError(f"unsupported session app: {app_id}")
        app_ids = [app_id] if app_id else list(SESSION_APP_IDS)
        with self._lock:
            conn = self._connect()
            found_ids = set()
            scanned_files = 0
            for aid in app_ids:
                spec = SESSION_APPS[aid]
                existing_ids = {
                    row["id"]
                    for row in conn.execute(
                        "SELECT id FROM sessions WHERE app_id=?", (aid,)
                    ).fetchall()
                }
                for _root, path, archived in self._iter_files(aid):
                    scanned_files += 1
                    parsed = self._parse_file(aid, path, archived)
                    if parsed is None:
                        continue
                    session_id = parsed["id"]
                    found_ids.add(session_id)
                    conn.execute(
                        "INSERT INTO sessions (id, app_id, native_id, title, project_dir, "
                        "source_path, created_at, updated_at, archived, preview, "
                        "resume_command, can_delete, file_size, mtime, message_count) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                        "ON CONFLICT(id) DO UPDATE SET app_id=excluded.app_id, "
                        "native_id=excluded.native_id, title=excluded.title, "
                        "project_dir=excluded.project_dir, source_path=excluded.source_path, "
                        "created_at=excluded.created_at, updated_at=excluded.updated_at, "
                        "archived=excluded.archived, preview=excluded.preview, "
                        "resume_command=excluded.resume_command, "
                        "can_delete=excluded.can_delete, file_size=excluded.file_size, "
                        "mtime=excluded.mtime, message_count=excluded.message_count",
                        (
                            session_id,
                            aid,
                            parsed["native_id"],
                            parsed["title"],
                            parsed["project_dir"],
                            parsed["source_path"],
                            parsed["created_at"],
                            parsed["updated_at"],
                            1 if parsed["archived"] else 0,
                            parsed["preview"],
                            parsed["resume_command"],
                            1 if parsed["can_delete"] else 0,
                            parsed["file_size"],
                            parsed["mtime"],
                            parsed["message_count"],
                        ),
                    )
                    conn.execute(
                        "DELETE FROM messages WHERE session_id=?", (session_id,)
                    )
                    if self.index_enabled():
                        seq = 0
                        for msg in parsed["messages"]:
                            role = msg.get("role")
                            if role not in ("user", "assistant") or msg.get("kind") is not None:
                                continue
                            text = str(msg.get("text") or "")
                            if not text.strip():
                                continue
                            if text.lstrip().startswith("<system-reminder>"):
                                continue
                            indexed = text[:MAX_MESSAGE_INDEX_CHARS]
                            conn.execute(
                                "INSERT INTO messages (session_id, seq, role, text, ts) "
                                "VALUES (?,?,?,?,?)",
                                (session_id, seq, role, indexed, msg.get("ts")),
                            )
                            seq += 1
                stale = existing_ids - found_ids
                for stale_id in stale:
                    conn.execute("DELETE FROM sessions WHERE id=?", (stale_id,))
                    conn.execute("DELETE FROM messages WHERE session_id=?", (stale_id,))
            conn.commit()
            if app_id is None:
                # Remove sessions belonging to apps no longer scanned if their
                # source files disappeared between runs.
                all_ids = found_ids
                rows = conn.execute("SELECT id FROM sessions").fetchall()
                for row in rows:
                    if row["id"] not in all_ids:
                        conn.execute("DELETE FROM sessions WHERE id=?", (row["id"],))
                        conn.execute(
                            "DELETE FROM messages WHERE session_id=?", (row["id"],)
                        )
                conn.commit()
            self._meta_set("last_scan_at", str(self.clock()))
            status = self.index_status()
        counts = self.counts()
        return {
            "ok": True,
            "scanned_files": scanned_files,
            "sessions": sum(counts.values()),
            "counts": counts,
            "index": status,
        }

    def _ensure_scanned(self) -> None:
        with self._lock:
            conn = self._connect()
            if self._meta_get("last_scan_at") is None:
                self.rescan()
                return
            # If the index was disabled when the last scan happened, and is now
            # re-enabled, rebuild message rows lazily.
            if self.index_enabled():
                row = conn.execute("SELECT COUNT(*) AS c FROM messages").fetchone()
                # Only rebuild when there are sessions but no indexed messages;
                # empty sessions legitimately have zero rows.
                session_row = conn.execute(
                    "SELECT COUNT(*) AS c FROM sessions WHERE message_count > 0"
                ).fetchone()
                if row and session_row and row["c"] == 0 and session_row["c"] > 0:
                    self.rescan()

    # -- listing ---------------------------------------------------------

    def _now(self) -> float:
        try:
            return float(self.clock())
        except Exception:  # noqa: BLE001
            return time.time()

    def _row_to_item(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "app_id": row["app_id"],
            "label": SESSION_APPS.get(row["app_id"], {}).get("label", row["app_id"]),
            "native_id": row["native_id"],
            "title": row["title"],
            "project_dir": row["project_dir"] or "",
            "source_path": row["source_path"] or "",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "archived": bool(row["archived"]),
            "preview": row["preview"] or "",
            "resume_command": row["resume_command"] or "",
            "can_resume": bool(row["resume_command"]),
            "can_delete": bool(row["can_delete"]),
            "file_size": int(row["file_size"] or 0),
            "message_count": int(row["message_count"] or 0),
            "last_message": row["preview"] or "",
        }

    def counts(self) -> Dict[str, int]:
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT app_id, COUNT(*) AS c FROM sessions GROUP BY app_id"
            ).fetchall()
        counts = {app_id: 0 for app_id in SESSION_APP_IDS}
        for row in rows:
            counts[row["app_id"]] = int(row["c"])
        return counts

    def _time_bucket(self, ts: Any) -> str:
        try:
            value = float(ts or 0)
        except (TypeError, ValueError):
            value = 0.0
        now = datetime.fromtimestamp(self._now())
        moment = datetime.fromtimestamp(value) if value > 0 else now
        today = now.date()
        delta = (today - moment.date()).days
        if delta <= 0:
            return "Today"
        if delta == 1:
            return "Yesterday"
        if delta <= 7:
            return "This week"
        return "Earlier"

    def list_sessions(
        self,
        *,
        app_id: Optional[str] = None,
        query: str = "",
        group: str = "time",
        archive: str = "all",
    ) -> Dict[str, Any]:
        if app_id is not None and app_id != "" and app_id not in SESSION_APPS:
            raise ValueError(f"unsupported session app: {app_id}")
        archive_mode = str(archive or "all").lower()
        if archive_mode not in ("all", "archived", "unarchived"):
            raise ValueError("archive must be all, archived, or unarchived")
        self._ensure_scanned()
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT * FROM sessions ORDER BY updated_at DESC, id ASC"
            ).fetchall()
        tokens = [
            token
            for token in str(query or "").lower().split()
            if token
        ]
        filtered: List[Dict[str, Any]] = []
        for row in rows:
            if archive_mode == "archived" and not row["archived"]:
                continue
            if archive_mode == "unarchived" and row["archived"]:
                continue
            if tokens:
                haystack = " ".join(
                    [
                        str(row["id"] or ""),
                        str(row["native_id"] or ""),
                        str(row["title"] or ""),
                        str(row["preview"] or ""),
                        str(row["project_dir"] or ""),
                        str(row["source_path"] or ""),
                    ]
                ).lower()
                if not all(token in haystack for token in tokens):
                    continue
            filtered.append(self._row_to_item(row))
        counts: Dict[str, int] = {app_id_key: 0 for app_id_key in SESSION_APP_IDS}
        for item in filtered:
            counts[item["app_id"]] = counts.get(item["app_id"], 0) + 1
        if app_id:
            filtered = [item for item in filtered if item["app_id"] == app_id]
        groups: List[Dict[str, Any]] = []
        group_mode = str(group or "time").lower()
        if group_mode not in ("time", "project"):
            group_mode = "time"
        if group_mode == "project":
            by_key: Dict[str, List[Dict[str, Any]]] = {}
            for item in filtered:
                key = item["project_dir"] or "(no project)"
                by_key.setdefault(key, []).append(item)
            ordered = sorted(
                by_key.items(),
                key=lambda pair: max(
                    (entry.get("updated_at") or 0) for entry in pair[1]
                ),
                reverse=True,
            )
            groups = [
                {"key": key, "label": key, "sessions": entries}
                for key, entries in ordered
            ]
        else:
            buckets: Dict[str, List[Dict[str, Any]]] = {
                "Today": [],
                "Yesterday": [],
                "This week": [],
                "Earlier": [],
            }
            for item in filtered:
                buckets[self._time_bucket(item.get("updated_at"))].append(item)
            groups = [
                {"key": key, "label": key, "sessions": entries}
                for key, entries in buckets.items()
                if entries
            ]
        return {
            "sessions": filtered,
            "total": len(filtered),
            "counts": counts,
            "apps": [
                {
                    "id": aid,
                    "label": SESSION_APPS[aid]["label"],
                    "count": counts.get(aid, 0),
                }
                for aid in SESSION_APP_IDS
            ],
            "group": group_mode,
            "groups": groups,
            "index": self.index_status(),
            "locations": self.locations(),
        }

    # -- detail / search / export ---------------------------------------

    def _get_row(self, session_id: str) -> Optional[sqlite3.Row]:
        with self._lock:
            conn = self._connect()
            return conn.execute(
                "SELECT * FROM sessions WHERE id=?", (session_id,)
            ).fetchone()

    def _messages_for_row(self, row: sqlite3.Row) -> List[Dict[str, Any]]:
        parsed = None
        path = Path(str(row["source_path"] or ""))
        if row["source_path"] and path.is_file():
            parsed = self._parse_file(str(row["app_id"]), path, bool(row["archived"]))
        if parsed and parsed.get("messages"):
            return parsed["messages"]
        with self._lock:
            conn = self._connect()
            rows = conn.execute(
                "SELECT seq, role, text, ts FROM messages WHERE session_id=? ORDER BY seq ASC",
                (row["id"],),
            ).fetchall()
        return [
            {
                "role": item["role"],
                "text": item["text"],
                "ts": item["ts"],
                "seq": item["seq"],
            }
            for item in rows
        ]

    def get_session(self, session_id: str) -> Dict[str, Any]:
        self._ensure_scanned()
        row = self._get_row(session_id)
        if row is None:
            raise KeyError("session_not_found")
        item = self._row_to_item(row)
        messages = self._messages_for_row(row)
        item["messages"] = messages
        item["resume_cwd"] = item["project_dir"] or str(
            Path(item["source_path"]).parent if item["source_path"] else ""
        )
        item["export_filename"] = self._export_filename(item["title"], session_id)
        return item

    def _export_filename(self, title: str, session_id: str) -> str:
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", str(title or "")).strip("-._")[:60]
        return f"{slug or session_id}.md"

    def export_markdown(self, session_id: str) -> Dict[str, Any]:
        detail = self.get_session(session_id)
        lines = [
            f"# {detail['title']}",
            "",
            f"- App: {detail['label']}",
            f"- Session: {detail.get('native_id') or detail['id']}",
        ]
        if detail.get("project_dir"):
            lines.append(f"- Project: {detail['project_dir']}")
        if detail.get("created_at"):
            lines.append(
                f"- Created: {datetime.fromtimestamp(detail['created_at']).isoformat(timespec='seconds')}"
            )
        if detail.get("updated_at"):
            lines.append(
                f"- Updated: {datetime.fromtimestamp(detail['updated_at']).isoformat(timespec='seconds')}"
            )
        lines.extend(["", "---", ""])
        for msg in detail.get("messages", []):
            role = msg.get("role")
            kind = msg.get("kind")
            if kind == "thinking":
                lines.append("> **Thinking**")
                for thought_line in str(msg.get("text") or "").splitlines():
                    lines.append(f"> {thought_line}")
                lines.append("")
                continue
            if role == "tool" and kind == "call":
                lines.append(f"### Tool call — {msg.get('name') or 'tool'}")
                lines.append("")
                lines.append("```")
                lines.append(str(msg.get("input") or ""))
                lines.append("```")
                lines.append("")
                continue
            if role == "tool" and kind == "result":
                lines.append("### Tool result")
                lines.append("")
                lines.append("```")
                lines.append(str(msg.get("output") or ""))
                lines.append("```")
                lines.append("")
                continue
            if role not in ("user", "assistant", "system"):
                continue
            label = "User" if role == "user" else ("Assistant" if role == "assistant" else "System")
            lines.append(f"## {label}")
            lines.append("")
            lines.append(str(msg.get("text") or ""))
            lines.append("")
        return {
            "id": detail["id"],
            "title": detail["title"],
            "filename": detail["export_filename"],
            "markdown": "\n".join(lines).rstrip() + "\n",
        }

    def resume_info(self, session_id: str) -> Dict[str, Any]:
        self._ensure_scanned()
        row = self._get_row(session_id)
        if row is None:
            raise KeyError("session_not_found")
        command = str(row["resume_command"] or "")
        if not command:
            raise ValueError("resume_not_supported")
        return {
            "ok": True,
            "id": session_id,
            "app_id": row["app_id"],
            "command": command,
            "cwd": row["project_dir"] or str(Path(str(row["source_path"] or "")).parent),
        }

    def _excerpt(self, text: str, query: str) -> str:
        collapsed = _collapse(text)
        lower_text = collapsed.lower()
        lower_query = query.lower()
        index = lower_text.find(lower_query)
        if index < 0:
            return collapsed[: EXCERPT_RADIUS * 2]
        start = max(0, index - EXCERPT_RADIUS)
        end = min(len(collapsed), index + len(query) + EXCERPT_RADIUS)
        prefix = "…" if start > 0 else ""
        suffix = "…" if end < len(collapsed) else ""
        return prefix + collapsed[start:end] + suffix

    def search_text(self, query: str, app_id: Optional[str] = None) -> Dict[str, Any]:
        text = str(query or "").strip()
        if app_id is not None and app_id != "" and app_id not in SESSION_APPS:
            raise ValueError(f"unsupported session app: {app_id}")
        if not self.index_enabled():
            return {
                "enabled": False,
                "query": text,
                "results": [],
                "total": 0,
                "index": self.index_status(),
            }
        if not text:
            return {
                "enabled": True,
                "query": "",
                "results": [],
                "total": 0,
                "index": self.index_status(),
            }
        self._ensure_scanned()
        escaped = text.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        params: List[Any] = [pattern]
        sql = (
            "SELECT m.session_id, m.seq, m.role, m.text, s.app_id, s.title, "
            "s.source_path, s.updated_at, s.project_dir FROM messages m "
            "JOIN sessions s ON s.id = m.session_id "
            "WHERE lower(m.text) LIKE ? ESCAPE '\\'"
        )
        if app_id:
            sql += " AND s.app_id = ?"
            params.append(app_id)
        sql += " ORDER BY s.updated_at DESC, m.seq ASC LIMIT 1000"
        with self._lock:
            conn = self._connect()
            rows = conn.execute(sql, tuple(params)).fetchall()
        grouped: Dict[str, Dict[str, Any]] = {}
        order: List[str] = []
        for row in rows:
            session_id = row["session_id"]
            if session_id not in grouped:
                if len(grouped) >= 60:
                    continue
                grouped[session_id] = {
                    "session_id": session_id,
                    "app_id": row["app_id"],
                    "title": row["title"],
                    "project_dir": row["project_dir"] or "",
                    "source_path": row["source_path"] or "",
                    "updated_at": row["updated_at"],
                    "excerpt": self._excerpt(row["text"], text),
                    "matches": [],
                    "match_count": 0,
                }
                order.append(session_id)
            entry = grouped[session_id]
            entry["match_count"] += 1
            if len(entry["matches"]) < 3:
                entry["matches"].append(
                    {
                        "seq": row["seq"],
                        "role": row["role"],
                        "excerpt": self._excerpt(row["text"], text),
                    }
                )
        results = [grouped[session_id] for session_id in order]
        return {
            "enabled": True,
            "query": text,
            "results": results,
            "total": len(results),
            "index": self.index_status(),
        }

    # -- delete ----------------------------------------------------------

    def _path_allowed(self, app_id: str, path: Path) -> bool:
        try:
            resolved = path.resolve()
        except OSError:
            return False
        for root in self._roots(app_id):
            try:
                root_resolved = root.resolve()
            except OSError:
                continue
            try:
                if os.path.commonpath([str(resolved), str(root_resolved)]) == str(
                    root_resolved
                ):
                    return True
            except ValueError:
                continue
        return False

    def delete_session(self, session_id: str) -> Dict[str, Any]:
        self._ensure_scanned()
        row = self._get_row(session_id)
        if row is None:
            raise KeyError("session_not_found")
        if not row["can_delete"]:
            raise ValueError("session_delete_not_supported")
        source_path = Path(str(row["source_path"] or ""))
        if row["source_path"] and not self._path_allowed(row["app_id"], source_path):
            raise ValueError("session_path_outside_roots")
        deleted = False
        if row["source_path"] and source_path.is_file():
            try:
                source_path.unlink()
                deleted = True
            except OSError as exc:
                raise ValueError(f"session_delete_failed: {exc}") from exc
        with self._lock:
            conn = self._connect()
            conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
            conn.execute("DELETE FROM messages WHERE session_id=?", (session_id,))
            conn.commit()
        return {
            "ok": True,
            "id": session_id,
            "deleted_path": str(source_path) if deleted else None,
            "deleted": deleted,
        }

    def batch_delete(self, session_ids: Any) -> Dict[str, Any]:
        if not isinstance(session_ids, list) or not all(
            isinstance(item, str) and item for item in session_ids
        ):
            raise ValueError("ids must be a list of session ids")
        if len(session_ids) > 1000:
            raise ValueError("too many session ids (max 1000)")
        results = []
        deleted = 0
        for session_id in session_ids:
            try:
                self.delete_session(session_id)
                deleted += 1
                results.append({"id": session_id, "ok": True, "error": None})
            except KeyError:
                results.append({"id": session_id, "ok": False, "error": "session_not_found"})
            except ValueError as exc:
                results.append({"id": session_id, "ok": False, "error": str(exc)})
        return {
            "ok": True,
            "deleted": deleted,
            "failed": len(results) - deleted,
            "results": results,
        }


__all__ = [
    "SESSION_APP_IDS",
    "SESSION_APPS",
    "SessionService",
]
