"""Crash-safe intent journal for multi-file provider switches.

A row/file is written before a switch starts and marked done afterwards. On
startup the daemon scans pending intents and finishes (or rolls back) them.
"""

from __future__ import annotations

import json
import secrets
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Union

from .atomic import atomic_write_text

PathLike = Union[str, Path]


class IntentJournal:
    def __init__(self, root: PathLike) -> None:
        self.root = Path(root) / "routing-intents"

    def _write(self, record: Dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        target = self.root / f"{record['id']}.json"
        atomic_write_text(target, json.dumps(record, ensure_ascii=False, indent=2) + "\n", mode=0o600)

    def begin(self, app: str, kind: str, payload: Optional[Dict[str, Any]] = None) -> str:
        intent_id = f"{int(time.time() * 1000):.0f}-{secrets.token_hex(6)}"
        record = {
            "id": intent_id,
            "app": app,
            "kind": kind,
            "payload": payload or {},
            "state": "pending",
            "created_at": time.time(),
        }
        self._write(record)
        return intent_id

    def _load(self, intent_id: str) -> Optional[Dict[str, Any]]:
        path = self.root / f"{intent_id}.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _update(self, intent_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        record = self._load(intent_id)
        if record is None:
            return None
        record.update(fields)
        self._write(record)
        return record

    def complete(self, intent_id: str, result: Any = None) -> None:
        self._update(intent_id, state="done", completed_at=time.time(), result=result)

    def fail(self, intent_id: str, error: str) -> None:
        self._update(intent_id, state="failed", completed_at=time.time(), error=str(error))

    def get(self, intent_id: str) -> Optional[Dict[str, Any]]:
        return self._load(intent_id)

    def list(self, state: Optional[str] = "pending") -> List[Dict[str, Any]]:
        if not self.root.is_dir():
            return []
        records: List[Dict[str, Any]] = []
        for path in self.root.glob("*.json"):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if state is None or record.get("state") == state:
                records.append(record)
        records.sort(key=lambda item: (item.get("created_at", 0), item.get("id", "")))
        return records

    def recover(self, handler: Callable[[Dict[str, Any]], Any]) -> List[Dict[str, Any]]:
        """Run ``handler`` for every pending intent (oldest first).

        Handler success marks the intent done; an exception marks it failed and
        processing continues with the next intent.
        """
        processed: List[Dict[str, Any]] = []
        for record in self.list("pending"):
            try:
                result = handler(record)
            except Exception as exc:  # noqa: BLE001 - surface every failure in the journal
                self.fail(record["id"], str(exc))
                processed.append({"id": record["id"], "ok": False, "error": str(exc)})
                continue
            self.complete(record["id"], result=result)
            processed.append({"id": record["id"], "ok": True, "result": result})
        return processed
