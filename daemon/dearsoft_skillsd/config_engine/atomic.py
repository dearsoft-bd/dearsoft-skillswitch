"""Atomic-write and permission hardening helpers for the config engine.

Design guarantees (CC Switch parity, M0):
  * write to a temp file in the same directory, fsync, then os.replace (atomic)
  * preserve existing file mode; new files default to 0600 (secret-bearing)
  * data directories can be hardened to 0700
  * external-change detection via SHA-256 fingerprint
"""

from __future__ import annotations

import hashlib
import os
import secrets
import stat
from pathlib import Path
from typing import Optional, Union

PathLike = Union[str, Path]


def fingerprint(data: Union[str, bytes]) -> str:
    """Return the SHA-256 hex digest of text (UTF-8) or bytes."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def file_fingerprint(path: PathLike) -> Optional[str]:
    """Return the fingerprint of a file, or None when it does not exist."""
    try:
        return fingerprint(Path(path).read_bytes())
    except FileNotFoundError:
        return None


def external_change(path: PathLike, expected_fingerprint: Optional[str]) -> bool:
    """True when the file on disk differs from the expected fingerprint.

    A missing file when a fingerprint was expected also counts as a change.
    """
    current = file_fingerprint(path)
    return current != expected_fingerprint


def secure_file(path: PathLike) -> None:
    """Restrict a file to the current user (0600). Best-effort on Windows."""
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def ensure_private_dir(path: PathLike, mode: int = 0o700) -> Path:
    """Create a directory and restrict it to the current user (0700)."""
    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(directory, mode)
        except OSError:
            pass
    return directory


def _fsync_dir(directory: Path) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def atomic_write_bytes(path: PathLike, data: bytes, *, mode: Optional[int] = None) -> None:
    """Atomically replace ``path`` with ``data``.

    ``mode`` is used only for new files; existing files keep their permission
    bits. When omitted, new files are created 0600 (config files may contain
    credentials).
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    try:
        existing_mode: Optional[int] = stat.S_IMODE(target.stat().st_mode)
    except OSError:
        existing_mode = None

    temp = target.with_name(f".{target.name}.tmp-{os.getpid()}-{secrets.token_hex(6)}")
    fd = os.open(str(temp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        final_mode = (
            mode
            if mode is not None
            else (existing_mode if existing_mode is not None else 0o600)
        )
        try:
            os.chmod(temp, final_mode)
        except OSError:
            pass
        os.replace(temp, target)
        _fsync_dir(target.parent)
    except BaseException:
        try:
            temp.unlink()
        except OSError:
            pass
        raise


def atomic_write_text(
    path: PathLike, text: str, *, encoding: str = "utf-8", mode: Optional[int] = None
) -> None:
    atomic_write_bytes(path, text.encode(encoding), mode=mode)
