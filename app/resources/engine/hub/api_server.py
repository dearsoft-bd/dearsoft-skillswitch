"""DearSoft Skills REST API Server with Profile Authentication & RBAC.

Lightweight, zero-dependency, multithreaded HTTP REST API microservice.
Protects skill execution and retrieval behind authenticated profile logins and API keys.
"""

from __future__ import annotations
import json
import threading
import urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from typing import Optional
from .core import SkillsHub
from .auth import AuthManager, AccountProfile


# Built on first use. Importing this module must stay free of skill scanning:
# every CLI/MCP start imports it, and scanning ~2,000 SKILL.md files at import
# time added several seconds to each process start.
_hub: Optional[SkillsHub] = None
_auth: Optional[AuthManager] = None
_init_lock = threading.Lock()


def _get_hub() -> SkillsHub:
    global _hub
    if _hub is None:
        with _init_lock:
            if _hub is None:
                _hub = SkillsHub()
    return _hub


def _get_auth() -> AuthManager:
    global _auth
    if _auth is None:
        with _init_lock:
            if _auth is None:
                _auth = AuthManager()
    return _auth


class SkillsAPIHandler(BaseHTTPRequestHandler):

    def _send_json(self, status: int, data: dict | list, profile: Optional[AccountProfile] = None) -> None:
        payload = json.dumps(data, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-API-Key")
        if profile:
            self.send_header("X-DearSoft-Profile", profile.id)
            self.send_header("X-DearSoft-Role", profile.role)
        self.end_headers()
        self.wfile.write(payload)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-API-Key")
        self.end_headers()

    def _get_auth_profile(self, query: dict) -> Optional[AccountProfile]:
        auth_header = self.headers.get("Authorization") or self.headers.get("X-API-Key")
        api_key_param = query.get("api_key", query.get("token", [None]))[0]
        return _get_auth().authenticate_request(auth_header=auth_header, api_key_param=api_key_param)

    def do_GET(self) -> None:
        parsed_url = urllib.parse.urlparse(self.path)
        path = parsed_url.path.rstrip("/")
        query = urllib.parse.parse_qs(parsed_url.query)

        # Public Health & Profile list endpoints
        if path in ("", "/health"):
            self._send_json(200, {
                "status": "ok",
                "service": "DearSoft Skills API Hub",
                "version": "1.0.0",
                "total_skills": len(_get_hub().list_skills()),
                "auth_required": True,
                "login_url": "/api/auth/login"
            })
            return

        if path == "/api/auth/profiles":
            self._send_json(200, {
                "profiles": _get_auth().list_profiles(),
                "notice": "Authenticate via POST /api/auth/login or send Authorization: Bearer <API_KEY>"
            })
            return

        # Protected Endpoints below require valid login
        profile = self._get_auth_profile(query)
        if not profile:
            self._send_json(401, {
                "error": "Authentication required. Please login with your profile credentials or provide a valid API key.",
                "login_endpoint": "/api/auth/login",
                "auth_methods": [
                    "Header: Authorization: Bearer <token_or_api_key>",
                    "Header: X-API-Key: <api_key>",
                    "Query param: ?api_key=<api_key>"
                ]
            })
            return

        if path == "/api/categories":
            categories = _get_hub().categories()
            # Filter categories by profile permissions
            allowed_cats = [c for c in categories if profile.can_access_category(c)]
            self._send_json(200, {"categories": allowed_cats, "profile": profile.to_safe_dict()}, profile=profile)
            return

        if path == "/api/skills":
            cat = query.get("category", [None])[0]
            search_q = query.get("q", [None])[0]
            if search_q:
                skills = _get_hub().search(search_q)
            else:
                skills = _get_hub().list_skills(category=cat)

            # Filter skills by profile access
            accessible_skills = [
                s for s in skills if profile.can_access_category(s.category)
            ]

            res = [
                {
                    "name": s.name,
                    "description": s.description,
                    "category": s.category,
                    "has_scripts": len(s.scripts) > 0,
                    "has_references": len(s.references) > 0
                }
                for s in accessible_skills
            ]
            self._send_json(200, {
                "skills": res,
                "count": len(res),
                "profile": profile.id
            }, profile=profile)
            return

        if path.startswith("/api/skills/"):
            parts = path.split("/")[3:]
            skill_name = parts[0]
            skill = _get_hub().get_skill(skill_name)
            if not skill:
                self._send_json(404, {"error": f"Skill '{skill_name}' not found."})
                return

            # Check profile permission for this specific skill category
            if not profile.can_access_category(skill.category):
                self._send_json(403, {
                    "error": f"Access denied. Profile '{profile.id}' is not authorized to use skill '{skill.name}' in category '{skill.category}'.",
                    "allowed_categories": profile.allowed_categories
                }, profile=profile)
                return

            # Prompt formatting endpoint
            if len(parts) > 1 and parts[1] == "prompt":
                target_llm = query.get("target_llm", ["plain"])[0]
                prompt_data = skill.to_system_prompt(target_llm=target_llm)
                self._send_json(200, {
                    "skill": skill.name,
                    "category": skill.category,
                    "target_llm": target_llm,
                    "prompt": prompt_data,
                    "authorized_by": profile.id
                }, profile=profile)
                return

            self._send_json(200, skill.to_dict(), profile=profile)
            return

        self._send_json(404, {"error": "Endpoint not found."})

    def do_POST(self) -> None:
        parsed_url = urllib.parse.urlparse(self.path)
        path = parsed_url.path.rstrip("/")
        query = urllib.parse.parse_qs(parsed_url.query)

        content_len = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_len) if content_len > 0 else b"{}"
        try:
            req_data = json.loads(body.decode("utf-8"))
        except Exception:
            self._send_json(400, {"error": "Invalid JSON body."})
            return

        # 1. Login Endpoint
        if path == "/api/auth/login":
            username = req_data.get("username", req_data.get("profile", req_data.get("id", "")))
            password = req_data.get("password", req_data.get("api_key", ""))
            session = _get_auth().login(username, password)
            if not session:
                self._send_json(401, {"error": "Invalid credentials or API key."})
                return

            self._send_json(200, {
                "message": "Login successful. Use this token in Authorization: Bearer <token>",
                "token": session["token"],
                "expires_at": session["expires_at"],
                "profile": session["profile"]
            })
            return

        # Protected POST endpoints require authentication
        profile = self._get_auth_profile(query)
        if not profile:
            self._send_json(401, {
                "error": "Authentication required. Please login with your profile credentials or provide a valid API key.",
                "login_endpoint": "/api/auth/login"
            })
            return

        if path == "/api/skills/inject":
            skill_names = req_data.get("skills", [])
            target_llm = req_data.get("target_llm", "plain")
            prompts = []
            denied_skills = []

            for name in skill_names:
                sk = _get_hub().get_skill(name)
                if sk:
                    if profile.can_access_category(sk.category):
                        prompts.append(sk.to_system_prompt(target_llm=target_llm))
                    else:
                        denied_skills.append(name)

            if denied_skills:
                self._send_json(403, {
                    "error": f"Profile '{profile.id}' is not authorized to inject skills: {denied_skills}",
                    "allowed_categories": profile.allowed_categories
                }, profile=profile)
                return

            messages = req_data.get("messages", [])
            if target_llm.lower() == "openai":
                messages = prompts + messages

            self._send_json(200, {
                "injected_skills": skill_names,
                "target_llm": target_llm,
                "prompts": prompts,
                "messages": messages,
                "authorized_by": profile.id
            }, profile=profile)
            return

        if path.startswith("/api/skills/") and path.endswith("/render"):
            parts = path.split("/")[3:]
            skill_name = parts[0]
            skill = _get_hub().get_skill(skill_name)
            if not skill:
                self._send_json(404, {"error": f"Skill '{skill_name}' not found."})
                return

            if not profile.can_access_category(skill.category):
                self._send_json(403, {
                    "error": f"Access denied. Profile '{profile.id}' cannot render skill in category '{skill.category}'."
                }, profile=profile)
                return

            vars_data = req_data.get("variables", {})
            target_llm = req_data.get("target_llm", "plain")
            rendered = skill.to_system_prompt(target_llm=target_llm, variables=vars_data)
            self._send_json(200, {
                "skill": skill.name,
                "target_llm": target_llm,
                "rendered": rendered,
                "authorized_by": profile.id
            }, profile=profile)
            return

        self._send_json(404, {"error": "Endpoint not found."})


def run_api_server(port: int = 8765, host: str = "127.0.0.1") -> None:
    server_address = (host, port)
    httpd = ThreadingHTTPServer(server_address, SkillsAPIHandler)
    print(f"DearSoft Skills Hub API running at http://{host}:{port}/")
    print(f"Authentication active: Access requires profile login or API key.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
        httpd.server_close()
