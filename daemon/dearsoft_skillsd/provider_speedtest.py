"""Provider endpoint speed test (M1a-11, CC Switch parity B5).

Measures endpoint reachability/latency, classifies it into the documented
latency bands (green < 300 ms, yellow 300–500 ms, orange 500–800 ms, red
≥ 800 ms) and stores the last successful latency on each saved endpoint.

No credentials are sent: the probe is an unauthenticated GET to the endpoint
URL. The probe and clock are injectable for deterministic tests.
"""

from __future__ import annotations

import http.client
import time
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlsplit

from .app_providers import AppProviderStore
from .app_registry import APP_SPECS

BAND_THRESHOLDS = (
    ("green", 300),
    ("yellow", 500),
    ("orange", 800),
)
RESULT_BANDS = ("green", "yellow", "orange", "red", "error")


def latency_band(latency_ms: Optional[int]) -> str:
    if latency_ms is None:
        return "error"
    for band, upper in BAND_THRESHOLDS:
        if latency_ms < upper:
            return band
    return "red"


def validate_endpoint_url(url: Any) -> str:
    if not isinstance(url, str):
        raise ValueError("endpoint url must be a string")
    if not url or len(url) > 1000 or any(ch in url for ch in "\r\n\t "):
        raise ValueError("invalid endpoint url")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("endpoint url must be an http(s) URL")
    return url


def default_probe(url: str, timeout_s: float) -> int:
    """Unauthenticated GET probe; returns the HTTP status code."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("unsupported endpoint url")
    path = parts.path or "/"
    if parts.query:
        path = f"{path}?{parts.query}"
    connection_cls = (
        http.client.HTTPSConnection
        if parts.scheme == "https"
        else http.client.HTTPConnection
    )
    connection = connection_cls(parts.hostname, parts.port, timeout=timeout_s)
    try:
        connection.request(
            "GET",
            path,
            headers={
                "User-Agent": "DearSoft-SkillSwitch/1.9 speedtest",
                "Accept": "*/*",
                "Connection": "close",
            },
        )
        response = connection.getresponse()
        try:
            response.read(1)
        except Exception:  # noqa: BLE001 - status already proves reachability
            pass
        return int(response.status)
    finally:
        try:
            connection.close()
        except Exception:  # noqa: BLE001
            pass


class EndpointSpeedTester:
    def __init__(
        self,
        cards: AppProviderStore,
        *,
        probe: Optional[Callable[[str, float], int]] = None,
        clock: Optional[Callable[[], float]] = None,
        timeout_s: float = 5.0,
    ) -> None:
        self.cards = cards
        self.probe = probe or default_probe
        self.clock = clock or time.perf_counter
        self.timeout_s = float(timeout_s)

    def test_card_endpoints(
        self,
        app_id: str,
        card_id: str,
        *,
        urls: Optional[List[Any]] = None,
        timeout_ms: Optional[int] = None,
    ) -> Dict[str, Any]:
        if app_id not in APP_SPECS:
            raise KeyError("app_not_found")
        card = self.cards.get_card(card_id)
        if card is None or card["app_id"] != app_id:
            raise KeyError("card_not_found")

        if timeout_ms is None:
            timeout_s = self.timeout_s
        else:
            if (
                not isinstance(timeout_ms, int)
                or isinstance(timeout_ms, bool)
                or not 100 <= timeout_ms <= 60000
            ):
                raise ValueError("timeout_ms must be an integer between 100 and 60000")
            timeout_s = timeout_ms / 1000.0

        stored_endpoints = card.get("endpoints") or []
        stored_by_url = {item["url"]: item for item in stored_endpoints}
        if urls is None:
            if stored_endpoints:
                candidates = [
                    (
                        item["url"],
                        bool(item.get("is_default", False)),
                        True,
                    )
                    for item in stored_endpoints
                ]
            else:
                base_url = (card.get("settings") or {}).get("base_url")
                candidates = [(base_url, True, False)] if base_url else []
        else:
            if not isinstance(urls, list) or len(urls) > 20:
                raise ValueError("urls must be a list of up to 20 endpoint URLs")
            candidates = []
            for item in urls:
                if isinstance(item, dict):
                    url = item.get("url")
                    is_default = bool(item.get("is_default", False))
                else:
                    url = item
                    is_default = False
                url = validate_endpoint_url(url)
                stored = stored_by_url.get(url)
                candidates.append(
                    (
                        url,
                        bool(stored["is_default"]) if stored else is_default,
                        stored is not None,
                    )
                )

        results: List[Dict[str, Any]] = []
        for url, is_default, stored in candidates:
            started = self.clock()
            status_code: Optional[int] = None
            error: Optional[str] = None
            try:
                status_code = int(self.probe(url, timeout_s))
            except Exception as exc:  # noqa: BLE001
                error = f"{type(exc).__name__}: {exc}"[:300]
            finished = self.clock()
            if error is None:
                latency_ms: Optional[int] = max(
                    0, int(round((finished - started) * 1000))
                )
                band = latency_band(latency_ms)
                if stored:
                    self.cards.set_endpoint_latency(card_id, url, latency_ms)
            else:
                latency_ms = None
                band = "error"
            results.append(
                {
                    "url": url,
                    "ok": error is None,
                    "status_code": status_code if error is None else None,
                    "latency_ms": latency_ms,
                    "band": band,
                    "is_default": is_default,
                    "stored": stored,
                    "error": error,
                }
            )
        return {
            "app_id": app_id,
            "card_id": card_id,
            "timeout_ms": int(round(timeout_s * 1000)),
            "results": results,
            "tested": len(results),
        }


__all__ = [
    "BAND_THRESHOLDS",
    "EndpointSpeedTester",
    "RESULT_BANDS",
    "default_probe",
    "latency_band",
    "validate_endpoint_url",
]
