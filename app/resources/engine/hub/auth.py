"""DearSoft Skills Hub - Profile & Authentication Manager.

Manages account profiles, login sessions, API keys, and RBAC permissions.
Ensures skills can only be executed or fetched by authenticated, logged-in accounts.
"""

from __future__ import annotations
import os
import json
import time
import secrets
import hashlib
from pathlib import Path
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Any

CONFIG_DIR = Path.home() / ".gemini" / "config" / "plugins" / "dearsoft-skills" / "config"
PROFILES_FILE = CONFIG_DIR / "profiles.json"


@dataclass
class AccountProfile:
    id: str
    name: str
    role: str
    api_key: str
    password_hash: str
    allowed_categories: List[str] = field(default_factory=lambda: ["*"])
    user_identity: str = ""
    description: str = ""

    def can_access_category(self, category: str) -> bool:
        if "*" in self.allowed_categories:
            return True
        return category.lower() in [c.lower() for c in self.allowed_categories]

    def to_safe_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "role": self.role,
            "allowed_categories": self.allowed_categories,
            "user_identity": self.user_identity,
            "description": self.description
        }


def hash_secret(secret_str: str) -> str:
    return hashlib.sha256(secret_str.encode("utf-8")).hexdigest()


class AuthManager:
    def __init__(self, profiles_file: Optional[Path] = None):
        self.profiles_file = profiles_file or PROFILES_FILE
        self._profiles: Dict[str, AccountProfile] = {}
        self._api_key_map: Dict[str, AccountProfile] = {}
        self._active_sessions: Dict[str, Dict[str, Any]] = {}
        self.load_or_init_profiles()

    def load_or_init_profiles(self) -> None:
        self.profiles_file.parent.mkdir(parents=True, exist_ok=True)
        if not self.profiles_file.exists():
            self._create_default_profiles()
        else:
            try:
                data = json.loads(self.profiles_file.read_text(encoding="utf-8"))
                for p_dict in data.get("profiles", []):
                    p = AccountProfile(**p_dict)
                    self._profiles[p.id] = p
                    self._api_key_map[p.api_key] = p
            except Exception:
                self._create_default_profiles()

    def _create_default_profiles(self) -> None:
        # Generate stable, secure default keys for the user's profiles
        admin_key = os.environ.get("DEARSOFT_ADMIN_KEY", f"ds_adm_{secrets.token_hex(16)}")
        google_key = os.environ.get("DEARSOFT_GOOGLE_KEY", f"ds_goog_{secrets.token_hex(16)}")
        ecom_key = os.environ.get("DEARSOFT_ECOM_KEY", f"ds_ecom_{secrets.token_hex(16)}")

        profiles = [
            AccountProfile(
                id="dearsoft-admin",
                name="DearSoft Founder Admin",
                role="admin",
                api_key=admin_key,
                password_hash=hash_secret("dearsoft123"),
                allowed_categories=["*"],
                user_identity="Khandaker Readul Islam <founder@dearsoft.com.bd>",
                description="Master admin profile with full access to all 54 skills"
            ),
            AccountProfile(
                id="google-cloud-profile",
                name="Google Cloud & Gemini Developer",
                role="developer",
                api_key=google_key,
                password_hash=hash_secret("google123"),
                allowed_categories=["Code & CI/CD Review", "CUDF & GPU Engineering", "Artifact & Skill Builders", "Desktop & OS Control"],
                user_identity="Google Skills Verified / Agent Platform",
                description="Tied to Google Cloud, Gemini CLI, and GitHub dev workflows"
            ),
            AccountProfile(
                id="dearsoft-ecommerce",
                name="DearSoft E-commerce & SaaS",
                role="store_assistant",
                api_key=ecom_key,
                password_hash=hash_secret("ecom123"),
                allowed_categories=["SEO & Growth", "Product Management", "Productivity & Memory", "General Agent Tools"],
                user_identity="DearSoft Storefront / OpenCart / Panel",
                description="Tied to OpenCart, SEO, product roadmaps, and content generation"
            )
        ]

        self._profiles = {p.id: p for p in profiles}
        self._api_key_map = {p.api_key: p for p in profiles}

        data = {
            "version": "1.0.0",
            "profiles": [asdict(p) for p in profiles]
        }
        self.profiles_file.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def login(self, username_or_id: str, password_or_key: str) -> Optional[Dict[str, Any]]:
        profile = self._profiles.get(username_or_id)
        if not profile:
            # Try finding by name or api_key
            for p in self._profiles.values():
                if p.name.lower() == username_or_id.lower() or p.api_key == password_or_key:
                    profile = p
                    break

        if not profile:
            return None

        # Verify password or api_key
        if profile.password_hash == hash_secret(password_or_key) or profile.api_key == password_or_key:
            token = f"sess_{secrets.token_hex(24)}"
            session_info = {
                "token": token,
                "profile": profile.to_safe_dict(),
                "created_at": time.time(),
                "expires_at": time.time() + 86400 * 7  # 7 days
            }
            self._active_sessions[token] = session_info
            return session_info

        return None

    def authenticate_request(self, auth_header: Optional[str] = None, api_key_param: Optional[str] = None) -> Optional[AccountProfile]:
        # Check Bearer token
        if auth_header:
            token = auth_header.strip()
            if token.lower().startswith("bearer "):
                token = token[7:].strip()

            # Check if it is an active session
            session = self._active_sessions.get(token)
            if session and session["expires_at"] > time.time():
                return self._profiles.get(session["profile"]["id"])

            # Check if token is an API key directly
            if token in self._api_key_map:
                return self._api_key_map[token]

        # Check API key param
        if api_key_param and api_key_param in self._api_key_map:
            return self._api_key_map[api_key_param]

        return None

    def get_profile(self, profile_id: str) -> Optional[AccountProfile]:
        return self._profiles.get(profile_id)

    def list_profiles(self) -> List[Dict[str, Any]]:
        return [p.to_safe_dict() for p in self._profiles.values()]
