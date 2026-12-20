"""First-write backups and snapshot copies for provider config files."""

from __future__ import annotations

import hashlib
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Union

PathLike = Union[str, Path]
LIVE_FIRST_WRITE = "live-first-write"


def _safe_backup_name(path: Path) -> str:
    resolved = str(path.resolve())
    digest = hashlib.sha256(resolved.encode("utf-8")).hexdigest()[:12]
    return f"{path.name}.{digest}.bak"


def backup_first_write(path: PathLike, backup_root: PathLike) -> Optional[Path]:
    """Copy ``path`` to ``<backup_root>/live-first-write`` once.

    Returns the backup path (existing or newly created), or None if the source
    file does not exist. Existing backups are never overwritten.
    """
    source = Path(path)
    if not source.is_file():
        return None
    target_dir = Path(backup_root) / LIVE_FIRST_WRITE
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / _safe_backup_name(source)
    if target.exists():
        return target
    shutil.copy2(source, target)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return target


def snapshot_file(path: PathLike, destination_dir: PathLike, *, label: Optional[str] = None) -> Optional[Path]:
    """Copy a file into a timestamped snapshot directory (used by tests / app writers)."""
    source = Path(path)
    if not source.is_file():
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    target_dir = Path(destination_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    suffix = f"-{label}" if label else ""
    target = target_dir / f"{stamp}{suffix}-{source.name}"
    counter = 1
    while target.exists():
        target = target_dir / f"{stamp}{suffix}-{counter}-{source.name}"
        counter += 1
    shutil.copy2(source, target)
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return target
