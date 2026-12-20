"""OAuth accounts backend (M4d).

Opt-in, feature-flagged account manager: managed OAuth login (authorization
code + PKCE with injectable transport for tests), token bundles stored only
in the vault, multi-account CRUD, default switching, token refresh, per-card
account bindings and enable/consent settings. Disabled by default; every
login/refresh requires explicit risk consent stored in daemon_settings.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

ACCOUNT_TYPES: Dict[str, Dict[str, Any]] = {
    "copilot": {
        "label": "GitHub Copilot",
        "authorize_url": "https://github.com/login/oauth/authorize",
        "token_url": "https://github.com/login/oauth/access_token",
        "profile_url": "https://api.github.com/user",
        "client_id": "dearsoft-skillswitch",
        "scopes": "read:user",
        "pkce": True,
    },
    "codex": {
        "label": "ChatGPT / Codex",
        "authorize_url": "https://auth.openai.com/oauth/authorize",
        "token_url": "https://auth.openai.com/oauth/token",
        "profile_url": "",
        "client_id": "dearsoft-skillswitch",
        "scopes": "openid profile email offline_access",
        "pkce": True,
    },
    "xai": {
        "label": "xAI (Grok)",
        "authorize_url": "https://accounts.x.ai/oauth2/authorize",
        "token_url": "https://accounts.x.ai/oauth2/token",
        "profile_url": "",
        "client_id": "dearsoft-skillswitch",
        "scopes": "openid profile email offline_access",
        "pkce": True,
    },
    "kimi": {
        "label": "Kimi",
        "authorize_url": "https://auth.moonshot.cn/oauth/authorize",
        "token_url": "https://auth.moonshot.cn/oauth/token",
        "profile_url": "",
        "client_id": "dearsoft-skillswitch",
        "scopes": "openid profile offline_access",
        "pkce": True,
    },
    "claude": {
        "label": "Claude",
        "authorize_url": "https://claude.ai/oauth/authorize",
        "token_url": "https://claude.ai/oauth/token",
        "profile_url": "",
        "client_id": "dearsoft-skillswitch",
        "scopes": "user:profile user:inference offline_access",
        "pkce": True,
    },
    "agy": {
        "label": "Antigravity",
        "authorize_url": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_url": "https://oauth2.googleapis.com/token",
        "profile_url": "",
        "client_id": "dearsoft-skillswitch",
        "scopes": "openid email profile offline_access",
        "pkce": True,
    },
    "workbuddy": {
        "label": "WorkBuddy",
        "authorize_url": "https://workbuddy.example.com/oauth/authorize",
        "token_url": "https://workbuddy.example.com/oauth/token",
        "profile_url": "",
        "client_id": "dearsoft-skillswitch",
        "scopes": "openid profile offline_access",
        "pkce": True,
    },
    "codebuddy": {
        "label": "CodeBuddy",
        "authorize_url": "https://codebuddy.example.com/oauth/authorize",
        "token_url": "https://codebuddy.example.com/oauth/token",
        "profile_url": "",
        "client_id": "dearsoft-skillswitch",
        "scopes": "openid profile offline_access",
        "pkce": True,
    },
}
ACCOUNT_TYPE_IDS = tuple(ACCOUNT_TYPES)
RISK_NOTICE = (
    "Signing in uses the provider's OAuth credentials through a local proxy. "
    "Check the provider's Terms of Service before enabling this account; only "
    "opt in if you accept the risk. Tokens are stored locally in the vault."
)
SETTING_ENABLED = "feature.accounts"
SETTING_CONSENT = "accounts.risk_consent"
LOGIN_TTL_S = 600
CARD_ID_RE = __import__("re").compile(r"^[A-Za-z0-9][A-Za-z0-9:._-]{0,127}$")


class AccountError(ValueError):
    pass


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _pkce_pair() -> Tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return verifier, challenge


class AccountService:
    def __init__(
        self,
        store: Any,
        vault: Any = None,
        *,
        clock: Any = None,
        transport: Optional[Callable[..., Tuple[int, Dict[str, str], bytes]]] = None,
        providers: Optional[Dict[str, Dict[str, Any]]] = None,
        redirect_uri: str = "http://127.0.0.1:8765/oauth/callback",
        timeout: float = 20.0,
    ) -> None:
        self.store = store
        self.vault = vault
        self.clock = clock or time.time
        self.transport = transport or self._default_transport
        self.redirect_uri = redirect_uri
        self.timeout = float(timeout)
        self.providers: Dict[str, Dict[str, Any]] = {}
        for type_id, base in ACCOUNT_TYPES.items():
            merged = dict(base)
            env_prefix = "DS_OAUTH_" + type_id.upper() + "_"
            merged["authorize_url"] = os.environ.get(
                env_prefix + "AUTHORIZE_URL", merged["authorize_url"]
            )
            merged["token_url"] = os.environ.get(
                env_prefix + "TOKEN_URL", merged["token_url"]
            )
            merged["client_id"] = os.environ.get(
                env_prefix + "CLIENT_ID", merged["client_id"]
            )
            if providers and type_id in providers:
                merged.update(providers[type_id])
            self.providers[type_id] = merged
        self._pending: Dict[str, Dict[str, Any]] = {}
        self.ensure_schema()

    def _now(self) -> float:
        try:
            return float(self.clock())
        except Exception:  # noqa: BLE001
            return time.time()

    def ensure_schema(self) -> None:
        with self.store._lock:
            self.store._conn.execute(
                """CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY,
                    account_type TEXT NOT NULL,
                    label TEXT,
                    credential_ref TEXT,
                    metadata_json TEXT DEFAULT '{}',
                    is_default INTEGER DEFAULT 0,
                    status TEXT DEFAULT 'active',
                    created_at REAL,
                    updated_at REAL
                )"""
            )
            self.store._conn.execute(
                """CREATE TABLE IF NOT EXISTS account_bindings (
                    card_id TEXT NOT NULL,
                    account_id TEXT NOT NULL,
                    PRIMARY KEY (card_id, account_id)
                )"""
            )
            self.store._conn.commit()

    # -- settings --------------------------------------------------------

    def _get_setting(self, key: str) -> Optional[str]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT value FROM daemon_settings WHERE key=?", (key,)
            ).fetchone()
        return row["value"] if row is not None else None

    def _set_setting(self, key: str, value: str) -> None:
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO daemon_settings (key, value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            self.store._conn.commit()

    def _flag(self, key: str) -> bool:
        raw = self._get_setting(key)
        if raw is None:
            return False
        return str(raw).strip().lower() in ("1", "true", "on", "yes")

    def accounts_enabled(self) -> bool:
        return self._flag(SETTING_ENABLED)

    def consent_given(self) -> bool:
        return self._flag(SETTING_CONSENT)

    def get_settings(self) -> Dict[str, Any]:
        return {
            "enabled": self.accounts_enabled(),
            "consent": self.consent_given(),
            "risk_notice": RISK_NOTICE,
            "types": self.account_types(),
        }

    def update_settings(self, payload: Any) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise AccountError("settings payload must be an object")
        unknown = set(payload) - {"enabled", "consent"}
        if unknown:
            raise AccountError(
                f"unknown accounts settings fields: {', '.join(sorted(unknown))}"
            )
        enabled = self.accounts_enabled()
        consent = self.consent_given()
        explicit_enabled = "enabled" in payload
        if "consent" in payload:
            if not isinstance(payload["consent"], bool):
                raise AccountError("consent must be a boolean")
            consent = payload["consent"]
        if "enabled" in payload:
            if not isinstance(payload["enabled"], bool):
                raise AccountError("enabled must be a boolean")
            enabled = payload["enabled"]
        if explicit_enabled and enabled and not consent:
            raise AccountError("consent_required")
        if not consent:
            enabled = False
        self._set_setting(SETTING_CONSENT, "1" if consent else "0")
        self._set_setting(SETTING_ENABLED, "1" if enabled else "0")
        return self.get_settings()

    def account_types(self) -> List[Dict[str, Any]]:
        result = []
        for type_id, spec in self.providers.items():
            result.append(
                {
                    "id": type_id,
                    "label": spec.get("label") or type_id,
                    "risk_notice": RISK_NOTICE,
                    "authorize_url": spec.get("authorize_url") or "",
                    "scopes": spec.get("scopes") or "",
                    "pkce": bool(spec.get("pkce", True)),
                }
            )
        return result

    # -- helpers ---------------------------------------------------------

    @staticmethod
    def _validate_type(type_id: Any) -> str:
        if not isinstance(type_id, str) or type_id not in ACCOUNT_TYPES:
            raise AccountError(f"unsupported account type: {type_id}")
        return type_id

    def _spec(self, type_id: str) -> Dict[str, Any]:
        self._validate_type(type_id)
        return self.providers[type_id]

    @staticmethod
    def _validate_card(card_id: Any) -> str:
        if not isinstance(card_id, str) or not CARD_ID_RE.match(card_id):
            raise AccountError("invalid card id")
        return card_id

    def _get_account_row(self, account_id: str) -> Optional[Dict[str, Any]]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM accounts WHERE id=?", (account_id,)
            ).fetchone()
        return dict(row) if row is not None else None

    def _public_account(self, row: Dict[str, Any]) -> Dict[str, Any]:
        try:
            metadata = json.loads(row.get("metadata_json") or "{}")
        except (TypeError, ValueError):
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        has_refresh = False
        if self.vault is not None and row.get("credential_ref"):
            try:
                blob = self._read_credential(row["credential_ref"])
                has_refresh = bool(blob and blob.get("refresh_token"))
            except Exception:  # noqa: BLE001
                has_refresh = False
        return {
            "id": row["id"],
            "account_type": row["account_type"],
            "label": row["label"] or "",
            "is_default": bool(row.get("is_default")),
            "status": row.get("status") or "active",
            "metadata": metadata,
            "expires_at": metadata.get("expires_at"),
            "has_refresh_token": has_refresh,
            "auto_query": bool(metadata.get("auto_query", True)),
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
        }

    def _credential_ref(self, account_id: str) -> str:
        return f"account/{account_id}"

    def _read_credential(self, ref: str) -> Dict[str, Any]:
        if self.vault is None:
            return {}
        try:
            raw = self.vault.get_secret(ref)
        except Exception:  # noqa: BLE001
            return {}
        if not raw:
            return {}
        if isinstance(raw, dict):
            return raw
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def _write_credential(self, ref: str, blob: Dict[str, Any]) -> None:
        if self.vault is None:
            raise AccountError("vault_unavailable")
        self.vault.set_secret(
            ref, json.dumps(blob, ensure_ascii=False, separators=(",", ":"))
        )

    # -- OAuth login -----------------------------------------------------

    def start_login(self, type_id: Any, label: Optional[Any] = None) -> Dict[str, Any]:
        type_key = self._validate_type(type_id)
        spec = self._spec(type_key)
        if not self.accounts_enabled():
            raise AccountError("accounts_disabled")
        if not self.consent_given():
            raise AccountError("consent_required")
        if label is not None and (not isinstance(label, str) or len(label) > 120):
            raise AccountError("label must be a string up to 120 characters")
        verifier, challenge = _pkce_pair()
        state = secrets.token_urlsafe(24)
        now = self._now()
        self._prune_pending(now)
        self._pending[state] = {
            "type": type_key,
            "verifier": verifier,
            "created_at": now,
            "label": label or "",
        }
        params = {
            "client_id": spec.get("client_id") or "",
            "response_type": "code",
            "redirect_uri": self.redirect_uri,
            "scope": spec.get("scopes") or "",
            "state": state,
        }
        if spec.get("pkce", True):
            params["code_challenge"] = challenge
            params["code_challenge_method"] = "S256"
        extra = spec.get("extra_authorize_params")
        if isinstance(extra, dict):
            for key, value in extra.items():
                if isinstance(key, str) and isinstance(value, str):
                    params[key] = value
        authorize_url = spec["authorize_url"]
        separator = "&" if "?" in authorize_url else "?"
        return {
            "ok": True,
            "type": type_key,
            "login_id": state,
            "state": state,
            "authorize_url": authorize_url + separator + urllib.parse.urlencode(params),
            "redirect_uri": self.redirect_uri,
            "expires_at": now + LOGIN_TTL_S,
            "risk_notice": RISK_NOTICE,
        }

    def _prune_pending(self, now: float) -> None:
        expired = [
            key
            for key, item in self._pending.items()
            if now - float(item.get("created_at") or 0) > LOGIN_TTL_S
        ]
        for key in expired:
            self._pending.pop(key, None)

    def _parse_token_payload(self, body: bytes) -> Dict[str, Any]:
        text = body.decode("utf-8", errors="replace") if isinstance(body, (bytes, bytearray)) else str(body)
        if not text.strip():
            return {}
        try:
            data = json.loads(text)
            return data if isinstance(data, dict) else {}
        except ValueError:
            parsed = urllib.parse.parse_qs(text, keep_blank_values=True)
            return {key: values[0] for key, values in parsed.items() if values}

    def _exchange(self, spec: Dict[str, Any], form: Dict[str, Any]) -> Dict[str, Any]:
        data = urllib.parse.urlencode(form).encode("utf-8")
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "dearsoft-skillswitch/1.0",
        }
        try:
            status, _headers, body = self.transport(
                "POST", spec["token_url"], headers, data, self.timeout
            )
        except AccountError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise AccountError(f"oauth_request_failed: {exc}") from exc
        if int(status) < 200 or int(status) >= 300:
            raise AccountError(f"oauth_http_{int(status)}")
        payload = self._parse_token_payload(body)
        token = payload.get("access_token")
        if not isinstance(token, str) or not token:
            raise AccountError("token_exchange_failed")
        blob: Dict[str, Any] = {
            "access_token": token,
            "token_type": str(payload.get("token_type") or "Bearer"),
        }
        if isinstance(payload.get("refresh_token"), str) and payload.get("refresh_token"):
            blob["refresh_token"] = payload["refresh_token"]
        if isinstance(payload.get("id_token"), str) and payload.get("id_token"):
            blob["id_token"] = payload["id_token"]
        if payload.get("scope"):
            blob["scope"] = str(payload["scope"])
        expires_in = payload.get("expires_in")
        try:
            if expires_in is not None:
                blob["expires_at"] = self._now() + float(expires_in)
        except (TypeError, ValueError):
            pass
        return blob

    def _fetch_profile(self, spec: Dict[str, Any], access_token: str) -> Dict[str, Any]:
        url = spec.get("profile_url")
        if not url:
            return {}
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {access_token}",
            "User-Agent": "dearsoft-skillswitch/1.0",
        }
        try:
            status, _headers, body = self.transport("GET", url, headers, None, self.timeout)
            if int(status) < 200 or int(status) >= 300:
                return {}
            data = self._parse_token_payload(body)
            return data if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def poll_login(self, type_id: Any, payload: Any) -> Dict[str, Any]:
        type_key = self._validate_type(type_id)
        spec = self._spec(type_key)
        if not self.accounts_enabled():
            raise AccountError("accounts_disabled")
        if not self.consent_given():
            raise AccountError("consent_required")
        if not isinstance(payload, dict):
            raise AccountError("request body must be an object")
        state = payload.get("state") or payload.get("login_id")
        if not isinstance(state, str) or not state:
            raise AccountError("state is required")
        if payload.get("error"):
            self._pending.pop(state, None)
            raise AccountError("oauth_error")
        code = payload.get("code")
        if not isinstance(code, str) or not code:
            raise AccountError("code is required")
        now = self._now()
        self._prune_pending(now)
        pending = self._pending.get(state)
        if pending is None or pending.get("type") != type_key:
            raise AccountError("invalid_or_expired_state")
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.redirect_uri,
            "client_id": spec.get("client_id") or "",
        }
        if spec.get("pkce", True):
            form["code_verifier"] = pending["verifier"]
        blob = self._exchange(spec, form)
        profile = self._fetch_profile(spec, blob["access_token"])
        account_id = "acc-" + uuid.uuid4().hex[:12]
        label = self._label_for(spec, type_key, pending.get("label"), profile)
        metadata: Dict[str, Any] = {"auto_query": True}
        if blob.get("expires_at") is not None:
            metadata["expires_at"] = blob["expires_at"]
        if blob.get("scope"):
            metadata["scope"] = blob["scope"]
        if blob.get("token_type"):
            metadata["token_type"] = blob["token_type"]
        for key in ("login", "email", "name", "username", "picture"):
            value = profile.get(key)
            if isinstance(value, str) and value:
                metadata[key] = value[:300]
        credential_ref = self._credential_ref(account_id)
        self._write_credential(credential_ref, blob)
        with self.store._lock:
            existing_default = self.store._conn.execute(
                "SELECT id FROM accounts WHERE account_type=? AND is_default=1 LIMIT 1",
                (type_key,),
            ).fetchone()
            is_default = existing_default is None
            self.store._conn.execute(
                """INSERT INTO accounts
                   (id, account_type, label, credential_ref, metadata_json,
                    is_default, status, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    account_id,
                    type_key,
                    label,
                    credential_ref,
                    json.dumps(metadata, ensure_ascii=False),
                    1 if is_default else 0,
                    "active",
                    now,
                    now,
                ),
            )
            self.store._conn.commit()
        self._pending.pop(state, None)
        row = self._get_account_row(account_id)
        return {"ok": True, "account": self._public_account(row)}

    def _label_for(
        self,
        spec: Dict[str, Any],
        type_key: str,
        requested: Optional[str],
        profile: Dict[str, Any],
    ) -> str:
        if requested:
            return requested.strip()[:120]
        for key in ("login", "username", "email", "name"):
            value = profile.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:120]
        return str(spec.get("label") or type_key)

    # -- CRUD ------------------------------------------------------------

    def list_accounts(self, account_type: Optional[str] = None) -> List[Dict[str, Any]]:
        if account_type not in (None, ""):
            self._validate_type(account_type)
        with self.store._lock:
            if account_type:
                rows = self.store._conn.execute(
                    "SELECT * FROM accounts WHERE account_type=? "
                    "ORDER BY is_default DESC, created_at ASC, id ASC",
                    (account_type,),
                ).fetchall()
            else:
                rows = self.store._conn.execute(
                    "SELECT * FROM accounts ORDER BY account_type ASC, "
                    "is_default DESC, created_at ASC, id ASC"
                ).fetchall()
        return [self._public_account(dict(row)) for row in rows]

    def get_account(self, account_id: Any) -> Dict[str, Any]:
        if not isinstance(account_id, str) or not account_id:
            raise AccountError("invalid account id")
        row = self._get_account_row(account_id)
        if row is None:
            raise KeyError("account_not_found")
        return self._public_account(row)

    def update_account(self, account_id: Any, payload: Any) -> Dict[str, Any]:
        if not isinstance(account_id, str) or not account_id:
            raise AccountError("invalid account id")
        if not isinstance(payload, dict):
            raise AccountError("request body must be an object")
        unknown = set(payload) - {"label", "auto_query", "is_default"}
        if unknown:
            raise AccountError(f"unknown account fields: {', '.join(sorted(unknown))}")
        row = self._get_account_row(account_id)
        if row is None:
            raise KeyError("account_not_found")
        try:
            metadata = json.loads(row.get("metadata_json") or "{}")
        except (TypeError, ValueError):
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        label = row["label"]
        if "label" in payload:
            if not isinstance(payload["label"], str) or len(payload["label"]) > 120:
                raise AccountError("label must be a string up to 120 characters")
            label = payload["label"].strip()
        if "auto_query" in payload:
            if not isinstance(payload["auto_query"], bool):
                raise AccountError("auto_query must be a boolean")
            metadata["auto_query"] = payload["auto_query"]
        now = self._now()
        if payload.get("is_default") is True:
            with self.store._lock:
                self.store._conn.execute(
                    "UPDATE accounts SET is_default=0 WHERE account_type=? AND id!=?",
                    (row["account_type"], account_id),
                )
                self.store._conn.execute(
                    "UPDATE accounts SET label=?, metadata_json=?, is_default=1, updated_at=? WHERE id=?",
                    (label, json.dumps(metadata, ensure_ascii=False), now, account_id),
                )
                self.store._conn.commit()
        else:
            with self.store._lock:
                self.store._conn.execute(
                    "UPDATE accounts SET label=?, metadata_json=?, updated_at=? WHERE id=?",
                    (label, json.dumps(metadata, ensure_ascii=False), now, account_id),
                )
                self.store._conn.commit()
        return self._public_account(self._get_account_row(account_id))

    def set_default(self, account_id: Any) -> Dict[str, Any]:
        if not isinstance(account_id, str) or not account_id:
            raise AccountError("invalid account id")
        row = self._get_account_row(account_id)
        if row is None:
            raise KeyError("account_not_found")
        now = self._now()
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE accounts SET is_default=0 WHERE account_type=? AND id!=?",
                (row["account_type"], account_id),
            )
            self.store._conn.execute(
                "UPDATE accounts SET is_default=1, updated_at=? WHERE id=?",
                (now, account_id),
            )
            self.store._conn.commit()
        return self._public_account(self._get_account_row(account_id))

    def delete_account(self, account_id: Any) -> Dict[str, Any]:
        if not isinstance(account_id, str) or not account_id:
            raise AccountError("invalid account id")
        row = self._get_account_row(account_id)
        if row is None:
            raise KeyError("account_not_found")
        credential_ref = row.get("credential_ref") or self._credential_ref(account_id)
        with self.store._lock:
            self.store._conn.execute(
                "DELETE FROM account_bindings WHERE account_id=?", (account_id,)
            )
            self.store._conn.execute("DELETE FROM accounts WHERE id=?", (account_id,))
            if row.get("is_default"):
                replacement = self.store._conn.execute(
                    "SELECT id FROM accounts WHERE account_type=? "
                    "ORDER BY updated_at DESC, id ASC LIMIT 1",
                    (row["account_type"],),
                ).fetchone()
                if replacement is not None:
                    self.store._conn.execute(
                        "UPDATE accounts SET is_default=1 WHERE id=?",
                        (replacement["id"],),
                    )
            self.store._conn.commit()
        if self.vault is not None:
            try:
                self.vault.delete_secret(credential_ref)
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "id": account_id}

    # -- refresh ---------------------------------------------------------

    def refresh_account(self, account_id: Any) -> Dict[str, Any]:
        if not isinstance(account_id, str) or not account_id:
            raise AccountError("invalid account id")
        row = self._get_account_row(account_id)
        if row is None:
            raise KeyError("account_not_found")
        if not self.accounts_enabled():
            raise AccountError("accounts_disabled")
        if not self.consent_given():
            raise AccountError("consent_required")
        credential_ref = row.get("credential_ref") or self._credential_ref(account_id)
        blob = self._read_credential(credential_ref)
        refresh_token = blob.get("refresh_token")
        if not refresh_token:
            raise AccountError("no_refresh_token")
        spec = self._spec(row["account_type"])
        try:
            new_blob = self._exchange(
                spec,
                {
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": spec.get("client_id") or "",
                },
            )
        except AccountError:
            self._set_status(account_id, "expired")
            raise
        merged = dict(blob)
        merged.update(new_blob)
        if not merged.get("refresh_token"):
            merged["refresh_token"] = refresh_token
        self._write_credential(credential_ref, merged)
        try:
            metadata = json.loads(row.get("metadata_json") or "{}")
        except (TypeError, ValueError):
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        if merged.get("expires_at") is not None:
            metadata["expires_at"] = merged["expires_at"]
        if merged.get("scope"):
            metadata["scope"] = merged["scope"]
        if merged.get("token_type"):
            metadata["token_type"] = merged["token_type"]
        now = self._now()
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE accounts SET metadata_json=?, status='active', updated_at=? WHERE id=?",
                (json.dumps(metadata, ensure_ascii=False), now, account_id),
            )
            self.store._conn.commit()
        return {
            "ok": True,
            "refreshed": True,
            "account": self._public_account(self._get_account_row(account_id)),
        }

    def _set_status(self, account_id: str, status: str) -> None:
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE accounts SET status=?, updated_at=? WHERE id=?",
                (status, self._now(), account_id),
            )
            self.store._conn.commit()

    # -- bindings --------------------------------------------------------

    def bind_card(self, account_id: Any, card_id: Any) -> Dict[str, Any]:
        if not isinstance(account_id, str) or not account_id:
            raise AccountError("invalid account id")
        card_key = self._validate_card(card_id)
        row = self._get_account_row(account_id)
        if row is None:
            raise KeyError("account_not_found")
        with self.store._lock:
            self.store._conn.execute(
                "INSERT OR IGNORE INTO account_bindings (card_id, account_id) VALUES (?,?)",
                (card_key, account_id),
            )
            self.store._conn.commit()
        return {
            "ok": True,
            "account_id": account_id,
            "card_id": card_key,
            "bindings": self.card_bindings(card_key),
        }

    def unbind_card(self, account_id: Any, card_id: Any) -> Dict[str, Any]:
        if not isinstance(account_id, str) or not account_id:
            raise AccountError("invalid account id")
        card_key = self._validate_card(card_id)
        with self.store._lock:
            self.store._conn.execute(
                "DELETE FROM account_bindings WHERE card_id=? AND account_id=?",
                (card_key, account_id),
            )
            self.store._conn.commit()
        return {
            "ok": True,
            "account_id": account_id,
            "card_id": card_key,
            "bindings": self.card_bindings(card_key),
        }

    def card_bindings(self, card_id: Any) -> List[str]:
        card_key = self._validate_card(card_id)
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT account_id FROM account_bindings WHERE card_id=? ORDER BY account_id",
                (card_key,),
            ).fetchall()
        return [row["account_id"] for row in rows]

    def account_bindings(self, account_id: Any) -> List[str]:
        if not isinstance(account_id, str) or not account_id:
            raise AccountError("invalid account id")
        row = self._get_account_row(account_id)
        if row is None:
            raise KeyError("account_not_found")
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT card_id FROM account_bindings WHERE account_id=? ORDER BY card_id",
                (account_id,),
            ).fetchall()
        return [row["card_id"] for row in rows]

    # -- default HTTP transport -----------------------------------------

    @staticmethod
    def _default_transport(
        method: str,
        url: str,
        headers: Dict[str, str],
        data: Optional[bytes],
        timeout: float,
    ) -> Tuple[int, Dict[str, str], bytes]:
        if not (url.startswith("http://") or url.startswith("https://")):
            raise AccountError("invalid_oauth_url")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return (
                    int(response.status),
                    dict(response.headers.items()),
                    response.read(1024 * 1024),
                )
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read(1024 * 1024)
            except Exception:  # noqa: BLE001
                body = b""
            return int(exc.code), dict(exc.headers.items() if exc.headers else {}), body
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise AccountError(f"oauth_request_failed: {exc}") from exc


__all__ = [
    "ACCOUNT_TYPES",
    "ACCOUNT_TYPE_IDS",
    "AccountError",
    "AccountService",
    "RISK_NOTICE",
]
