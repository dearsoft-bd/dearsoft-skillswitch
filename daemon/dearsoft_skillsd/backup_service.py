"""Local backup service skeleton (M0-C).

Consistent SQLite snapshots via the sqlite3 online backup API, stored under
``<data-dir>/backups/db`` with 0700 dirs / 0600 files and tracked in the
``backups`` table (kind ``db``). Restore creates a safety backup first.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config_engine import ensure_private_dir, secure_file
from .migrations import ensure_schema


class BackupService:
    def __init__(self, store: Any, backup_dir: Optional[Path] = None) -> None:
        self.store = store
        self.backup_dir = (
            Path(backup_dir) if backup_dir is not None else Path(store.db_path).parent / "backups"
        )
        self.db_dir = self.backup_dir / "db"

    def _ensure_dirs(self) -> None:
        ensure_private_dir(self.backup_dir)
        ensure_private_dir(self.db_dir)

    @staticmethod
    def _to_dict(row: sqlite3.Row) -> Dict[str, Any]:
        try:
            meta = json.loads(row["meta_json"] or "{}")
        except (TypeError, ValueError):
            meta = {}
        return {
            "id": row["id"],
            "kind": row["kind"],
            "name": row["name"],
            "path": row["path"],
            "size_bytes": row["size_bytes"],
            "created_at": row["created_at"],
            "meta": meta,
            "exists": Path(row["path"]).exists(),
        }

    def get_backup(self, backup_id: str) -> Optional[Dict[str, Any]]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM backups WHERE id=?", (backup_id,)
            ).fetchone()
        return self._to_dict(row) if row is not None else None

    def list_backups(self, kind: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.store._lock:
            if kind:
                rows = self.store._conn.execute(
                    "SELECT * FROM backups WHERE kind=? ORDER BY created_at DESC, rowid DESC",
                    (kind,),
                ).fetchall()
            else:
                rows = self.store._conn.execute(
                    "SELECT * FROM backups ORDER BY created_at DESC, rowid DESC"
                ).fetchall()
        return [self._to_dict(row) for row in rows]

    def create_db_backup(self, label: str = "manual", kind: str = "db") -> Dict[str, Any]:
        self._ensure_dirs()
        now = time.time()
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now))
        safe_label = re.sub(r"[^A-Za-z0-9._-]", "-", str(label or "manual"))[:32] or "manual"
        backup_id = f"backup-{uuid.uuid4().hex[:16]}"
        name = f"{stamp}-{safe_label}-{backup_id[-8:]}.db"
        target = self.db_dir / name
        temp = self.db_dir / f".{name}.tmp"
        with self.store._lock:
            destination = sqlite3.connect(str(temp))
            try:
                self.store._conn.backup(destination)
                destination.commit()
            finally:
                destination.close()
        secure_file(temp)
        os.replace(temp, target)
        size_bytes = target.stat().st_size
        meta = {"label": safe_label, "db_path": str(self.store.db_path)}
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO backups (id, kind, name, path, size_bytes, created_at, meta_json) "
                "VALUES (?,?,?,?,?,?,?)",
                (backup_id, kind, name, str(target), size_bytes, now, json.dumps(meta)),
            )
            self.store._conn.commit()
        backup = self.get_backup(backup_id)
        assert backup is not None
        return backup

    def _safe_unlink(self, path: Path) -> None:
        try:
            resolved = path.resolve()
            resolved.relative_to(self.backup_dir.resolve())
        except (OSError, ValueError):
            return
        try:
            resolved.unlink()
        except FileNotFoundError:
            pass

    def delete_backup(self, backup_id: str) -> bool:
        backup = self.get_backup(backup_id)
        if backup is None:
            return False
        self._safe_unlink(Path(backup["path"]))
        with self.store._lock:
            self.store._conn.execute("DELETE FROM backups WHERE id=?", (backup_id,))
            self.store._conn.commit()
        return True

    def restore_backup(self, backup_id: str) -> Dict[str, Any]:
        backup = self.get_backup(backup_id)
        if backup is None:
            raise KeyError("backup_not_found")
        source_path = Path(backup["path"])
        if not source_path.exists():
            raise ValueError("backup_file_missing")
        source = sqlite3.connect(str(source_path))
        try:
            try:
                check = source.execute("PRAGMA integrity_check").fetchone()
            except sqlite3.DatabaseError:
                check = None
            if not check or check[0] != "ok":
                raise ValueError("backup_integrity_check_failed")
            safety = self.create_db_backup(label="pre-restore", kind="db")
            with self.store._lock:
                # Backup metadata describes files on disk, so preserve it across
                # the restore instead of reverting to the snapshot's older rows.
                metadata_rows = [
                    tuple(row)
                    for row in self.store._conn.execute(
                        "SELECT id, kind, name, path, size_bytes, created_at, meta_json FROM backups"
                    ).fetchall()
                ]
                try:
                    self.store._conn.commit()
                    source.backup(self.store._conn)
                    self.store._conn.commit()
                    ensure_schema(self.store._conn, self.store.db_path)
                    self.store._conn.executemany(
                        "INSERT OR IGNORE INTO backups "
                        "(id, kind, name, path, size_bytes, created_at, meta_json) "
                        "VALUES (?,?,?,?,?,?,?)",
                        metadata_rows,
                    )
                    self.store._conn.commit()
                except Exception:
                    self.store._conn.rollback()
                    raise
        finally:
            source.close()
        return {"ok": True, "restored": backup, "safety_backup": safety}

    def prune(self, kind: str = "db", keep: int = 10) -> int:
        if not isinstance(keep, int) or isinstance(keep, bool) or keep < 1:
            raise ValueError("keep must be a positive integer")
        backups = self.list_backups(kind=kind)
        removed = 0
        for backup in backups[keep:]:
            if self.delete_backup(backup["id"]):
                removed += 1
        return removed
