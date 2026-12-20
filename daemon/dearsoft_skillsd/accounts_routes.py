"""HTTP dispatch for M4d OAuth account endpoints."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .accounts import AccountError, AccountService

_ACCOUNT_ITEM_RE = re.compile(r"^/api/accounts/([^/]+)/?$")
_ACCOUNT_DEFAULT_RE = re.compile(r"^/api/accounts/([^/]+)/default/?$")
_ACCOUNT_REFRESH_RE = re.compile(r"^/api/accounts/([^/]+)/refresh/?$")
_ACCOUNT_REMOVE_RE = re.compile(r"^/api/accounts/([^/]+)/remove/?$")
_ACCOUNT_BIND_RE = re.compile(r"^/api/accounts/([^/]+)/bind/([^/]+)/?$")
_ACCOUNT_BINDINGS_RE = re.compile(r"^/api/accounts/([^/]+)/bindings/?$")
_ACCOUNT_LOGIN_START_RE = re.compile(r"^/api/accounts/([^/]+)/login/start/?$")
_ACCOUNT_LOGIN_POLL_RE = re.compile(r"^/api/accounts/([^/]+)/login/poll/?$")
_SPECIAL = {"settings", "types"}


def _accounts(daemon: Any) -> AccountService:
    service = getattr(daemon, "_account_service", None)
    if service is None:
        service = AccountService(
            daemon.store,
            vault=getattr(daemon, "vault", None),
            clock=getattr(daemon, "_accounts_clock", None),
            transport=getattr(daemon, "_accounts_transport", None),
            providers=getattr(daemon, "_accounts_providers", None),
            redirect_uri=getattr(
                daemon, "_accounts_redirect_uri", "http://127.0.0.1:8765/oauth/callback"
            ),
            timeout=getattr(daemon, "_accounts_timeout", 20.0),
        )
        try:
            daemon._account_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def _error_status(code: str) -> int:
    if code in ("accounts_disabled", "consent_required"):
        return 403
    return 400


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]
    parsed = urlsplit(path)
    query = parse_qs(parsed.query)

    if method == "GET":
        if clean_path == "/api/accounts/settings":
            if handler._auth() is None:
                return True
            handler._send(200, _accounts(daemon).get_settings())
            return True
        if clean_path == "/api/accounts/types":
            if handler._auth() is None:
                return True
            service = _accounts(daemon)
            handler._send(
                200,
                {
                    "types": service.account_types(),
                    "risk_notice": service.get_settings()["risk_notice"],
                },
            )
            return True
        if clean_path == "/api/accounts":
            if handler._auth() is None:
                return True
            service = _accounts(daemon)
            if not service.accounts_enabled():
                handler._send(403, {"error": "accounts_disabled"})
                return True
            account_type = (query.get("type") or [""])[0] or None
            try:
                accounts = service.list_accounts(account_type)
            except AccountError as exc:
                handler._send(400, {"error": str(exc)})
                return True
            handler._send(
                200,
                {
                    "accounts": accounts,
                    "settings": service.get_settings(),
                },
            )
            return True
        match = _ACCOUNT_BINDINGS_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            service = _accounts(daemon)
            if not service.accounts_enabled():
                handler._send(403, {"error": "accounts_disabled"})
                return True
            try:
                handler._send(
                    200,
                    {
                        "account_id": match.group(1),
                        "bindings": service.account_bindings(match.group(1)),
                    },
                )
            except KeyError:
                handler._send(404, {"error": "account_not_found"})
            except AccountError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _ACCOUNT_ITEM_RE.match(clean_path)
        if match and match.group(1) not in _SPECIAL:
            if handler._auth() is None:
                return True
            service = _accounts(daemon)
            if not service.accounts_enabled():
                handler._send(403, {"error": "accounts_disabled"})
                return True
            try:
                handler._send(200, service.get_account(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "account_not_found"})
            except AccountError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "PUT":
        if clean_path == "/api/accounts/settings":
            if handler._auth() is None:
                return True
            try:
                settings = _accounts(daemon).update_settings(handler._body())
                handler._send(200, {"ok": True, **settings})
            except AccountError as exc:
                handler._send(_error_status(str(exc)), {"error": str(exc)})
            return True
        match = _ACCOUNT_ITEM_RE.match(clean_path)
        if match and match.group(1) not in _SPECIAL:
            if handler._auth() is None:
                return True
            service = _accounts(daemon)
            if not service.accounts_enabled():
                handler._send(403, {"error": "accounts_disabled"})
                return True
            try:
                account = service.update_account(match.group(1), handler._body())
                handler._send(200, {"ok": True, "account": account})
            except KeyError:
                handler._send(404, {"error": "account_not_found"})
            except AccountError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "DELETE":
        match = _ACCOUNT_BIND_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            service = _accounts(daemon)
            if not service.accounts_enabled():
                handler._send(403, {"error": "accounts_disabled"})
                return True
            try:
                handler._send(200, service.unbind_card(match.group(1), match.group(2)))
            except KeyError:
                handler._send(404, {"error": "account_not_found"})
            except AccountError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _ACCOUNT_ITEM_RE.match(clean_path)
        if match and match.group(1) not in _SPECIAL:
            if handler._auth() is None:
                return True
            service = _accounts(daemon)
            if not service.accounts_enabled():
                handler._send(403, {"error": "accounts_disabled"})
                return True
            try:
                handler._send(200, service.delete_account(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "account_not_found"})
            except AccountError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "POST":
        match = _ACCOUNT_LOGIN_START_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                if body is None:
                    body = {}
                if not isinstance(body, dict):
                    raise AccountError("request body must be an object")
                result = _accounts(daemon).start_login(
                    match.group(1), label=body.get("label")
                )
                handler._send(200, result)
            except AccountError as exc:
                handler._send(_error_status(str(exc)), {"error": str(exc)})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _ACCOUNT_LOGIN_POLL_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                result = _accounts(daemon).poll_login(
                    match.group(1), handler._body()
                )
                handler._send(200, result)
            except AccountError as exc:
                handler._send(_error_status(str(exc)), {"error": str(exc)})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _ACCOUNT_DEFAULT_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            service = _accounts(daemon)
            if not service.accounts_enabled():
                handler._send(403, {"error": "accounts_disabled"})
                return True
            try:
                account = service.set_default(match.group(1))
                handler._send(200, {"ok": True, "account": account})
            except KeyError:
                handler._send(404, {"error": "account_not_found"})
            except AccountError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _ACCOUNT_REFRESH_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                result = _accounts(daemon).refresh_account(match.group(1))
                handler._send(200, result)
            except KeyError:
                handler._send(404, {"error": "account_not_found"})
            except AccountError as exc:
                handler._send(_error_status(str(exc)), {"error": str(exc)})
            return True
        match = _ACCOUNT_REMOVE_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            service = _accounts(daemon)
            if not service.accounts_enabled():
                handler._send(403, {"error": "accounts_disabled"})
                return True
            try:
                handler._send(200, service.delete_account(match.group(1)))
            except KeyError:
                handler._send(404, {"error": "account_not_found"})
            except AccountError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _ACCOUNT_BIND_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            service = _accounts(daemon)
            if not service.accounts_enabled():
                handler._send(403, {"error": "accounts_disabled"})
                return True
            try:
                handler._send(200, service.bind_card(match.group(1), match.group(2)))
            except KeyError:
                handler._send(404, {"error": "account_not_found"})
            except AccountError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    return False


__all__ = ["handle"]
