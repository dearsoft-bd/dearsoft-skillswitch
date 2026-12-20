"""Projects / project switcher backend (M5e).

Each project stores a configuration state snapshot of selected daemon tables
(app providers/endpoints/mappings, daemon settings, MCP servers/bindings,
prompts/state, skills/bindings). Switching captures the current state into a
safety snapshot first, then atomically replaces the selected tables and marks
the project active. Secrets live in the vault and are never in these tables.
"""

from __future__ import annotations

import base64
import json
import time
import uuid
from typing import Any, Dict, List, Optional

PROJECT_TABLES = (
    "app_providers",
    "provider_endpoints",
    "provider_model_mappings",
    "daemon_settings",
    "mcp_servers",
    "mcp_bindings",
    "prompts",
    "prompt_states",
    "skills",
    "skill_bindings",
)
SETTING_ACTIVE = "projects.active_id"
MAX_SAFETY = 5


class ProjectError(ValueError):
    pass


def _encode_value(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"$b64": base64.b64encode(bytes(value)).decode("ascii")}
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _decode_value(value: Any) -> Any:
    if isinstance(value, dict) and set(value.keys()) == {"$b64"}:
        return base64.b64decode(value["$b64"])
    return value


class ProjectService:
    def __init__(self, store: Any, *, clock: Any = None) -> None:
        self.store = store
        self.clock = clock or time.time
        self.ensure_schema()

    def _now(self) -> float:
        try:
            return float(self.clock())
        except Exception:  # noqa: BLE001
            return time.time()

    def ensure_schema(self) -> None:
        with self.store._lock:
            self.store._conn.execute(
                """CREATE TABLE IF NOT EXISTS dsoft_projects (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    path TEXT DEFAULT '',
                    description TEXT DEFAULT '',
                    state_json TEXT NOT NULL,
                    summary_json TEXT DEFAULT '{}',
                    created_at REAL,
                    updated_at REAL
                )"""
            )
            self.store._conn.execute(
                """CREATE TABLE IF NOT EXISTS dsoft_project_safety (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at REAL,
                    source_project_id TEXT,
                    state_json TEXT NOT NULL
                )"""
            )
            self.store._conn.commit()

    # -- settings --------------------------------------------------------

    def _get_active_id(self) -> Optional[str]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT value FROM daemon_settings WHERE key=?", (SETTING_ACTIVE,)
            ).fetchone()
        return row["value"] if row is not None else None

    def _set_active_id(self, project_id: Optional[str]) -> None:
        with self.store._lock:
            if project_id:
                self.store._conn.execute(
                    "INSERT INTO daemon_settings (key, value) VALUES (?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (SETTING_ACTIVE, project_id),
                )
            else:
                self.store._conn.execute(
                    "DELETE FROM daemon_settings WHERE key=?", (SETTING_ACTIVE,)
                )
            self.store._conn.commit()

    # -- state capture/apply --------------------------------------------

    def _existing_tables(self, conn: Any) -> List[str]:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
        names = {row["name"] for row in rows}
        return [table for table in PROJECT_TABLES if table in names]

    def _capture_state(self) -> Dict[str, Any]:
        now = self._now()
        tables: Dict[str, Any] = {}
        summary: Dict[str, int] = {}
        with self.store._lock:
            conn = self.store._conn
            for table in self._existing_tables(conn):
                columns = [
                    col["name"]
                    for col in conn.execute(
                        f'PRAGMA table_info("{table}")'
                    ).fetchall()
                ]
                rows = conn.execute(f'SELECT * FROM "{table}"').fetchall()
                encoded_rows = [
                    [_encode_value(row[col]) for col in columns] for row in rows
                ]
                # Never snapshot the active project pointer; it is managed separately.
                if table == "daemon_settings":
                    keep_indexes = [
                        index
                        for index, row in enumerate(encoded_rows)
                        if columns.index("key") != 0
                        or row[columns.index("key")] != SETTING_ACTIVE
                    ]
                    encoded_rows = [encoded_rows[i] for i in keep_indexes]
                tables[table] = {"columns": columns, "rows": encoded_rows}
                summary[table] = len(encoded_rows)
        return {
            "version": 1,
            "captured_at": now,
            "tables": tables,
            "summary": summary,
            "components": {
                "mcp": summary.get("mcp_servers", 0) + summary.get("mcp_bindings", 0),
                "prompts": summary.get("prompts", 0) + summary.get("prompt_states", 0),
                "skills": summary.get("skills", 0) + summary.get("skill_bindings", 0),
                "providers": summary.get("app_providers", 0),
            },
        }

    def _validate_state(self, state: Any) -> Dict[str, Any]:
        if not isinstance(state, dict) or state.get("version") != 1:
            raise ProjectError("project state is invalid")
        tables = state.get("tables")
        if not isinstance(tables, dict):
            raise ProjectError("project state tables are invalid")
        return state

    def _apply_state(self, state: Dict[str, Any]) -> List[str]:
        state = self._validate_state(state)
        conn = self.store._conn
        restored: List[str] = []
        with self.store._lock:
            try:
                conn.commit()
            except Exception:  # noqa: BLE001
                pass
            try:
                conn.execute("BEGIN IMMEDIATE")
                for table in self._existing_tables(conn):
                    entry = state.get("tables", {}).get(table)
                    if not isinstance(entry, dict):
                        continue
                    columns = entry.get("columns")
                    rows = entry.get("rows")
                    if not isinstance(columns, list) or not isinstance(rows, list):
                        continue
                    current_cols = {
                        col["name"]
                        for col in conn.execute(
                            f'PRAGMA table_info("{table}")'
                        ).fetchall()
                    }
                    use_cols = [col for col in columns if isinstance(col, str) and col in current_cols]
                    if not use_cols:
                        continue
                    conn.execute(f'DELETE FROM "{table}"')
                    col_sql = ", ".join('"' + col.replace('"', '""') + '"' for col in use_cols)
                    placeholders = ", ".join("?" for _ in use_cols)
                    insert_sql = f'INSERT INTO "{table}" ({col_sql}) VALUES ({placeholders})'
                    for row in rows:
                        if not isinstance(row, list):
                            continue
                        by_col = {
                            col: (_decode_value(row[idx]) if idx < len(row) else None)
                            for idx, col in enumerate(columns)
                            if col in use_cols
                        }
                        conn.execute(insert_sql, [by_col.get(col) for col in use_cols])
                    restored.append(table)
                conn.commit()
            except Exception as exc:  # noqa: BLE001
                try:
                    conn.rollback()
                except Exception:  # noqa: BLE001
                    pass
                raise ProjectError(f"project_apply_failed: {exc}") from exc
        return restored

    def _store_safety(self, state: Dict[str, Any], source_id: Optional[str]) -> int:
        with self.store._lock:
            cur = self.store._conn.execute(
                "INSERT INTO dsoft_project_safety (created_at, source_project_id, state_json) "
                "VALUES (?,?,?)",
                (self._now(), source_id, json.dumps(state, ensure_ascii=False, separators=(",", ":"))),
            )
            safety_id = int(cur.lastrowid)
            self.store._conn.execute(
                "DELETE FROM dsoft_project_safety WHERE id NOT IN "
                "(SELECT id FROM dsoft_project_safety ORDER BY id DESC LIMIT ?)",
                (MAX_SAFETY,),
            )
            self.store._conn.commit()
        return safety_id

    # -- project CRUD ----------------------------------------------------

    def _public_project(self, row: Any, include_state: bool = False) -> Dict[str, Any]:
        try:
            summary = json.loads(row["summary_json"] or "{}")
        except (TypeError, ValueError):
            summary = {}
        result: Dict[str, Any] = {
            "id": row["id"],
            "name": row["name"],
            "path": row["path"] or "",
            "description": row["description"] or "",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "summary": summary if isinstance(summary, dict) else {},
            "is_active": self._get_active_id() == row["id"],
        }
        if include_state:
            try:
                result["state"] = json.loads(row["state_json"] or "{}")
            except (TypeError, ValueError):
                result["state"] = None
        return result

    def _get_row(self, project_id: Any) -> Optional[Any]:
        if not isinstance(project_id, str) or not project_id:
            raise ProjectError("invalid project id")
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM dsoft_projects WHERE id=?", (project_id,)
            ).fetchone()
        return row

    def _validate_name(self, name: Any) -> str:
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
            raise ProjectError("name is required (max 120 chars)")
        return name.strip()

    def _validate_path(self, value: Any) -> str:
        if value is None:
            return ""
        if not isinstance(value, str) or len(value) > 1000:
            raise ProjectError("path must be a string up to 1000 characters")
        return value.strip()

    def _validate_description(self, value: Any) -> str:
        if value is None:
            return ""
        if not isinstance(value, str) or len(value) > 2000:
            raise ProjectError("description must be a string up to 2000 characters")
        return value

    def create_project(self, payload: Any) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise ProjectError("request body must be an object")
        unknown = set(payload) - {"name", "path", "description"}
        if unknown:
            raise ProjectError(f"unknown project fields: {', '.join(sorted(unknown))}")
        name = self._validate_name(payload.get("name"))
        path = self._validate_path(payload.get("path", ""))
        description = self._validate_description(payload.get("description", ""))
        state = self._capture_state()
        now = self._now()
        project_id = "proj-" + uuid.uuid4().hex[:12]
        state_json = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
        summary_json = json.dumps(state.get("summary", {}), ensure_ascii=False)
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO dsoft_projects (id, name, path, description, state_json, summary_json, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (project_id, name, path, description, state_json, summary_json, now, now),
            )
            self.store._conn.commit()
        return self.get_project(project_id)

    def list_projects(self) -> Dict[str, Any]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT id, name, path, description, summary_json, created_at, updated_at "
                "FROM dsoft_projects ORDER BY created_at ASC, id ASC"
            ).fetchall()
        active_id = self._get_active_id()
        projects = []
        for row in rows:
            item = self._public_project(row)
            item["is_active"] = item["id"] == active_id
            projects.append(item)
        return {"projects": projects, "active_project_id": active_id}

    def get_project(self, project_id: Any) -> Dict[str, Any]:
        row = self._get_row(project_id)
        if row is None:
            raise KeyError("project_not_found")
        return self._public_project(row, include_state=True)

    def update_project(self, project_id: Any, payload: Any) -> Dict[str, Any]:
        row = self._get_row(project_id)
        if row is None:
            raise KeyError("project_not_found")
        if not isinstance(payload, dict):
            raise ProjectError("request body must be an object")
        unknown = set(payload) - {"name", "path", "description"}
        if unknown:
            raise ProjectError(f"unknown project fields: {', '.join(sorted(unknown))}")
        name = self._validate_name(payload["name"]) if "name" in payload else row["name"]
        path = self._validate_path(payload["path"]) if "path" in payload else (row["path"] or "")
        description = (
            self._validate_description(payload["description"])
            if "description" in payload
            else (row["description"] or "")
        )
        now = self._now()
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE dsoft_projects SET name=?, path=?, description=?, updated_at=? WHERE id=?",
                (name, path, description, now, project_id),
            )
            self.store._conn.commit()
        return self.get_project(project_id)

    def delete_project(self, project_id: Any) -> Dict[str, Any]:
        row = self._get_row(project_id)
        if row is None:
            raise KeyError("project_not_found")
        was_active = self._get_active_id() == project_id
        with self.store._lock:
            self.store._conn.execute("DELETE FROM dsoft_projects WHERE id=?", (project_id,))
            if was_active:
                self.store._conn.execute(
                    "DELETE FROM daemon_settings WHERE key=?", (SETTING_ACTIVE,)
                )
            self.store._conn.commit()
        return {"ok": True, "id": project_id, "was_active": was_active}

    def capture_project(self, project_id: Any) -> Dict[str, Any]:
        row = self._get_row(project_id)
        if row is None:
            raise KeyError("project_not_found")
        state = self._capture_state()
        now = self._now()
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE dsoft_projects SET state_json=?, summary_json=?, updated_at=? WHERE id=?",
                (
                    json.dumps(state, ensure_ascii=False, separators=(",", ":")),
                    json.dumps(state.get("summary", {}), ensure_ascii=False),
                    now,
                    project_id,
                ),
            )
            self.store._conn.commit()
        return {"ok": True, "project": self.get_project(project_id)}

    def switch_project(self, project_id: Any) -> Dict[str, Any]:
        row = self._get_row(project_id)
        if row is None:
            raise KeyError("project_not_found")
        try:
            state = json.loads(row["state_json"] or "{}")
        except (TypeError, ValueError) as exc:
            raise ProjectError("project_state_corrupt") from exc
        self._validate_state(state)
        previous_active = self._get_active_id()
        current_state = self._capture_state()
        safety_id = self._store_safety(current_state, previous_active)
        restored_tables = self._apply_state(state)
        self._set_active_id(project_id)
        return {
            "ok": True,
            "active_project_id": project_id,
            "previous_project_id": previous_active,
            "restored_tables": restored_tables,
            "safety_id": safety_id,
            "restart_notice": "Switched project configuration. Start a new app session to use the updated configuration.",
        }

    def active_project(self) -> Dict[str, Any]:
        active_id = self._get_active_id()
        if not active_id:
            return {"project": None, "active_project_id": None}
        row = self._get_row(active_id)
        if row is None:
            return {"project": None, "active_project_id": None}
        return {"project": self._public_project(row), "active_project_id": active_id}

    def list_safety(self) -> List[Dict[str, Any]]:
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT id, created_at, source_project_id FROM dsoft_project_safety ORDER BY id DESC"
            ).fetchall()
        return [
            {
                "id": int(row["id"]),
                "created_at": row["created_at"],
                "source_project_id": row["source_project_id"],
            }
            for row in rows
        ]


__all__ = ["ProjectError", "ProjectService", "PROJECT_TABLES"]
