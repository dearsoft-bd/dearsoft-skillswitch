"""Workspace and memory editors backend (M3l).

OpenClaw workspace files (9 whitelisted Markdown files) + daily memory notes
(memory/YYYY-MM-DD.md) with list/read/write/search/delete, and Hermes memory
files (memories/MEMORY.md, memories/USER.md) with character limits and
enable toggles read/written from Hermes config.yaml memory section.
"""

from __future__ import annotations

import os
import re
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .writers.yaml_lite import (
    YamlLiteError,
    parse_top_level_section,
    replace_top_level_section,
)

WORKSPACE_FILES: List[Dict[str, str]] = [
    {"filename": "AGENTS.md", "description": "Agents definition and configuration"},
    {"filename": "SOUL.md", "description": "System soul/personality settings"},
    {"filename": "USER.md", "description": "User profile information"},
    {"filename": "IDENTITY.md", "description": "Identity and role definition"},
    {"filename": "TOOLS.md", "description": "Available tools configuration"},
    {"filename": "MEMORY.md", "description": "System memory"},
    {"filename": "HEARTBEAT.md", "description": "Heartbeat configuration"},
    {"filename": "BOOTSTRAP.md", "description": "Bootstrap sequence"},
    {"filename": "BOOT.md", "description": "Boot configuration"},
]
WORKSPACE_FILENAMES = tuple(item["filename"] for item in WORKSPACE_FILES)
DAILY_MEMORY_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\.md$")
HERMES_MEMORY_KINDS: Dict[str, Dict[str, Any]] = {
    "memory": {
        "filename": "MEMORY.md",
        "limit_key": "memory_char_limit",
        "enabled_key": "memory_enabled",
        "default_limit": 2200,
    },
    "user": {
        "filename": "USER.md",
        "limit_key": "user_char_limit",
        "enabled_key": "user_profile_enabled",
        "default_limit": 1375,
    },
}
MAX_TEXT_BYTES = 2 * 1024 * 1024


class WorkspaceError(ValueError):
    pass


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _valid_daily_filename(filename: Any) -> str:
    if not isinstance(filename, str):
        raise WorkspaceError("filename must be a string")
    match = DAILY_MEMORY_RE.match(filename)
    if not match:
        raise WorkspaceError("invalid daily memory filename; expected YYYY-MM-DD.md")
    try:
        datetime.strptime(match.group(1), "%Y-%m-%d")
    except ValueError as exc:
        raise WorkspaceError("invalid daily memory date") from exc
    return filename


class WorkspaceService:
    def __init__(
        self,
        store: Any = None,
        *,
        home: Optional[Any] = None,
        platform: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        clock: Any = None,
    ) -> None:
        self.store = store
        self.home = Path(home) if home is not None else Path.home()
        self.platform = platform
        self.env = env if env is not None else os.environ
        self.clock = clock or time.time

    # -- directories -----------------------------------------------------

    def _app_override(self, app_id: str) -> Optional[Path]:
        if self.store is None:
            return None
        try:
            with self.store._lock:
                row = self.store._conn.execute(
                    "SELECT config_dir FROM app_settings WHERE app_id=?",
                    (app_id,),
                ).fetchone()
            if row is not None and row["config_dir"]:
                value = str(row["config_dir"])
                if value.startswith("~"):
                    value = str(self.home) + value[1:]
                return Path(value)
        except Exception:  # noqa: BLE001
            pass
        return None

    def openclaw_dir(self) -> Path:
        override = self._app_override("openclaw")
        if override is not None:
            return override
        env_dir = str(self.env.get("OPENCLAW_HOME") or "").strip()
        if env_dir:
            return Path(env_dir)
        return self.home / ".openclaw"

    def workspace_dir(self) -> Path:
        return self.openclaw_dir() / "workspace"

    def daily_memory_dir(self) -> Path:
        return self.workspace_dir() / "memory"

    def hermes_dir(self) -> Path:
        override = self._app_override("hermes")
        if override is not None:
            return override
        env_dir = str(self.env.get("HERMES_HOME") or "").strip()
        if env_dir:
            return Path(env_dir)
        return self.home / ".hermes"

    def hermes_memories_dir(self) -> Path:
        return self.hermes_dir() / "memories"

    def hermes_config_path(self) -> Path:
        return self.hermes_dir() / "config.yaml"

    # -- OpenClaw workspace files ---------------------------------------

    def _workspace_filename(self, filename: Any) -> str:
        if not isinstance(filename, str) or filename not in WORKSPACE_FILENAMES:
            raise WorkspaceError(
                f"invalid workspace filename; allowed: {', '.join(WORKSPACE_FILENAMES)}"
            )
        return filename

    def _file_meta(self, path: Path) -> Dict[str, Any]:
        try:
            stat = path.stat()
            return {
                "exists": path.is_file(),
                "size_bytes": int(stat.st_size),
                "modified_at": int(stat.st_mtime),
            }
        except OSError:
            return {"exists": False, "size_bytes": 0, "modified_at": 0}

    def list_workspace(self) -> Dict[str, Any]:
        base = self.workspace_dir()
        files = []
        for item in WORKSPACE_FILES:
            path = base / item["filename"]
            meta = self._file_meta(path)
            files.append(
                {
                    "filename": item["filename"],
                    "description": item["description"],
                    "path": str(path),
                    **meta,
                }
            )
        return {
            "app_id": "openclaw",
            "workspace_dir": str(base),
            "memory_dir": str(self.daily_memory_dir()),
            "files": files,
        }

    def get_workspace_file(self, filename: Any) -> Dict[str, Any]:
        name = self._workspace_filename(filename)
        path = self.workspace_dir() / name
        exists = path.is_file()
        content = ""
        if exists:
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                raise WorkspaceError(f"workspace file unreadable: {exc}") from exc
        return {
            "filename": name,
            "path": str(path),
            "exists": exists,
            "content": content,
            **{k: v for k, v in self._file_meta(path).items() if k != "exists"},
        }

    def write_workspace_file(self, filename: Any, content: Any) -> Dict[str, Any]:
        name = self._workspace_filename(filename)
        if not isinstance(content, str):
            raise WorkspaceError("content must be a string")
        if len(content.encode("utf-8")) > MAX_TEXT_BYTES:
            raise WorkspaceError("content too large")
        path = self.workspace_dir() / name
        existed = path.is_file()
        _atomic_write_text(path, content)
        return {
            "ok": True,
            "filename": name,
            "path": str(path),
            "created": not existed,
            "size_bytes": len(content.encode("utf-8")),
        }

    # -- OpenClaw daily memory ------------------------------------------

    def _daily_path(self, filename: Any) -> Tuple[str, Path]:
        name = _valid_daily_filename(filename)
        return name, self.daily_memory_dir() / name

    def list_daily_memory(self) -> Dict[str, Any]:
        base = self.daily_memory_dir()
        items = []
        if base.is_dir():
            try:
                entries = sorted(base.iterdir(), key=lambda p: p.name, reverse=True)
            except OSError:
                entries = []
            for path in entries:
                match = DAILY_MEMORY_RE.match(path.name)
                if not match:
                    continue
                try:
                    if not path.is_file():
                        continue
                    datetime.strptime(match.group(1), "%Y-%m-%d")
                    stat = path.stat()
                    content = path.read_text(encoding="utf-8", errors="replace")
                except (OSError, ValueError):
                    continue
                items.append(
                    {
                        "filename": path.name,
                        "date": match.group(1),
                        "size_bytes": int(stat.st_size),
                        "modified_at": int(stat.st_mtime),
                        "preview": content[:200],
                    }
                )
        return {
            "directory": str(base),
            "files": items,
            "today": datetime.fromtimestamp(float(self.clock())).strftime("%Y-%m-%d"),
        }

    def get_daily_memory(self, filename: Any) -> Dict[str, Any]:
        name, path = self._daily_path(filename)
        exists = path.is_file()
        content = ""
        if exists:
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                raise WorkspaceError(f"daily memory unreadable: {exc}") from exc
        return {
            "filename": name,
            "date": name[:-3],
            "path": str(path),
            "exists": exists,
            "content": content,
            **{k: v for k, v in self._file_meta(path).items() if k != "exists"},
        }

    def write_daily_memory(self, filename: Any, content: Any) -> Dict[str, Any]:
        name, path = self._daily_path(filename)
        if not isinstance(content, str):
            raise WorkspaceError("content must be a string")
        if len(content.encode("utf-8")) > MAX_TEXT_BYTES:
            raise WorkspaceError("content too large")
        existed = path.is_file()
        _atomic_write_text(path, content)
        return {
            "ok": True,
            "filename": name,
            "date": name[:-3],
            "path": str(path),
            "created": not existed,
            "size_bytes": len(content.encode("utf-8")),
        }

    def delete_daily_memory(self, filename: Any) -> Dict[str, Any]:
        name, path = self._daily_path(filename)
        deleted = False
        if path.is_file():
            try:
                path.unlink()
                deleted = True
            except OSError as exc:
                raise WorkspaceError(f"daily memory delete failed: {exc}") from exc
        return {"ok": True, "filename": name, "deleted": deleted}

    def search_daily_memory(self, query: Any) -> Dict[str, Any]:
        text = str(query or "").strip()
        if not text:
            return {"query": "", "results": []}
        needle = text.lower()
        base = self.daily_memory_dir()
        results = []
        if base.is_dir():
            try:
                entries = sorted(base.iterdir(), key=lambda p: p.name, reverse=True)
            except OSError:
                entries = []
            for path in entries:
                match = DAILY_MEMORY_RE.match(path.name)
                if not match:
                    continue
                try:
                    if not path.is_file():
                        continue
                    date = match.group(1)
                    datetime.strptime(date, "%Y-%m-%d")
                    stat = path.stat()
                    content = path.read_text(encoding="utf-8", errors="replace")
                except (OSError, ValueError):
                    continue
                lower = content.lower()
                positions: List[int] = []
                start = 0
                while True:
                    found = lower.find(needle, start)
                    if found < 0:
                        break
                    positions.append(found)
                    start = found + max(1, len(needle))
                date_match = needle in date.lower()
                if not positions and not date_match:
                    continue
                if positions:
                    first = positions[0]
                    seg_start = max(0, first - 50)
                    seg_end = min(len(content), first + 70)
                    snippet = ("..." if seg_start > 0 else "") + content[
                        seg_start:seg_end
                    ] + ("..." if seg_end < len(content) else "")
                else:
                    snippet = content[:120] + ("..." if len(content) > 120 else "")
                results.append(
                    {
                        "filename": path.name,
                        "date": date,
                        "size_bytes": int(stat.st_size),
                        "modified_at": int(stat.st_mtime),
                        "snippet": snippet,
                        "match_count": len(positions),
                    }
                )
        return {"query": text, "results": results}

    # -- Hermes memory ---------------------------------------------------

    def _hermes_kind(self, kind: Any) -> Tuple[str, Dict[str, Any]]:
        if not isinstance(kind, str) or kind not in HERMES_MEMORY_KINDS:
            raise WorkspaceError("memory kind must be memory or user")
        return kind, HERMES_MEMORY_KINDS[kind]

    def _hermes_memory_section(self) -> Dict[str, Any]:
        path = self.hermes_config_path()
        if not path.is_file():
            return {}
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            section = parse_top_level_section(text, "memory")
        except (OSError, YamlLiteError) as exc:
            raise WorkspaceError(f"hermes config unreadable: {exc}") from exc
        return section if isinstance(section, dict) else {}

    def _hermes_limits_from_section(self, section: Dict[str, Any]) -> Dict[str, Any]:
        limits: Dict[str, Any] = {}
        for kind, spec in HERMES_MEMORY_KINDS.items():
            limit = section.get(spec["limit_key"])
            enabled = section.get(spec["enabled_key"])
            limits[kind] = {
                "limit": int(limit)
                if isinstance(limit, int) and not isinstance(limit, bool) and limit > 0
                else int(spec["default_limit"]),
                "enabled": enabled if isinstance(enabled, bool) else True,
            }
        return limits

    def _update_hermes_section(self, updates: Dict[str, Any]) -> None:
        path = self.hermes_config_path()
        text = ""
        if path.is_file():
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                raise WorkspaceError(f"hermes config unreadable: {exc}") from exc
        section: Dict[str, Any] = {}
        try:
            parsed = parse_top_level_section(text, "memory")
        except YamlLiteError as exc:
            raise WorkspaceError(f"hermes config invalid: {exc}") from exc
        if isinstance(parsed, dict):
            section = dict(parsed)
        section.update(updates)
        try:
            new_text = replace_top_level_section(text, "memory", section)
        except YamlLiteError as exc:
            raise WorkspaceError(f"hermes config invalid: {exc}") from exc
        _atomic_write_text(path, new_text)

    def _hermes_memory_entry(
        self, kind: str, spec: Dict[str, Any], limits: Dict[str, Any]
    ) -> Dict[str, Any]:
        path = self.hermes_memories_dir() / spec["filename"]
        exists = path.is_file()
        content = ""
        if exists:
            try:
                content = path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                raise WorkspaceError(f"hermes memory unreadable: {exc}") from exc
        limit = limits[kind]["limit"]
        return {
            "kind": kind,
            "filename": spec["filename"],
            "path": str(path),
            "exists": exists,
            "content": content,
            "chars": len(content),
            "char_limit": limit,
            "enabled": bool(limits[kind]["enabled"]),
            "over_limit": len(content) > limit,
        }

    def get_hermes_memory(self, kind: Optional[Any] = None) -> Dict[str, Any]:
        section = self._hermes_memory_section()
        limits = self._hermes_limits_from_section(section)
        if kind is not None:
            key, spec = self._hermes_kind(kind)
            entry = self._hermes_memory_entry(key, spec, limits)
            return {
                "config_dir": str(self.hermes_dir()),
                "config_path": str(self.hermes_config_path()),
                **entry,
            }
        files = {}
        for key, spec in HERMES_MEMORY_KINDS.items():
            files[key] = self._hermes_memory_entry(key, spec, limits)
        return {
            "config_dir": str(self.hermes_dir()),
            "config_path": str(self.hermes_config_path()),
            "files": files,
        }

    def update_hermes_memory(self, kind: Any, updates: Dict[str, Any]) -> Dict[str, Any]:
        key, spec = self._hermes_kind(kind)
        if not isinstance(updates, dict):
            raise WorkspaceError("request body must be an object")
        allowed = {"content", "enabled", "limit"}
        unknown = set(updates) - allowed
        if unknown:
            raise WorkspaceError(
                f"unknown fields: {', '.join(sorted(str(item) for item in unknown))}"
            )
        if not updates:
            raise WorkspaceError("no updates provided")
        content_value = None
        if "content" in updates:
            content_value = updates["content"]
            if not isinstance(content_value, str):
                raise WorkspaceError("content must be a string")
            if len(content_value.encode("utf-8")) > MAX_TEXT_BYTES:
                raise WorkspaceError("content too large")
        section_updates: Dict[str, Any] = {}
        if "enabled" in updates:
            if not isinstance(updates["enabled"], bool):
                raise WorkspaceError("enabled must be a boolean")
            section_updates[spec["enabled_key"]] = updates["enabled"]
        if "limit" in updates:
            limit = updates["limit"]
            if (
                not isinstance(limit, int)
                or isinstance(limit, bool)
                or limit <= 0
                or limit > 200000
            ):
                raise WorkspaceError("limit must be an integer between 1 and 200000")
            section_updates[spec["limit_key"]] = limit
        if content_value is not None:
            path = self.hermes_memories_dir() / spec["filename"]
            _atomic_write_text(path, content_value)
        if section_updates:
            self._update_hermes_section(section_updates)
        return {"ok": True, **self.get_hermes_memory(key)}


__all__ = [
    "DAILY_MEMORY_RE",
    "HERMES_MEMORY_KINDS",
    "WORKSPACE_FILENAMES",
    "WORKSPACE_FILES",
    "WorkspaceError",
    "WorkspaceService",
]
