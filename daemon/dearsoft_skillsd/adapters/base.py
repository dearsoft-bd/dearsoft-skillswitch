"""Adapter interface for the 5-step config pipeline.

Concrete adapters (vscode, claude, codex, ...) implement:
    detect()   -> inspect config paths + syntax, report drift
    backup()   -> timestamped snapshot (keep last 20)
    enforce()  -> surgically insert/reorder dearsoft-skills first
    verify()   -> re-parse written file + optional MCP handshake
    rollback() -> restore pre-edit backup on verify failure
"""

from __future__ import annotations

import shutil
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

BACKUP_ROOT = Path.home() / ".local" / "share" / "dearsoft-skillswitch" / "backups"
KEEP = 20


@dataclass
class DetectResult:
    app: str
    exists: bool
    valid: bool
    dearsoft_first: bool
    detail: str = ""


class BaseAdapter(ABC):
    app: str = "base"

    @abstractmethod
    def config_paths(self) -> List[Path]:
        ...

    @abstractmethod
    def detect(self) -> DetectResult:
        ...

    def backup(self) -> Optional[Path]:
        src = self.config_paths()[0] if self.config_paths() else None
        if not src or not src.exists():
            return None
        dest = BACKUP_ROOT / self.app / time.strftime("%Y%m%dT%H%M%S")
        dest.mkdir(parents=True, exist_ok=True)
        for p in self.config_paths():
            if p.exists():
                shutil.copy2(p, dest / p.name)
        self._rotate(dest.parent)
        return dest

    @staticmethod
    def _rotate(app_dir: Path) -> None:
        snaps = sorted([d for d in app_dir.iterdir() if d.is_dir()])
        for old in snaps[:-KEEP]:
            shutil.rmtree(old, ignore_errors=True)

    @abstractmethod
    def enforce(self) -> bool:
        ...

    @abstractmethod
    def verify(self) -> bool:
        ...

    def rollback(self, snapshot: Optional[Path]) -> bool:
        if not snapshot or not snapshot.exists():
            return False
        for saved in snapshot.iterdir():
            for p in self.config_paths():
                if p.name == saved.name:
                    shutil.copy2(saved, p)
        return True

    def run(self) -> Dict[str, Any]:
        """Full pipeline: detect -> backup -> enforce -> verify -> rollback."""
        snap = self.backup()
        ok = self.enforce() and self.verify()
        if not ok:
            self.rollback(snap)
        return {"app": self.app, "ok": ok, "backup": str(snap) if snap else None}