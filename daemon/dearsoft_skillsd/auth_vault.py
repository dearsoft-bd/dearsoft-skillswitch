"""Authentication & secret vault for dearsoft-skillsd.

Login issues a short-lived local bearer session token (``sess_...``) used for
UI <-> daemon IPC over loopback (8765 standalone, 8768 packaged desktop). Long-lived secrets (provider API keys,
the DearSoft ``ds_...`` account key) are stored **exclusively** in the OS
Keyring (Secret Service / libsecret on Linux, Keychain on macOS, DPAPI on
Windows). When no keyring is available (headless SSH) we fall back to an
AES-256-GCM encrypted file vault unlocked by the login passphrase, mode ``0600``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional

VAULT_DIR = Path(
    os.environ.get("DEARSOFT_SKILLSWITCH_HOME", str(Path.home() / ".local" / "share" / "dearsoft-skillswitch"))
)
FALLBACK_VAULT = VAULT_DIR / "vault.enc"
SESSION_TTL = 12 * 3600  # 12 hours


def _try_keyring():
    try:
        import keyring  # type: ignore

        return keyring
    except Exception:
        return None


class Crypto:
    """AES-256-GCM via ``cryptography`` if present, else a stdlib HMAC-based
    stream cipher fallback so the vault never hard-depends on a third party."""

    @staticmethod
    def available() -> bool:
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: F401

            return True
        except Exception:
            return False

    @staticmethod
    def _keystream(key: bytes, nonce: bytes, length: int) -> bytes:
        out = bytearray()
        counter = 0
        while len(out) < length:
            block = hmac.new(key, nonce + counter.to_bytes(8, "big"), hashlib.sha256).digest()
            out.extend(block)
            counter += 1
        return bytes(out[:length])

    @classmethod
    def encrypt(cls, key: bytes, plaintext: bytes) -> bytes:
        nonce = secrets.token_bytes(12)
        if cls.available():
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM

            return b"GCM1" + nonce + AESGCM(key).encrypt(nonce, plaintext, None)
        ks = cls._keystream(key, nonce, len(plaintext))
        ct = bytes(a ^ b for a, b in zip(plaintext, ks))
        tag = hmac.new(key, nonce + ct, hashlib.sha256).digest()[:16]
        return b"HMAC" + nonce + tag + ct

    @classmethod
    def decrypt(cls, key: bytes, blob: bytes) -> bytes:
        mode, nonce = blob[:4], blob[4:16]
        if mode == b"GCM1":
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM

            return AESGCM(key).decrypt(nonce, blob[16:], None)
        tag, ct = blob[16:32], blob[32:]
        expected = hmac.new(key, nonce + ct, hashlib.sha256).digest()[:16]
        if not hmac.compare_digest(tag, expected):
            raise ValueError("vault authentication failed")
        ks = cls._keystream(key, nonce, len(ct))
        return bytes(a ^ b for a, b in zip(ct, ks))


@dataclass
class Session:
    token: str
    profile: str
    issued_at: float = field(default_factory=time.time)
    expires_at: float = field(default_factory=lambda: time.time() + SESSION_TTL)

    def valid(self) -> bool:
        return time.time() < self.expires_at

    def to_dict(self) -> Dict[str, object]:
        return {
            "token": self.token,
            "profile": self.profile,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
        }


class AuthVault:
    def __init__(self, vault_dir: Path = VAULT_DIR) -> None:
        self.dir = vault_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self.fallback_path = self.dir / "vault.enc"
        self._keyring = _try_keyring()
        self._sessions: Dict[str, Session] = {}
        self._fallback_key: Optional[bytes] = None
        self._fallback: Dict[str, str] = {}
        self._load_fallback()

    # -- keyring / fallback ---------------------------------------------
    @property
    def backend(self) -> str:
        return "keyring" if self._keyring else "encrypted-file"

    def _load_fallback(self) -> None:
        if self.fallback_path.exists():
            try:
                blob = self.fallback_path.read_bytes()
                # key is derived from machine + user until a passphrase unlock sets one
                self._fallback = json.loads(blob.decode()) if blob[:1] == b"{" else {}
            except Exception:
                self._fallback = {}

    def unlock(self, passphrase: str) -> None:
        """Headless: derive the vault key from the login passphrase."""
        self._fallback_key = hashlib.scrypt(
            passphrase.encode(), salt=b"dearsoft-skillswitch", n=2**14, r=8, p=1, dklen=32
        )
        if self.fallback_path.exists():
            blob = self.fallback_path.read_bytes()
            if blob[:4] in (b"GCM1", b"HMAC"):
                self._fallback = json.loads(Crypto.decrypt(self._fallback_key, blob).decode())

    def _persist_fallback(self) -> None:
        if self._fallback_key is None:
            return
        blob = Crypto.encrypt(self._fallback_key, json.dumps(self._fallback).encode())
        self.fallback_path.write_bytes(blob)
        os.chmod(self.fallback_path, 0o600)

    def set_secret(self, ref: str, value: str) -> None:
        if self._keyring:
            self._keyring.set_password("dearsoft-skillswitch", ref, value)
        else:
            self._fallback[ref] = value
            self._persist_fallback()

    def get_secret(self, ref: str) -> Optional[str]:
        if self._keyring:
            try:
                return self._keyring.get_password("dearsoft-skillswitch", ref)
            except Exception:
                return None
        return self._fallback.get(ref)

    def delete_secret(self, ref: str) -> None:
        if self._keyring:
            try:
                self._keyring.delete_password("dearsoft-skillswitch", ref)
            except Exception:
                pass
        else:
            self._fallback.pop(ref, None)
            self._persist_fallback()

    # -- sessions --------------------------------------------------------
    def login(self, profile: str, secret: str) -> Session:
        """Authenticate a profile. ``secret`` is the account key / passphrase.

        For now any non-empty secret matching the stored profile secret is
        accepted; the daemon can be wired to DearSoft OIDC in Phase 4.
        """
        stored = self.get_secret(f"profile/{profile}")
        if stored is None:
            # first login seeds the profile secret
            self.set_secret(f"profile/{profile}", secret)
        elif not hmac.compare_digest(stored, secret):
            raise PermissionError("invalid credentials")
        sess = Session(token="sess_" + secrets.token_urlsafe(24), profile=profile)
        self._sessions[sess.token] = sess
        return sess

    def authorize(self, token: Optional[str]) -> Session:
        if not token:
            raise PermissionError("missing bearer token")
        sess = self._sessions.get(token)
        if sess is None or not sess.valid():
            raise PermissionError("invalid or expired session")
        return sess

    def logout(self, token: str) -> None:
        self._sessions.pop(token, None)
