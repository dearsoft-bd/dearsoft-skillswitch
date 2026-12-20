"""HTTP dispatch for M1a app provider-card and switching endpoints.

Handlers follow the same convention as ``m0_routes``: GET authenticates
internally via ``handler._auth()``; PUT/POST/DELETE are already authenticated
by ``app.py`` before dispatch.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .app_providers import AppProviderStore
from .app_registry import APP_IDS, APP_SPECS
from .app_switching import AppSwitchService
from .claude_import import ClaudeImportService
from .claude_prefs import ClaudePreferencesService
from .config_engine import IntentJournal
from .icons import CustomIconStore
from .presets import (  # noqa: F401
    attach_preset_snapshot,
    build_card_payload,
    find_preset,
    query_presets,
)
from .provider_speedtest import EndpointSpeedTester
from .provider_testing import ProviderTester
from .universal import UNIVERSAL_PRESETS, UniversalProviderStore
from .writers import (
    ExternalChangeError,
    NeedsRoutingError,
    ParseError,
    UnsupportedAppError,
    WriterError,
)

_CARDS_RE = re.compile(r"^/api/apps/([a-z0-9-]+)/providers/?$")
_CARD_ACTION_RE = re.compile(r"^/api/apps/([a-z0-9-]+)/providers/([^/]+)/(switch|editor-view)/?$")
_CARD_RE = re.compile(r"^/api/apps/([a-z0-9-]+)/providers/([^/]+)/?$")
_OFFICIAL_RE = re.compile(r"^/api/apps/([a-z0-9-]+)/switch-official/?$")
_STATUS_RE = re.compile(r"^/api/apps/([a-z0-9-]+)/status/?$")
_CLAUDE_PREFS_RE = re.compile(r"^/api/apps/claude/preferences/?$")
_PRESET_LIST_RE = re.compile(r"^/api/presets/?$")
_PRESET_DETAIL_RE = re.compile(r"^/api/presets/([^/]+)/?$")
_FROM_PRESET_RE = re.compile(r"^/api/apps/([a-z0-9-]+)/providers/from-preset/?$")
_CARDS_REORDER_RE = re.compile(r"^/api/apps/([a-z0-9-]+)/providers/reorder/?$")
_CARD_DUPLICATE_RE = re.compile(r"^/api/apps/([a-z0-9-]+)/providers/([^/]+)/duplicate/?$")
_CARD_SPEEDTEST_RE = re.compile(r"^/api/apps/([a-z0-9-]+)/providers/([^/]+)/speedtest/?$")
_CARD_TEST_RE = re.compile(r"^/api/apps/([a-z0-9-]+)/providers/([^/]+)/test/?$")
_CARD_FETCH_MODELS_RE = re.compile(
    r"^/api/apps/([a-z0-9-]+)/providers/([^/]+)/fetch-models/?$"
)
_ICONS_RE = re.compile(r"^/api/icons/?$")
_ICON_RE = re.compile(r"^/api/icons/([^/]+)/?$")
_UNIVERSAL_RE = re.compile(r"^/api/universal-providers/?$")
_UNIVERSAL_ID_RE = re.compile(r"^/api/universal-providers/([^/]+)/?$")
_UNIVERSAL_SYNC_RE = re.compile(r"^/api/universal-providers/([^/]+)/sync/?$")
_UNIVERSAL_DUP_RE = re.compile(r"^/api/universal-providers/([^/]+)/duplicate/?$")
_IMPORT_FROM_CLAUDE_RE = re.compile(
    r"^/api/apps/claude-desktop/import-from-claude/?$"
)
_TRAY_PROVIDERS_RE = re.compile(r"^/api/tray/providers/?$")


def _cards(daemon: Any) -> AppProviderStore:
    cards = getattr(daemon, "_app_providers", None)
    if cards is None:
        cards = AppProviderStore(daemon.store, vault=getattr(daemon, "vault", None))
        try:
            daemon._app_providers = cards
        except Exception:  # noqa: BLE001
            pass
    return cards


def _switcher(daemon: Any) -> AppSwitchService:
    service = getattr(daemon, "_app_switch_service", None)
    if service is None:
        db_dir = Path(daemon.store.db_path).parent
        backup_root = getattr(daemon, "backup_root", None) or (db_dir / "backups")
        service = AppSwitchService(
            daemon.store,
            vault=getattr(daemon, "vault", None),
            backup_root=Path(backup_root),
            journal=IntentJournal(db_dir),
            home=getattr(daemon, "home", None),
            platform=getattr(daemon, "platform", None),
            env=getattr(daemon, "env", None),
        )
        try:
            daemon._app_switch_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def _universal_store(daemon: Any) -> UniversalProviderStore:
    service = getattr(daemon, "_universal_providers", None)
    if service is None:
        service = UniversalProviderStore(
            daemon.store,
            vault=getattr(daemon, "vault", None),
            cards=_cards(daemon),
        )
        try:
            daemon._universal_providers = service
        except Exception:  # noqa: BLE001
            pass
    return service


def _icon_store(daemon: Any) -> CustomIconStore:
    store = getattr(daemon, "_custom_icons", None)
    if store is None:
        store = CustomIconStore(daemon.store)
        try:
            daemon._custom_icons = store
        except Exception:  # noqa: BLE001
            pass
    return store


def _claude_prefs(daemon: Any) -> ClaudePreferencesService:
    service = getattr(daemon, "_claude_prefs_service", None)
    if service is None:
        db_dir = Path(daemon.store.db_path).parent
        backup_root = getattr(daemon, "backup_root", None) or (db_dir / "backups")
        service = ClaudePreferencesService(
            daemon.store,
            backup_root=Path(backup_root),
            journal=IntentJournal(db_dir),
            home=getattr(daemon, "home", None),
            platform=getattr(daemon, "platform", None),
            env=getattr(daemon, "env", None),
        )
        try:
            daemon._claude_prefs_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def _speed_tester(daemon: Any) -> EndpointSpeedTester:
    tester = getattr(daemon, "_speed_tester", None)
    if tester is not None:
        return tester
    tester = EndpointSpeedTester(_cards(daemon))
    try:
        daemon._speed_tester = tester
    except Exception:  # noqa: BLE001
        pass
    return tester


def _provider_tester(daemon: Any) -> ProviderTester:
    tester = getattr(daemon, "_provider_tester", None)
    if tester is not None:
        return tester
    tester = ProviderTester(_cards(daemon))
    try:
        daemon._provider_tester = tester
    except Exception:  # noqa: BLE001
        pass
    return tester


def _switch_error(handler: Any, exc: Exception) -> None:
    if isinstance(exc, KeyError):
        handler._send(404, {"error": "card_not_found"})
    elif isinstance(exc, NeedsRoutingError):
        handler._send(409, {"error": "needs_routing", "detail": str(exc)})
    elif isinstance(exc, ExternalChangeError):
        handler._send(409, {"error": "external_change", "detail": str(exc)})
    elif isinstance(exc, UnsupportedAppError):
        handler._send(400, {"error": "unsupported_app", "detail": str(exc)})
    elif isinstance(exc, (ParseError, WriterError)):
        handler._send(400, {"error": str(exc)})
    elif isinstance(exc, ValueError):
        handler._send(400, {"error": str(exc)})
    elif isinstance(exc, TypeError):
        handler._send(400, {"error": str(exc)})
    else:
        handler._send(500, {"error": "internal_error"})


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]

    from .m2_routes import handle as handle_m2

    if handle_m2(daemon, handler, method, path):
        return True

    if method == "GET":
        if _TRAY_PROVIDERS_RE.match(clean_path):
            if handler._auth() is None:
                return True
            cards_store = _cards(daemon)
            apps_payload = []
            for app_id in APP_IDS:
                state = cards_store.get_state(app_id)
                cards = [
                    {
                        "id": card["id"],
                        "name": card["name"],
                        "kind": card["kind"],
                        "category": card["category"],
                        "enabled": card["enabled"],
                    }
                    for card in cards_store.list_cards(app_id)
                ]
                apps_payload.append(
                    {
                        "id": app_id,
                        "label": APP_SPECS[app_id].label,
                        "active_card_id": state.get("active_card_id"),
                        "mode": state.get("mode"),
                        "cards": cards,
                    }
                )
            handler._send(
                200,
                {
                    "apps": apps_payload,
                    "active_count": sum(
                        1 for item in apps_payload if item.get("active_card_id")
                    ),
                },
            )
            return True
        if _IMPORT_FROM_CLAUDE_RE.match(clean_path):
            if handler._auth() is None:
                return True
            handler._send(200, ClaudeImportService(_cards(daemon)).preview())
            return True
        if _UNIVERSAL_RE.match(clean_path):
            if handler._auth() is None:
                return True
            handler._send(
                200,
                {
                    "universal_providers": _universal_store(daemon).list_providers(),
                    "presets": UNIVERSAL_PRESETS,
                },
            )
            return True
        match = _UNIVERSAL_ID_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            provider = _universal_store(daemon).get_provider(unquote(match.group(1)))
            if provider is None:
                handler._send(404, {"error": "universal_not_found"})
            else:
                handler._send(200, {"universal_provider": provider})
            return True
        if _ICONS_RE.match(clean_path):
            if handler._auth() is None:
                return True
            handler._send(200, _icon_store(daemon).list_payload())
            return True
        match = _ICON_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            icon = _icon_store(daemon).get_icon(
                unquote(match.group(1)), include_data=True
            )
            if icon is None:
                handler._send(404, {"error": "icon_not_found"})
            else:
                handler._send(200, {"icon": icon})
            return True
        if _PRESET_LIST_RE.match(clean_path):
            if handler._auth() is None:
                return True
            params = parse_qs(urlparse(path).query)
            app_id = (params.get("app") or [""])[0].strip()
            if not app_id:
                handler._send(400, {"error": "app_required"})
                return True
            query = (params.get("query") or [""])[0]
            category = (params.get("category") or ["all"])[0] or "all"
            try:
                payload = query_presets(app_id, query=query, category=category)
                handler._send(200, payload)
            except KeyError:
                handler._send(404, {"error": "app_not_found"})
            except ValueError:
                handler._send(400, {"error": "invalid_category"})
            return True
        match = _PRESET_DETAIL_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                handler._send(200, {"preset": find_preset(unquote(match.group(1))).to_public()})
            except KeyError:
                handler._send(404, {"error": "preset_not_found"})
            return True
        if _CLAUDE_PREFS_RE.match(clean_path):
            if handler._auth() is None:
                return True
            handler._send(200, _claude_prefs(daemon).get_state())
            return True
        match = _STATUS_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            try:
                handler._send(200, _switcher(daemon).status(unquote(match.group(1))))
            except KeyError:
                handler._send(404, {"error": "app_not_found"})
            except (ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _CARDS_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            app_id = unquote(match.group(1))
            try:
                params = parse_qs(urlparse(path).query)
                query = (params.get("query") or [None])[0]
                category = (params.get("category") or [None])[0]
                enabled_raw = (params.get("enabled") or [None])[0]
                enabled = None
                if enabled_raw not in (None, ""):
                    if enabled_raw.lower() in ("1", "true", "yes"):
                        enabled = True
                    elif enabled_raw.lower() in ("0", "false", "no"):
                        enabled = False
                    else:
                        handler._send(400, {"error": "invalid_enabled_filter"})
                        return True
                cards = _cards(daemon).list_cards(
                    app_id, query=query, category=category, enabled=enabled
                )
                handler._send(200, {"app_id": app_id, "cards": cards, "count": len(cards)})
            except KeyError:
                handler._send(404, {"error": "app_not_found"})
            except (ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _CARD_ACTION_RE.match(clean_path)
        if match:
            app_id = unquote(match.group(1))
            card_id = unquote(match.group(2))
            action = match.group(3)
            if action == "editor-view":
                if handler._auth() is None:
                    return True
                try:
                    view = _switcher(daemon).editor_view(app_id, card_id)
                    handler._send(200, view)
                except KeyError:
                    handler._send(404, {"error": "card_not_found"})
                except Exception as exc:  # noqa: BLE001
                    _switch_error(handler, exc)
                return True
            return False
        match = _CARD_RE.match(clean_path)
        if match:
            if handler._auth() is None:
                return True
            app_id = unquote(match.group(1))
            card_id = unquote(match.group(2))
            card = _cards(daemon).get_card(card_id)
            if card is None or card["app_id"] != app_id:
                handler._send(404, {"error": "card_not_found"})
            else:
                handler._send(200, {"card": card})
            return True
        return False

    if method == "PUT":
        match = _UNIVERSAL_ID_RE.match(clean_path)
        if match:
            universal_id = unquote(match.group(1))
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                data = dict(body)
                sync_requested = data.pop("sync", False)
                if not isinstance(sync_requested, bool):
                    raise ValueError("sync must be a boolean")
                provider = _universal_store(daemon).update_provider(universal_id, data)
                sync_result = (
                    _universal_store(daemon).sync(universal_id)
                    if sync_requested
                    else None
                )
                handler._send(
                    200,
                    {
                        "ok": True,
                        "universal_provider": provider,
                        "sync": sync_result,
                    },
                )
            except KeyError:
                handler._send(404, {"error": "universal_not_found"})
            except (ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _ICON_RE.match(clean_path)
        if match:
            icon_id = unquote(match.group(1))
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                icon = _icon_store(daemon).rename_icon(icon_id, body.get("name"))
                handler._send(200, {"ok": True, "icon": icon})
            except KeyError:
                handler._send(404, {"error": "icon_not_found"})
            except (ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if _CLAUDE_PREFS_RE.match(clean_path):
            try:
                reduced = _claude_prefs(daemon).update(handler._body())
                handler._send(200, reduced)
            except Exception as exc:  # noqa: BLE001
                _switch_error(handler, exc)
            return True
        match = _CARD_RE.match(clean_path)
        if match:
            app_id = unquote(match.group(1))
            card_id = unquote(match.group(2))
            try:
                card = _cards(daemon).get_card(card_id)
                if card is None or card["app_id"] != app_id:
                    handler._send(404, {"error": "card_not_found"})
                    return True
                updated = _cards(daemon).update_card(card_id, handler._body())
                handler._send(200, {"ok": True, "card": updated})
            except KeyError:
                handler._send(404, {"error": "card_not_found"})
            except (ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "POST":
        if _IMPORT_FROM_CLAUDE_RE.match(clean_path):
            try:
                handler._send(200, ClaudeImportService(_cards(daemon)).apply())
            except (KeyError, ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _UNIVERSAL_SYNC_RE.match(clean_path)
        if match:
            universal_id = unquote(match.group(1))
            try:
                handler._send(200, _universal_store(daemon).sync(universal_id))
            except KeyError:
                handler._send(404, {"error": "universal_not_found"})
            except (ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _UNIVERSAL_DUP_RE.match(clean_path)
        if match:
            universal_id = unquote(match.group(1))
            try:
                body = handler._body()
                if body is None:
                    body = {}
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                sync_requested = body.get("sync", False)
                if not isinstance(sync_requested, bool):
                    raise ValueError("sync must be a boolean")
                duplicate = _universal_store(daemon).duplicate_provider(
                    universal_id, new_name=body.get("name")
                )
                sync_result = (
                    _universal_store(daemon).sync(duplicate["id"])
                    if sync_requested
                    else None
                )
                handler._send(
                    200,
                    {
                        "ok": True,
                        "universal_provider": duplicate,
                        "sync": sync_result,
                    },
                )
            except KeyError:
                handler._send(404, {"error": "universal_not_found"})
            except (ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if _UNIVERSAL_RE.match(clean_path):
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                data = dict(body)
                sync_requested = data.pop("sync", True)
                if not isinstance(sync_requested, bool):
                    raise ValueError("sync must be a boolean")
                provider = _universal_store(daemon).create_provider(data)
                sync_result = (
                    _universal_store(daemon).sync(provider["id"])
                    if sync_requested
                    else None
                )
                handler._send(
                    200,
                    {
                        "ok": True,
                        "universal_provider": provider,
                        "sync": sync_result,
                    },
                )
            except (ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if _ICONS_RE.match(clean_path):
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                data = body.get("data")
                if data is None:
                    data = body.get("data_url")
                if data is None:
                    data = body.get("image")
                icon = _icon_store(daemon).create_icon(body.get("name"), data)
                handler._send(200, {"ok": True, "icon": icon})
            except (ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _FROM_PRESET_RE.match(clean_path)
        if match:
            app_id = unquote(match.group(1))
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                preset_id = body.get("preset_id")
                if not isinstance(preset_id, str) or not preset_id:
                    raise ValueError("preset_id is required")
                overrides = body.get("overrides")
                if overrides is not None and not isinstance(overrides, dict):
                    raise ValueError("overrides must be an object")
                override_payload = dict(overrides) if overrides else {}
                if "name" in body and "name" not in override_payload and body["name"] not in (None, ""):
                    override_payload["name"] = body["name"]
                payload = build_card_payload(
                    app_id,
                    preset_id,
                    api_key=body.get("api_key"),
                    overrides=override_payload or None,
                )
                card = _cards(daemon).create_card(app_id, payload)
                handler._send(200, {"ok": True, "card": card})
            except KeyError as exc:
                code = "preset_not_found" if exc.args and exc.args[0] == "preset_not_found" else "app_not_found"
                handler._send(404, {"error": code})
            except (ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _CARDS_REORDER_RE.match(clean_path)
        if match:
            app_id = unquote(match.group(1))
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                order = body.get("order")
                if order is None:
                    order = body.get("ids")
                if order is None and isinstance(body.get("cards"), list):
                    order = [
                        item.get("id") if isinstance(item, dict) else item
                        for item in body["cards"]
                    ]
                cards = _cards(daemon).reorder_cards(app_id, order)
                handler._send(200, {"ok": True, "app_id": app_id, "cards": cards})
            except KeyError:
                handler._send(404, {"error": "app_not_found"})
            except (ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _CARDS_RE.match(clean_path)
        if match:
            app_id = unquote(match.group(1))
            try:
                body = attach_preset_snapshot(app_id, handler._body())
                card = _cards(daemon).create_card(app_id, body)
                handler._send(200, {"ok": True, "card": card})
            except KeyError as exc:
                if exc.args and exc.args[0] == "preset_not_found":
                    handler._send(400, {"error": "preset_not_found"})
                else:
                    handler._send(404, {"error": "app_not_found"})
            except (ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _CARD_DUPLICATE_RE.match(clean_path)
        if match:
            app_id = unquote(match.group(1))
            card_id = unquote(match.group(2))
            try:
                card = _cards(daemon).get_card(card_id)
                if card is None or card["app_id"] != app_id:
                    handler._send(404, {"error": "card_not_found"})
                    return True
                body = handler._body()
                if body is None:
                    body = {}
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                new_card = _cards(daemon).duplicate_card(card_id, new_name=body.get("name"))
                handler._send(200, {"ok": True, "card": new_card})
            except KeyError:
                handler._send(404, {"error": "card_not_found"})
            except (ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _CARD_SPEEDTEST_RE.match(clean_path)
        if match:
            app_id = unquote(match.group(1))
            card_id = unquote(match.group(2))
            try:
                card = _cards(daemon).get_card(card_id)
                if card is None or card["app_id"] != app_id:
                    handler._send(404, {"error": "card_not_found"})
                    return True
                body = handler._body()
                if body is None:
                    body = {}
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                urls = None
                if "urls" in body:
                    urls = body["urls"]
                elif "endpoints" in body:
                    urls = body["endpoints"]
                result = _speed_tester(daemon).test_card_endpoints(
                    app_id, card_id, urls=urls, timeout_ms=body.get("timeout_ms")
                )
                handler._send(200, result)
            except KeyError:
                handler._send(404, {"error": "card_not_found"})
            except (ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _CARD_TEST_RE.match(clean_path)
        if match:
            app_id = unquote(match.group(1))
            card_id = unquote(match.group(2))
            try:
                card = _cards(daemon).get_card(card_id)
                if card is None or card["app_id"] != app_id:
                    handler._send(404, {"error": "card_not_found"})
                    return True
                body = handler._body()
                if body is None:
                    body = {}
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                result = _provider_tester(daemon).test_card(
                    app_id,
                    card_id,
                    mode=body.get("mode", "connectivity"),
                    model=body.get("model"),
                    stream=body.get("stream", False),
                    prompt=body.get("prompt"),
                    timeout_ms=body.get("timeout_ms"),
                )
                handler._send(200, result)
            except KeyError:
                handler._send(404, {"error": "card_not_found"})
            except (ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _CARD_FETCH_MODELS_RE.match(clean_path)
        if match:
            app_id = unquote(match.group(1))
            card_id = unquote(match.group(2))
            try:
                card = _cards(daemon).get_card(card_id)
                if card is None or card["app_id"] != app_id:
                    handler._send(404, {"error": "card_not_found"})
                    return True
                body = handler._body()
                if body is None:
                    body = {}
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                result = _provider_tester(daemon).test_card(
                    app_id,
                    card_id,
                    mode="models",
                    timeout_ms=body.get("timeout_ms"),
                )
                handler._send(200, result)
            except KeyError:
                handler._send(404, {"error": "card_not_found"})
            except (ValueError, TypeError) as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _CARD_ACTION_RE.match(clean_path)
        if match:
            app_id = unquote(match.group(1))
            card_id = unquote(match.group(2))
            if match.group(3) != "switch":
                return False
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                result = _switcher(daemon).switch(
                    app_id,
                    card_id,
                    expected_fingerprints=body.get("expected_fingerprints"),
                    dry_run=bool(body.get("dry_run", False)),
                )
                handler._send(200, result)
            except Exception as exc:  # noqa: BLE001
                _switch_error(handler, exc)
            return True
        match = _OFFICIAL_RE.match(clean_path)
        if match:
            app_id = unquote(match.group(1))
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                result = _switcher(daemon).switch_official(
                    app_id,
                    expected_fingerprints=body.get("expected_fingerprints"),
                    dry_run=bool(body.get("dry_run", False)),
                )
                handler._send(200, result)
            except Exception as exc:  # noqa: BLE001
                _switch_error(handler, exc)
            return True
        return False

    if method == "DELETE":
        match = _UNIVERSAL_ID_RE.match(clean_path)
        if match:
            universal_id = unquote(match.group(1))
            try:
                handler._send(200, _universal_store(daemon).delete_provider(universal_id))
            except KeyError:
                handler._send(404, {"error": "universal_not_found"})
            return True
        match = _ICON_RE.match(clean_path)
        if match:
            icon_id = unquote(match.group(1))
            store = _icon_store(daemon)
            usage_count = store.count_usage(icon_id)
            if not store.delete_icon(icon_id):
                handler._send(404, {"error": "icon_not_found"})
            else:
                handler._send(
                    200, {"ok": True, "id": icon_id, "usage_count": usage_count}
                )
            return True
        match = _CARD_RE.match(clean_path)
        if match:
            app_id = unquote(match.group(1))
            card_id = unquote(match.group(2))
            try:
                card = _cards(daemon).get_card(card_id)
                if card is None or card["app_id"] != app_id:
                    handler._send(404, {"error": "card_not_found"})
                    return True
                _cards(daemon).delete_card(card_id)
                handler._send(200, {"ok": True, "id": card_id})
            except KeyError:
                handler._send(404, {"error": "card_not_found"})
            except ValueError as exc:
                if str(exc) == "active_provider_cannot_be_deleted":
                    handler._send(409, {"error": str(exc)})
                else:
                    handler._send(400, {"error": str(exc)})
            return True
        return False

    return False
