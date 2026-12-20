"""Foundation for per-app config writers (CC Switch parity M1).

Writers are thin declarations of key fields + editor view projection on top of
``config_engine`` (atomic writes, first-write backups, intent journal,
external-change detection). Only the declared key fields are changed; every
other byte of the app config file is preserved by the surgical editors.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..config_engine import (
    atomic_write_text,
    backup_first_write,
    file_fingerprint,
    fingerprint,
)


class WriterError(Exception):
    """Base class for writer failures (nothing was written)."""


class UnsupportedAppError(WriterError):
    """No writer is registered for the requested app."""


class ParseError(WriterError):
    """The existing app config could not be parsed; abort untouched."""


class NeedsRoutingError(WriterError):
    """The provider's upstream format needs the local gateway (M2)."""


class ExternalChangeError(WriterError):
    """The config file changed on disk since it was read."""

    def __init__(self, path: Path, expected: Optional[str], actual: Optional[str]) -> None:
        self.path = Path(path)
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"external change detected for {self.path}; nothing was written"
        )


@dataclass
class ProviderTarget:
    """Provider data a writer needs; credentials are passed in, never stored."""

    app_id: str
    name: str = ""
    kind: str = "api_key"  # "api_key" | "official"
    card_id: Optional[str] = None
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    default_model: Optional[str] = None
    env: Dict[str, str] = field(default_factory=dict)
    settings: Dict[str, Any] = field(default_factory=dict)

    def public_dict(self) -> Dict[str, Any]:
        return {
            "app_id": self.app_id,
            "name": self.name,
            "kind": self.kind,
            "card_id": self.card_id,
            "base_url": self.base_url,
            "default_model": self.default_model,
        }


@dataclass
class FilePlan:
    path: Path
    label: str
    original_exists: bool
    original_text: Optional[str]
    new_text: Optional[str]
    changed: bool
    mode: Optional[int] = None

    def preview(self, include_content: bool = True) -> Dict[str, Any]:
        return {
            "path": str(self.path),
            "label": self.label,
            "exists": self.original_exists,
            "changed": self.changed,
            "fingerprint": fingerprint(self.original_text) if self.original_text is not None else None,
            "before": self.original_text if include_content else None,
            "after": self.new_text if include_content else None,
        }


@dataclass
class SwitchPlan:
    app_id: str
    target: ProviderTarget
    files: List[FilePlan] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def changed_files(self) -> List[FilePlan]:
        return [item for item in self.files if item.changed]

    def preview(self, include_content: bool = True) -> Dict[str, Any]:
        return {
            "app_id": self.app_id,
            "target": self.target.public_dict(),
            "files": [item.preview(include_content=include_content) for item in self.files],
            "warnings": list(self.warnings),
            "changed_file_count": len(self.changed_files),
        }


def plan_file(
    path: Path,
    label: str,
    original_exists: bool,
    original_text: Optional[str],
    new_text: Optional[str],
    *,
    mode: Optional[int] = None,
) -> FilePlan:
    if original_exists:
        changed = original_text != new_text
    else:
        changed = new_text is not None
    return FilePlan(
        path=Path(path),
        label=label,
        original_exists=original_exists,
        original_text=original_text,
        new_text=new_text,
        changed=changed,
        mode=mode,
    )


def execute_plan(
    plan: SwitchPlan,
    backup_root: Optional[Path] = None,
    *,
    journal: Any = None,
    expected_fingerprints: Optional[Dict[Any, Optional[str]]] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Apply a switch plan safely.

    Order of operations: external-change check → intent begin → first-write
    backup → atomic writes (rollback on failure) → intent complete.
    """
    expected: Dict[str, Optional[str]] = {}
    if expected_fingerprints:
        expected = {str(Path(key)): value for key, value in expected_fingerprints.items()}
    for item in plan.files:
        key = str(item.path)
        if key in expected:
            current = file_fingerprint(item.path)
            if current != expected[key]:
                raise ExternalChangeError(item.path, expected[key], current)

    changed_files = plan.changed_files
    if dry_run or not changed_files:
        return {
            "ok": True,
            "dry_run": bool(dry_run),
            "changed_files": [str(item.path) for item in changed_files],
            "backed_up": [],
            "intent_id": None,
        }
    if backup_root is None:
        raise WriterError("backup_root is required for writes")

    intent_id: Optional[str] = None
    if journal is not None:
        intent_id = journal.begin(
            plan.app_id,
            "switch",
            {
                "card_id": plan.target.card_id,
                "target_kind": plan.target.kind,
                "files": [str(item.path) for item in changed_files],
            },
        )

    backed_up: List[str] = []
    for item in changed_files:
        if item.original_exists:
            backup = backup_first_write(item.path, backup_root)
            if backup is not None:
                backed_up.append(str(backup))

    written: List[FilePlan] = []
    try:
        for item in changed_files:
            if item.new_text is None:
                if item.path.exists():
                    item.path.unlink()
            else:
                atomic_write_text(item.path, item.new_text, mode=item.mode)
            written.append(item)
    except Exception as exc:
        for item in reversed(written):
            try:
                if item.original_exists and item.original_text is not None:
                    atomic_write_text(item.path, item.original_text, mode=item.mode)
                elif not item.original_exists and item.path.exists():
                    item.path.unlink()
            except Exception:  # noqa: BLE001 - best-effort rollback
                pass
        if journal is not None and intent_id is not None:
            journal.fail(intent_id, f"{type(exc).__name__}: {exc}")
        raise

    if journal is not None and intent_id is not None:
        journal.complete(intent_id, {"changed_files": [str(item.path) for item in changed_files]})
    return {
        "ok": True,
        "dry_run": False,
        "changed_files": [str(item.path) for item in changed_files],
        "backed_up": backed_up,
        "intent_id": intent_id,
    }
