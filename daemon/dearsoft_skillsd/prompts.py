"""Prompt library store and per-app instruction file writers (M3c).

Stores prompts in SQLite, writes one enabled prompt per app to that app's
instruction file (CLAUDE.md, AGENTS.md, GEMINI.md, SOUL.md ...), supports
importing the current file content and copying prompts across apps.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from .app_registry import APP_SPECS, resolve_app_config_dir
from .config_engine import atomic_write_text, backup_first_write

STATE_KEY = "prompts.active_state"

PROMPT_TARGETS: Dict[str, Dict[str, str]] = {
    "claude": {"filename": "CLAUDE.md", "label": "Claude Code"},
    "codex": {"filename": "AGENTS.md", "label": "Codex"},
    "gemini": {"filename": "GEMINI.md", "label": "Gemini CLI"},
    "grokbuild": {"filename": "AGENTS.md", "label": "Grok Build"},
    "opencode": {"filename": "AGENTS.md", "label": "OpenCode"},
    "hermes": {"filename": "SOUL.md", "label": "Hermes"},
    "pi": {"filename": "AGENTS.md", "label": "Pi"},
    "mcode": {"filename": "AGENTS.md", "label": "MiniMax Code"},
    "kimi": {"filename": "AGENTS.md", "label": "Kimi Code"},
    "dsh": {"filename": "AGENTS.md", "label": "DeepSeek Harness"},
    "agy": {"filename": "AGENTS.md", "label": "Antigravity CLI"},
    "omp": {"filename": "AGENTS.md", "label": "Oh My Pi"},
    "copilot": {"filename": "AGENTS.md", "label": "GitHub Copilot CLI"},
    "workbuddy": {"filename": "AGENTS.md", "label": "WorkBuddy"},
    "codebuddy": {"filename": "AGENTS.md", "label": "CodeBuddy CLI"},
    "zcode": {"filename": "AGENTS.md", "label": "ZCode"},
    "qoder": {"filename": "AGENTS.md", "label": "Qoder CLI"},
}

PROMPT_APPS = tuple(PROMPT_TARGETS)


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _clean_text(value: Any, field: str, *, max_len: int, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    if required and not value.strip():
        raise ValueError(f"{field} is required")
    if len(value) > max_len:
        raise ValueError(f"{field} is too long")
    return value


class PromptService:
    def __init__(
        self,
        store: Any,
        *,
        home: Optional[Any] = None,
        platform: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
        backup_root: Optional[Any] = None,
    ) -> None:
        self.store = store
        self.home = home
        self.platform = platform
        self.env = env
        db_dir = Path(store.db_path).parent
        self.backup_root = (
            Path(backup_root) if backup_root is not None else db_dir / "backups"
        )

    # -- targets ---------------------------------------------------------

    def _validate_app(self, app_id: Any) -> str:
        if not isinstance(app_id, str) or app_id not in PROMPT_TARGETS:
            raise ValueError(f"unsupported prompt app: {app_id}")
        spec = APP_SPECS.get(app_id)
        if spec is not None and not spec.prompts:
            raise ValueError(f"unsupported prompt app: {app_id}")
        return app_id

    def target_path(self, app_id: str) -> Path:
        self._validate_app(app_id)
        base = resolve_app_config_dir(
            app_id,
            home=self.home,
            platform=self.platform,
            env=self.env,
        )
        return base / PROMPT_TARGETS[app_id]["filename"]

    def targets(self) -> List[Dict[str, Any]]:
        result = []
        for app_id in PROMPT_APPS:
            path = self.target_path(app_id)
            result.append(
                {
                    "app_id": app_id,
                    "label": PROMPT_TARGETS[app_id]["label"],
                    "filename": PROMPT_TARGETS[app_id]["filename"],
                    "path": str(path),
                    "exists": path.exists(),
                }
            )
        return result

    # -- row helpers -----------------------------------------------------

    @staticmethod
    def _row_to_prompt(row: Any) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "app_id": row["app_id"],
            "name": row["name"],
            "description": row["description"] or "",
            "content": row["content"] or "",
            "enabled": bool(row["enabled"]),
            "source": row["source"] or "user",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _row(self, prompt_id: str) -> Any:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM prompts WHERE id=?", (prompt_id,)
            ).fetchone()
        if row is None:
            raise KeyError("prompt_not_found")
        return row

    def _state(self) -> Dict[str, Dict[str, Any]]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT value FROM daemon_settings WHERE key=?", (STATE_KEY,)
            ).fetchone()
        if row is None:
            return {}
        try:
            value = json.loads(row["value"] or "{}")
        except (TypeError, ValueError):
            value = {}
        if not isinstance(value, dict):
            return {}
        return {
            app_id: dict(item)
            for app_id, item in value.items()
            if isinstance(app_id, str) and isinstance(item, dict)
        }

    def _write_state(self, state: Dict[str, Dict[str, Any]]) -> None:
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO daemon_settings (key, value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (STATE_KEY, json.dumps(state, ensure_ascii=False)),
            )
            self.store._conn.commit()

    # -- CRUD ------------------------------------------------------------

    def get_prompt(self, prompt_id: str) -> Dict[str, Any]:
        return self._row_to_prompt(self._row(prompt_id))

    def list_prompts(
        self, *, app_id: Optional[str] = None, query: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        clauses: List[str] = []
        params: List[Any] = []
        if app_id:
            clauses.append("app_id=?")
            params.append(app_id)
        with self.store._lock:
            where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            rows = self.store._conn.execute(
                f"SELECT * FROM prompts{where} ORDER BY app_id, enabled DESC, name COLLATE NOCASE",
                params,
            ).fetchall()
        result = [self._row_to_prompt(row) for row in rows]
        if query:
            needle = str(query).strip().lower()
            if needle:
                result = [
                    item
                    for item in result
                    if needle in item["name"].lower()
                    or needle in item["description"].lower()
                    or needle in item["content"].lower()
                ]
        return result

    def _validate_prompt_payload(
        self, data: Dict[str, Any], *, existing: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        if not isinstance(data, dict):
            raise ValueError("prompt must be an object")
        app_id = data.get("app_id", existing.get("app_id") if existing else None)
        self._validate_app(app_id)
        if existing is not None and app_id != existing.get("app_id"):
            raise ValueError("prompt app_id cannot be changed")
        name = _clean_text(
            data.get("name", existing.get("name") if existing else ""),
            "name",
            max_len=120,
            required=True,
        )
        description = _clean_text(
            data.get("description", existing.get("description") if existing else ""),
            "description",
            max_len=1000,
        )
        content = _clean_text(
            data.get("content", existing.get("content") if existing else ""),
            "content",
            max_len=500000,
        )
        return {
            "app_id": app_id,
            "name": name.strip(),
            "description": description,
            "content": content,
        }

    def create_prompt(self, data: Dict[str, Any]) -> Dict[str, Any]:
        cleaned = self._validate_prompt_payload(data)
        prompt_id = "pr-" + secrets.token_hex(8)
        now = time.time()
        with self.store._lock:
            self.store._conn.execute(
                """INSERT INTO prompts
                   (id, app_id, name, description, content, enabled, source,
                    created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    prompt_id,
                    cleaned["app_id"],
                    cleaned["name"],
                    cleaned["description"],
                    cleaned["content"],
                    0,
                    "user",
                    now,
                    now,
                ),
            )
            self.store._conn.commit()
        if data.get("enabled") is True:
            return self.enable_prompt(prompt_id)["prompt"]
        return self.get_prompt(prompt_id)

    def update_prompt(self, prompt_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        existing = self.get_prompt(prompt_id)
        cleaned = self._validate_prompt_payload(data, existing=existing)
        with self.store._lock:
            self.store._conn.execute(
                """UPDATE prompts SET name=?, description=?, content=?, updated_at=?
                   WHERE id=?""",
                (
                    cleaned["name"],
                    cleaned["description"],
                    cleaned["content"],
                    time.time(),
                    prompt_id,
                ),
            )
            self.store._conn.commit()
        if data.get("enabled") is True and not existing.get("enabled"):
            return self.enable_prompt(prompt_id)["prompt"]
        if data.get("enabled") is False and existing.get("enabled"):
            self.disable_prompt(prompt_id)
        elif existing.get("enabled") and "content" in data:
            # Re-write the file when the enabled prompt content changes.
            self.enable_prompt(prompt_id)
        return self.get_prompt(prompt_id)

    def delete_prompt(self, prompt_id: str) -> Dict[str, Any]:
        existing = self.get_prompt(prompt_id)
        disabled = None
        if existing.get("enabled"):
            disabled = self.disable_prompt(prompt_id)
        with self.store._lock:
            self.store._conn.execute("DELETE FROM prompts WHERE id=?", (prompt_id,))
            self.store._conn.commit()
        return {"id": prompt_id, "disabled": disabled}

    # -- enable / disable ------------------------------------------------

    def enable_prompt(self, prompt_id: str) -> Dict[str, Any]:
        prompt = self.get_prompt(prompt_id)
        app_id = prompt["app_id"]
        path = self.target_path(app_id)
        original = None
        backed_up = False
        if path.exists():
            original = path.read_text(encoding="utf-8")
            try:
                backup = backup_first_write(path, self.backup_root)
                backed_up = backup is not None
            except Exception:  # noqa: BLE001
                backed_up = False
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(path, prompt["content"], mode=0o644)
        now = time.time()
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE prompts SET enabled=0, updated_at=? WHERE app_id=? AND id!=?",
                (now, app_id, prompt_id),
            )
            self.store._conn.execute(
                "UPDATE prompts SET enabled=1, updated_at=? WHERE id=?",
                (now, prompt_id),
            )
            self.store._conn.commit()
        state = self._state()
        state[app_id] = {
            "prompt_id": prompt_id,
            "path": str(path),
            "content_hash": _sha256_text(prompt["content"]),
            "updated_at": now,
        }
        self._write_state(state)
        return {
            "ok": True,
            "prompt": self.get_prompt(prompt_id),
            "path": str(path),
            "backed_up": backed_up,
            "previous_existed": original is not None,
        }

    def disable_prompt(self, prompt_id: str) -> Dict[str, Any]:
        prompt = self.get_prompt(prompt_id)
        app_id = prompt["app_id"]
        path = self.target_path(app_id)
        removed = False
        modified = False
        state = self._state()
        managed = state.get(app_id)
        if managed and managed.get("prompt_id") == prompt_id:
            if path.exists():
                try:
                    current = path.read_text(encoding="utf-8")
                except OSError:
                    current = ""
                if _sha256_text(current) == managed.get("content_hash"):
                    try:
                        path.unlink()
                        removed = True
                    except OSError:
                        removed = False
                else:
                    modified = True
            state.pop(app_id, None)
            self._write_state(state)
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE prompts SET enabled=0, updated_at=? WHERE id=?",
                (time.time(), prompt_id),
            )
            self.store._conn.commit()
        return {
            "ok": True,
            "prompt": self.get_prompt(prompt_id),
            "path": str(path),
            "removed_file": removed,
            "file_modified": modified,
        }

    # -- copy / import / current ----------------------------------------

    def copy_prompt(
        self, prompt_id: str, target_apps: List[str]
    ) -> Dict[str, Any]:
        source = self.get_prompt(prompt_id)
        if not isinstance(target_apps, list) or not target_apps:
            raise ValueError("apps must be a non-empty list")
        created: List[Dict[str, Any]] = []
        skipped: List[str] = []
        for app_id in target_apps:
            if not isinstance(app_id, str) or app_id not in PROMPT_TARGETS:
                raise ValueError(f"unsupported prompt app: {app_id}")
            if app_id == source["app_id"]:
                skipped.append(app_id)
                continue
            prompt_id_new = "pr-" + secrets.token_hex(8)
            now = time.time()
            with self.store._lock:
                self.store._conn.execute(
                    """INSERT INTO prompts
                       (id, app_id, name, description, content, enabled, source,
                        created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (
                        prompt_id_new,
                        app_id,
                        source["name"],
                        source["description"],
                        source["content"],
                        0,
                        "copy",
                        now,
                        now,
                    ),
                )
                self.store._conn.commit()
            created.append(self.get_prompt(prompt_id_new))
        return {
            "ok": True,
            "source_id": prompt_id,
            "created": created,
            "skipped": skipped,
        }

    def current(self, app_id: str) -> Dict[str, Any]:
        self._validate_app(app_id)
        path = self.target_path(app_id)
        exists = path.exists()
        content = path.read_text(encoding="utf-8") if exists else ""
        state = self._state().get(app_id) or {}
        managed_id = state.get("prompt_id")
        matches = bool(
            exists
            and managed_id
            and _sha256_text(content) == state.get("content_hash")
        )
        return {
            "app_id": app_id,
            "path": str(path),
            "filename": PROMPT_TARGETS[app_id]["filename"],
            "exists": exists,
            "content": content,
            "managed_prompt_id": managed_id,
            "matches_managed": matches,
        }

    def import_current(
        self, app_id: str, name: Optional[str] = None
    ) -> Dict[str, Any]:
        current = self.current(app_id)
        if not current["exists"]:
            raise ValueError("prompt_file_not_found")
        chosen_name = (
            str(name).strip()
            if isinstance(name, str) and name.strip()
            else f"Current {current['filename']}"
        )
        prompt = self.create_prompt(
            {
                "app_id": app_id,
                "name": chosen_name,
                "description": f"Imported from {current['path']}",
                "content": current["content"],
            }
        )
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE prompts SET source='imported' WHERE id=?", (prompt["id"],)
            )
            self.store._conn.commit()
        return {"ok": True, "prompt": self.get_prompt(prompt["id"])}

    def snapshot_for_app(self, app_id: str) -> Dict[str, Any]:
        state = self._state().get(app_id)
        return dict(state) if isinstance(state, dict) else {}


__all__ = [
    "PROMPT_APPS",
    "PROMPT_TARGETS",
    "PromptService",
]
