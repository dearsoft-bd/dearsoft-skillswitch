"""Data tools backend (M5b): SQL export/import and DB backup manager.

- SQL export dumps schema + rows for configuration tables with secret-looking
  columns redacted to NULL (secrets live in the vault/keyring, never here).
- SQL import validates statements strictly (only CREATE TABLE/INDEX and
  INSERT [OR REPLACE|IGNORE] allowed), runs a dry-run in memory, creates a
  safety DB backup before applying, and applies atomically in a transaction.
- DB backup manager stores SQLite snapshots under ``db-backups`` with 0600,
  supports create/list/restore (with pre-restore safety backup)/rename/delete
  and retention settings in daemon_settings.
"""

from __future__ import annotations

import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SECRET_COLUMN_RE = re.compile(
    r"(^|_)(secret|password|passwd|api_key|apikey|access_token|refresh_token|auth_token|"
    r"authorization|cookie|private_key|credentials?)(_|$)",
    re.IGNORECASE,
)
SKIPPED_TABLES = {"usage_events", "usage_rollups_daily"}
BACKUP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.sqlite3$")
BACKUP_NAME_RE = re.compile(r"^(\d{8}-\d{6})-([A-Za-z0-9_-]{1,60})\.sqlite3$")
LABEL_RE = re.compile(r"[^A-Za-z0-9_-]+")
ALLOWED_STMT_RE = re.compile(
    r"^\s*(?:CREATE\s+(?:TABLE|(?:UNIQUE\s+)?INDEX)\s+(?:IF\s+NOT\s+EXISTS\s+)?|"
    r"INSERT\s+(?:OR\s+(?:REPLACE|IGNORE)\s+)?INTO\s+)",
    re.IGNORECASE,
)
MAX_SQL_BYTES = 10 * 1024 * 1024
SETTING_INTERVAL = "backup.auto_interval_hours"
SETTING_RETENTION = "backup.retention_count"


class DataToolsError(ValueError):
    pass


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _sql_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "X'" + bytes(value).hex() + "'"
    text = str(value).replace("'", "''")
    return "'" + text + "'"


def _create_if_not_exists(sql: str) -> str:
    match = re.match(
        r"(?is)^\s*CREATE\s+(TABLE|UNIQUE\s+INDEX|INDEX)\s+(IF\s+NOT\s+EXISTS\s+)?(.*)$",
        sql or "",
    )
    if not match:
        return sql
    return f"CREATE {match.group(1)} IF NOT EXISTS {match.group(3)}"


def split_sql_statements(sql: str) -> List[str]:
    """Split SQL into statements respecting quotes and comments."""
    statements: List[str] = []
    buf: List[str] = []
    i = 0
    n = len(sql)
    quote: Optional[str] = None
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if quote:
            buf.append(ch)
            if quote == "]":
                if ch == "]":
                    quote = None
                i += 1
                continue
            if ch == quote:
                if nxt == quote:
                    buf.append(nxt)
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "[":
            quote = "]"
            buf.append(ch)
            i += 1
            continue
        if ch == "-" and nxt == "-":
            while i < n and sql[i] != "\n":
                i += 1
            buf.append("\n")
            continue
        if ch == "/" and nxt == "*":
            end = sql.find("*/", i + 2)
            if end == -1:
                raise DataToolsError("unterminated block comment")
            i = end + 2
            buf.append(" ")
            continue
        if ch == ";":
            statement = "".join(buf).strip()
            if statement:
                statements.append(statement)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if quote:
        raise DataToolsError("unterminated quoted string")
    tail = "".join(buf).strip()
    if tail:
        statements.append(tail)
    return statements


class DataToolsService:
    def __init__(self, store: Any, *, backup_dir: Optional[Path] = None, clock: Any = None) -> None:
        self.store = store
        self.clock = clock or time.time
        db_path = getattr(store, "db_path", None)
        if backup_dir is None and db_path is not None:
            backup_dir = Path(db_path).parent / "db-backups"
        self.backup_dir = Path(backup_dir) if backup_dir is not None else None

    def _now(self) -> float:
        try:
            return float(self.clock())
        except Exception:  # noqa: BLE001
            return time.time()

    # -- SQL export ------------------------------------------------------

    def export_sql(self, *, include_usage: bool = False) -> Dict[str, Any]:
        conn = self.store._conn
        with self.store._lock:
            rows = conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            index_rows = conn.execute(
                "SELECT name, tbl_name, sql FROM sqlite_master WHERE type='index' "
                "AND sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY name"
            ).fetchall()
            table_names = [row["name"] for row in rows]
            skip = set(SKIPPED_TABLES)
            if include_usage:
                skip -= SKIPPED_TABLES
            skipped_tables = [name for name in table_names if name in skip]
            lines: List[str] = [
                "-- DearSoft Skill Switch SQL export (secrets redacted to NULL)",
                f"-- exported_at: {int(self._now())}",
            ]
            redacted_columns: List[Dict[str, str]] = []
            row_count = 0
            exported_tables = 0
            for row in rows:
                table = row["name"]
                if table in skip:
                    continue
                schema = row["sql"] or ""
                lines.append(_create_if_not_exists(schema) + ";")
                columns = [col["name"] for col in conn.execute(f"PRAGMA table_info({_quote_ident(table)})").fetchall()]
                secret_cols = {col for col in columns if SECRET_COLUMN_RE.search(col)}
                for col in sorted(secret_cols):
                    redacted_columns.append({"table": table, "column": col})
                data_rows = conn.execute(
                    f"SELECT * FROM {_quote_ident(table)}"
                ).fetchall()
                if data_rows:
                    col_sql = ", ".join(_quote_ident(col) for col in columns)
                    for data_row in data_rows:
                        values = []
                        for col in columns:
                            values.append("NULL" if col in secret_cols else _sql_literal(data_row[col]))
                        lines.append(
                            f"INSERT OR REPLACE INTO {_quote_ident(table)} ({col_sql}) VALUES ({', '.join(values)});"
                        )
                        row_count += 1
                exported_tables += 1
            for index_row in index_rows:
                if index_row["tbl_name"] in skip:
                    continue
                if index_row["sql"]:
                    lines.append(_create_if_not_exists(index_row["sql"]) + ";")
        sql_text = "\n".join(lines) + "\n"
        return {
            "ok": True,
            "format": "sql",
            "filename": "dearsoft-skillswitch-export.sql",
            "sql": sql_text,
            "size_bytes": len(sql_text.encode("utf-8")),
            "table_count": exported_tables,
            "row_count": row_count,
            "skipped_tables": skipped_tables,
            "redacted_columns": redacted_columns,
            "secrets_redacted": True,
            "exported_at": self._now(),
        }

    # -- SQL import ------------------------------------------------------

    def import_sql(self, sql_text: Any, *, dry_run: bool = False) -> Dict[str, Any]:
        if not isinstance(sql_text, str) or not sql_text.strip():
            raise DataToolsError("sql is required")
        if len(sql_text.encode("utf-8", errors="replace")) > MAX_SQL_BYTES:
            raise DataToolsError("sql is too large")
        statements = split_sql_statements(sql_text)
        if not statements:
            raise DataToolsError("sql contains no statements")
        tables: List[str] = []
        for index, statement in enumerate(statements):
            if not ALLOWED_STMT_RE.match(statement):
                first = statement.strip().split(None, 1)[0][:40]
                raise DataToolsError(f"statement {index + 1} is not allowed: {first}")
            match = re.match(
                r"(?is)^\s*(?:CREATE\s+(?:TABLE|(?:UNIQUE\s+)?INDEX)\s+(?:IF\s+NOT\s+EXISTS\s+)?|"
                r"INSERT\s+(?:OR\s+(?:REPLACE|IGNORE)\s+)?INTO\s+)([A-Za-z0-9_.\"`\[\]-]+)",
                statement,
            )
            if match:
                table = match.group(1).strip('"`[]').split(".")[-1][:100]
                if table and table not in tables:
                    tables.append(table)
        # Validate by executing against an in-memory database.
        mem = sqlite3.connect(":memory:")
        try:
            for statement in statements:
                mem.execute(statement)
            mem.commit()
        except sqlite3.Error as exc:
            raise DataToolsError(f"sql validation failed: {exc}") from exc
        finally:
            mem.close()
        summary = {
            "ok": True,
            "dry_run": bool(dry_run),
            "imported": not dry_run,
            "statement_count": len(statements),
            "tables": tables,
            "safety_backup": None,
        }
        if dry_run:
            return summary
        safety = self._create_db_backup("pre-sql-import", prune=False)
        conn = self.store._conn
        with self.store._lock:
            try:
                conn.commit()
            except sqlite3.Error:
                pass
            try:
                conn.execute("BEGIN IMMEDIATE")
                for statement in statements:
                    conn.execute(statement)
                conn.commit()
            except sqlite3.Error as exc:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
                raise DataToolsError(f"sql import failed: {exc}") from exc
        summary["safety_backup"] = safety
        return summary

    # -- DB backup manager ----------------------------------------------

    def _ensure_backup_dir(self) -> Path:
        if self.backup_dir is None:
            raise DataToolsError("backup_dir_unavailable")
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.backup_dir, 0o700)
        except OSError:
            pass
        return self.backup_dir

    def _backup_path(self, backup_id: Any) -> Path:
        if not isinstance(backup_id, str) or not BACKUP_ID_RE.match(backup_id):
            raise DataToolsError("invalid backup id")
        directory = self._ensure_backup_dir()
        path = (directory / backup_id).resolve()
        if path.parent != directory.resolve():
            raise DataToolsError("invalid backup id")
        if not path.is_file():
            raise KeyError("backup_not_found")
        return path

    def _public_backup(self, path: Path) -> Dict[str, Any]:
        stat = path.stat()
        match = BACKUP_NAME_RE.match(path.name)
        if match:
            try:
                created_at = (
                    datetime.strptime(match.group(1), "%Y%m%d-%H%M%S")
                    .replace(tzinfo=timezone.utc)
                    .timestamp()
                )
            except ValueError:
                created_at = stat.st_mtime
            label = match.group(2)
        else:
            created_at = stat.st_mtime
            label = path.stem
        return {
            "id": path.name,
            "label": label,
            "size_bytes": stat.st_size,
            "created_at": created_at,
        }

    def list_backups(self) -> List[Dict[str, Any]]:
        if self.backup_dir is None or not self.backup_dir.is_dir():
            return []
        backups = []
        for path in self.backup_dir.iterdir():
            if path.is_file() and BACKUP_ID_RE.match(path.name):
                backups.append(self._public_backup(path))
        backups.sort(key=lambda item: (item["created_at"], item["id"]), reverse=True)
        return backups

    def _create_db_backup(self, label: str, *, prune: bool) -> Dict[str, Any]:
        directory = self._ensure_backup_dir()
        safe = LABEL_RE.sub("-", str(label or "").strip()).strip("-_")[:40] or "manual"
        now = self._now()
        stamp = datetime.fromtimestamp(now, timezone.utc).strftime("%Y%m%d-%H%M%S")
        name = f"{stamp}-{safe}.sqlite3"
        counter = 1
        while (directory / name).exists():
            name = f"{stamp}-{safe}-{counter}.sqlite3"
            counter += 1
        path = directory / name
        with self.store._lock:
            dst = sqlite3.connect(str(path))
            try:
                self.store._conn.backup(dst)
            finally:
                dst.close()
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        if prune:
            self._prune_backups()
        return self._public_backup(path)

    def create_backup(self, label: Any = "manual") -> Dict[str, Any]:
        if label is None:
            label = "manual"
        if not isinstance(label, str) or len(label) > 120:
            raise DataToolsError("label must be a string up to 120 chars")
        return {"ok": True, "backup": self._create_db_backup(label, prune=True)}

    def _prune_backups(self) -> List[str]:
        settings = self.get_backup_settings()
        retention = max(1, int(settings["retention_count"]))
        backups = self.list_backups()
        removed: List[str] = []
        if len(backups) <= retention:
            return removed
        oldest = list(reversed(backups))[: len(backups) - retention]
        directory = self._ensure_backup_dir()
        for item in oldest:
            try:
                (directory / item["id"]).unlink()
                removed.append(item["id"])
            except OSError:
                pass
        return removed

    def restore_backup(self, backup_id: Any) -> Dict[str, Any]:
        source_path = self._backup_path(backup_id)
        safety = self._create_db_backup("pre-restore", prune=False)
        with self.store._lock:
            try:
                self.store._conn.commit()
            except sqlite3.Error:
                pass
            src = sqlite3.connect(str(source_path))
            try:
                src.backup(self.store._conn)
                self.store._conn.commit()
            except sqlite3.Error as exc:
                raise DataToolsError(f"backup_restore_failed: {exc}") from exc
            finally:
                src.close()
        return {"ok": True, "restored": backup_id, "safety_backup": safety}

    def rename_backup(self, backup_id: Any, label: Any) -> Dict[str, Any]:
        source_path = self._backup_path(backup_id)
        if not isinstance(label, str):
            raise DataToolsError("label is required")
        safe = LABEL_RE.sub("-", label.strip()).strip("-_")[:40]
        if not safe:
            raise DataToolsError("label is invalid")
        match = BACKUP_NAME_RE.match(source_path.name)
        stamp = match.group(1) if match else datetime.fromtimestamp(
            source_path.stat().st_mtime, timezone.utc
        ).strftime("%Y%m%d-%H%M%S")
        new_name = f"{stamp}-{safe}.sqlite3"
        target = source_path.parent / new_name
        if target.exists() and target != source_path:
            counter = 1
            while (source_path.parent / f"{stamp}-{safe}-{counter}.sqlite3").exists():
                counter += 1
            new_name = f"{stamp}-{safe}-{counter}.sqlite3"
            target = source_path.parent / new_name
        if target != source_path:
            source_path.rename(target)
        return {"ok": True, "backup": self._public_backup(target)}

    def delete_backup(self, backup_id: Any) -> Dict[str, Any]:
        path = self._backup_path(backup_id)
        path.unlink()
        return {"ok": True, "deleted": backup_id}

    # -- backup settings -------------------------------------------------

    def _get_setting(self, key: str) -> Optional[str]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT value FROM daemon_settings WHERE key=?", (key,)
            ).fetchone()
        return row["value"] if row is not None else None

    def get_backup_settings(self) -> Dict[str, Any]:
        try:
            interval = int(float(self._get_setting(SETTING_INTERVAL) or 0))
        except (TypeError, ValueError):
            interval = 0
        try:
            retention = int(float(self._get_setting(SETTING_RETENTION) or 10))
        except (TypeError, ValueError):
            retention = 10
        return {
            "auto_interval_hours": max(0, min(interval, 168)),
            "retention_count": max(1, min(retention, 100)),
            "backup_dir": "db-backups",
        }

    def update_backup_settings(self, payload: Any) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise DataToolsError("settings payload must be an object")
        unknown = set(payload) - {"auto_interval_hours", "retention_count"}
        if unknown:
            raise DataToolsError(f"unknown backup settings fields: {', '.join(sorted(unknown))}")
        current = self.get_backup_settings()
        interval = current["auto_interval_hours"]
        retention = current["retention_count"]
        if "auto_interval_hours" in payload:
            value = payload["auto_interval_hours"]
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 168:
                raise DataToolsError("auto_interval_hours must be an integer between 0 and 168")
            interval = value
        if "retention_count" in payload:
            value = payload["retention_count"]
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 100:
                raise DataToolsError("retention_count must be an integer between 1 and 100")
            retention = value
        with self.store._lock:
            for key, value in ((SETTING_INTERVAL, interval), (SETTING_RETENTION, retention)):
                self.store._conn.execute(
                    "INSERT INTO daemon_settings (key, value) VALUES (?,?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, str(value)),
                )
            self.store._conn.commit()
        removed = self._prune_backups()
        return {"ok": True, **self.get_backup_settings(), "pruned": removed}

    def info(self) -> Dict[str, Any]:
        db_path = getattr(self.store, "db_path", None)
        db_size = None
        if db_path is not None:
            try:
                db_size = Path(db_path).stat().st_size
            except OSError:
                db_size = None
        table_count = 0
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT COUNT(*) AS count FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%'"
            ).fetchone()
            table_count = int(row["count"] or 0)
        return {
            "ok": True,
            "data_dir": str(Path(db_path).parent) if db_path is not None else "",
            "db_name": Path(db_path).name if db_path is not None else "",
            "db_size_bytes": db_size,
            "table_count": table_count,
            "backup_count": len(self.list_backups()),
            "backup_settings": self.get_backup_settings(),
            "sql_export_secrets_redacted": True,
        }


__all__ = [
    "DataToolsError",
    "DataToolsService",
    "split_sql_statements",
    "SECRET_COLUMN_RE",
]
