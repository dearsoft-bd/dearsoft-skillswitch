"""HTTP dispatch for M4b pricing endpoints."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from .pricing import PricingService

_PRICING_ITEM_RE = re.compile(r"^/api/pricing/([^/]+)/?$")
_SPECIAL = {"import-models-dev", "exchange-rates", "backfill"}


def _pricing(daemon: Any) -> PricingService:
    service = getattr(daemon, "_pricing_service", None)
    if service is None:
        service = PricingService(
            daemon.store,
            clock=getattr(daemon, "_pricing_clock", None),
            fetcher=getattr(daemon, "_pricing_fetcher", None),
        )
        try:
            daemon._pricing_service = service
        except Exception:  # noqa: BLE001
            pass
    return service


def handle(daemon: Any, handler: Any, method: str, path: str) -> bool:
    clean_path = path.split("?", 1)[0]
    parsed = urlsplit(path)
    query = parse_qs(parsed.query)

    if method == "GET":
        if clean_path == "/api/pricing":
            if handler._auth() is None:
                return True
            search = (query.get("query") or [""])[0]
            service = _pricing(daemon)
            handler._send(
                200,
                {
                    "pricing": service.list_pricing(search),
                    "exchange_rates": service.get_exchange_rates(),
                },
            )
            return True
        if clean_path == "/api/pricing/exchange-rates":
            if handler._auth() is None:
                return True
            handler._send(200, {"rates": _pricing(daemon).get_exchange_rates()})
            return True
        match = _PRICING_ITEM_RE.match(clean_path)
        if match and match.group(1) not in _SPECIAL:
            if handler._auth() is None:
                return True
            model_id = unquote(match.group(1))
            try:
                row = _pricing(daemon).get_pricing(model_id)
            except KeyError:
                handler._send(404, {"error": "pricing_not_found"})
                return True
            handler._send(200, {"pricing": row})
            return True
        return False

    if method == "POST":
        if clean_path == "/api/pricing":
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                if body is None:
                    body = {}
                result = _pricing(daemon).upsert_pricing(body)
                handler._send(200, {"ok": True, **result})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        if clean_path == "/api/pricing/import-models-dev":
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                if body is None:
                    body = {}
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                result = _pricing(daemon).import_models_dev(
                    selected=body.get("models"),
                    query=body.get("query"),
                )
                handler._send(200, result)
            except Exception as exc:  # noqa: BLE001
                from .pricing import PricingFetchError

                if isinstance(exc, PricingFetchError):
                    handler._send(502, {"error": str(exc)})
                elif isinstance(exc, ValueError):
                    handler._send(400, {"error": str(exc)})
                else:
                    handler._send(500, {"error": "models_dev_import_failed"})
            return True
        if clean_path == "/api/pricing/backfill":
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                if body is None:
                    body = {}
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                limit = body.get("limit", 5000)
                handler._send(200, _pricing(daemon).backfill_usage_costs(limit))
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "PUT":
        if clean_path == "/api/pricing/exchange-rates":
            if handler._auth() is None:
                return True
            try:
                body = handler._body()
                if not isinstance(body, dict):
                    raise ValueError("request body must be an object")
                rates_payload = body.get("rates") if isinstance(body.get("rates"), dict) else body
                rates = _pricing(daemon).set_exchange_rates(rates_payload)
                handler._send(200, {"ok": True, "rates": rates})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        match = _PRICING_ITEM_RE.match(clean_path)
        if match and match.group(1) not in _SPECIAL:
            if handler._auth() is None:
                return True
            model_id = unquote(match.group(1))
            try:
                body = handler._body()
                row = _pricing(daemon).update_pricing(model_id, body)
                handler._send(200, {"ok": True, "pricing": row})
            except KeyError:
                handler._send(404, {"error": "pricing_not_found"})
            except ValueError as exc:
                handler._send(400, {"error": str(exc)})
            return True
        return False

    if method == "DELETE":
        match = _PRICING_ITEM_RE.match(clean_path)
        if match and match.group(1) not in _SPECIAL:
            if handler._auth() is None:
                return True
            model_id = unquote(match.group(1))
            try:
                result = _pricing(daemon).delete_pricing(model_id)
                handler._send(200, result)
            except KeyError:
                handler._send(404, {"error": "pricing_not_found"})
            return True
        return False

    return False


__all__ = ["handle"]
