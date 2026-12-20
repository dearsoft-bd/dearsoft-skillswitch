"""Model pricing + cost calculation backend (M4b).

Stores per-model USD/CNY prices per million tokens, seeds preset official
prices (public vendor list documented in CC Switch manual), normalizes model
IDs, matches preset/custom prices, calculates request costs with currency
conversion, imports models.dev pricing (injectable fetcher) and backfills
missing usage_events costs.
"""

from __future__ import annotations

import json
import math
import re
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

MODELS_DEV_URL = "https://models.dev/api.json"
MAX_MODELS_DEV_BYTES = 10 * 1024 * 1024
EXCHANGE_RATES_KEY = "pricing.exchange_rates"
DEFAULT_EXCHANGE_RATES: Dict[str, float] = {
    "USD": 1.0,
    "CNY": 0.14,
    "EUR": 1.08,
    "GBP": 1.27,
    "JPY": 0.0067,
}
PRICE_FIELDS = (
    "input_per_m",
    "output_per_m",
    "cache_read_per_m",
    "cache_write_per_m",
)
PRESET_PRICES: List[Dict[str, Any]] = [
    # Claude (USD)
    {"model_id": "claude-opus-4-8", "display_name": "Claude Opus 4.8", "input_per_m": 5, "output_per_m": 25, "cache_read_per_m": 0.5, "cache_write_per_m": 6.25, "currency": "USD"},
    {"model_id": "claude-opus-4-5", "display_name": "Claude Opus 4.5", "input_per_m": 5, "output_per_m": 25, "cache_read_per_m": 0.5, "cache_write_per_m": 6.25, "currency": "USD"},
    {"model_id": "claude-sonnet-4-5", "display_name": "Claude Sonnet 4.5", "input_per_m": 3, "output_per_m": 15, "cache_read_per_m": 0.3, "cache_write_per_m": 3.75, "currency": "USD"},
    {"model_id": "claude-haiku-4-5", "display_name": "Claude Haiku 4.5", "input_per_m": 1, "output_per_m": 5, "cache_read_per_m": 0.1, "cache_write_per_m": 1.25, "currency": "USD"},
    {"model_id": "claude-opus-4", "display_name": "Claude Opus 4", "input_per_m": 15, "output_per_m": 75, "cache_read_per_m": 1.5, "cache_write_per_m": 18.75, "currency": "USD"},
    {"model_id": "claude-opus-4-1", "display_name": "Claude Opus 4.1", "input_per_m": 15, "output_per_m": 75, "cache_read_per_m": 1.5, "cache_write_per_m": 18.75, "currency": "USD"},
    {"model_id": "claude-sonnet-4", "display_name": "Claude Sonnet 4", "input_per_m": 3, "output_per_m": 15, "cache_read_per_m": 0.3, "cache_write_per_m": 3.75, "currency": "USD"},
    {"model_id": "claude-3-5-sonnet", "display_name": "Claude 3.5 Sonnet", "input_per_m": 3, "output_per_m": 15, "cache_read_per_m": 0.3, "cache_write_per_m": 3.75, "currency": "USD"},
    {"model_id": "claude-3-5-haiku", "display_name": "Claude 3.5 Haiku", "input_per_m": 0.8, "output_per_m": 4, "cache_read_per_m": 0.08, "cache_write_per_m": 1.0, "currency": "USD"},
    # OpenAI / Codex (USD)
    {"model_id": "gpt-5.2", "display_name": "GPT-5.2", "input_per_m": 1.75, "output_per_m": 14, "cache_read_per_m": 0.175, "cache_write_per_m": 0, "currency": "USD"},
    {"model_id": "gpt-5.1", "display_name": "GPT-5.1", "input_per_m": 1.25, "output_per_m": 10, "cache_read_per_m": 0.125, "cache_write_per_m": 0, "currency": "USD"},
    {"model_id": "gpt-5", "display_name": "GPT-5", "input_per_m": 1.25, "output_per_m": 10, "cache_read_per_m": 0.125, "cache_write_per_m": 0, "currency": "USD"},
    # Gemini (USD)
    {"model_id": "gemini-3-pro-preview", "display_name": "Gemini 3 Pro Preview", "input_per_m": 2, "output_per_m": 12, "cache_read_per_m": 0.2, "cache_write_per_m": 0, "currency": "USD"},
    {"model_id": "gemini-3-flash-preview", "display_name": "Gemini 3 Flash Preview", "input_per_m": 0.5, "output_per_m": 3, "cache_read_per_m": 0.05, "cache_write_per_m": 0, "currency": "USD"},
    {"model_id": "gemini-2.5-pro", "display_name": "Gemini 2.5 Pro", "input_per_m": 1.25, "output_per_m": 10, "cache_read_per_m": 0.125, "cache_write_per_m": 0, "currency": "USD"},
    {"model_id": "gemini-2.5-flash", "display_name": "Gemini 2.5 Flash", "input_per_m": 0.3, "output_per_m": 2.5, "cache_read_per_m": 0.03, "cache_write_per_m": 0, "currency": "USD"},
    {"model_id": "gemini-4-hydrogen", "display_name": "Gemini 4 Hydrogen", "input_per_m": 1.25, "output_per_m": 10, "cache_read_per_m": 0.125, "cache_write_per_m": 0, "currency": "USD"},
    # Chinese providers (CNY per manual)
    {"model_id": "step-3.5-flash", "display_name": "Step 3.5 Flash", "input_per_m": 0.1, "output_per_m": 0.3, "cache_read_per_m": 0.02, "cache_write_per_m": 0, "currency": "USD"},
    {"model_id": "deepseek-v4-flash", "display_name": "DeepSeek V4 Flash", "input_per_m": 1.0, "output_per_m": 2.0, "cache_read_per_m": 0.2, "cache_write_per_m": 0, "currency": "CNY"},
    {"model_id": "deepseek-v4-pro", "display_name": "DeepSeek V4 Pro", "input_per_m": 12.0, "output_per_m": 24.0, "cache_read_per_m": 1.0, "cache_write_per_m": 0, "currency": "CNY"},
    {"model_id": "kimi-k2-thinking", "display_name": "Kimi K2 Thinking", "input_per_m": 4.0, "output_per_m": 16.0, "cache_read_per_m": 1.0, "cache_write_per_m": 0, "currency": "CNY"},
    {"model_id": "kimi-k2", "display_name": "Kimi K2", "input_per_m": 4.0, "output_per_m": 16.0, "cache_read_per_m": 1.0, "cache_write_per_m": 0, "currency": "CNY"},
    {"model_id": "kimi-k2-turbo", "display_name": "Kimi K2 Turbo", "input_per_m": 8.0, "output_per_m": 58.0, "cache_read_per_m": 1.0, "cache_write_per_m": 0, "currency": "CNY"},
    {"model_id": "minimax-m2.1", "display_name": "MiniMax M2.1", "input_per_m": 2.1, "output_per_m": 8.4, "cache_read_per_m": 0.21, "cache_write_per_m": 0, "currency": "CNY"},
    {"model_id": "minimax-m2.1-lightning", "display_name": "MiniMax M2.1 Lightning", "input_per_m": 2.1, "output_per_m": 16.8, "cache_read_per_m": 0.21, "cache_write_per_m": 0, "currency": "CNY"},
    {"model_id": "glm-4.7", "display_name": "GLM 4.7", "input_per_m": 2.0, "output_per_m": 8.0, "cache_read_per_m": 0.4, "cache_write_per_m": 0, "currency": "CNY"},
    {"model_id": "doubao-seed-code", "display_name": "Doubao Seed Code", "input_per_m": 1.2, "output_per_m": 8.0, "cache_read_per_m": 0.24, "cache_write_per_m": 0, "currency": "CNY"},
    {"model_id": "mimo-v2-flash", "display_name": "MiMo V2 Flash", "input_per_m": 0, "output_per_m": 0, "cache_read_per_m": 0, "cache_write_per_m": 0, "currency": "CNY"},
]
for _base_id, _inp, _out, _cr in (
    ("gpt-5.2", 1.75, 14, 0.175),
    ("gpt-5.1", 1.25, 10, 0.125),
    ("gpt-5", 1.25, 10, 0.125),
):
    for _suffix in ("-codex", "-codex-low", "-codex-medium", "-codex-high"):
        PRESET_PRICES.append(
            {
                "model_id": _base_id + _suffix,
                "display_name": (_base_id + _suffix).replace("-", " ").title(),
                "input_per_m": _inp,
                "output_per_m": _out,
                "cache_read_per_m": _cr,
                "cache_write_per_m": 0,
                "currency": "USD",
            }
        )
_WRAPPER_PREFIXES = (
    "global.",
    "us.",
    "eu.",
    "ap.",
    "apac.",
    "anthropic.",
    "openai.",
    "google.",
    "vertex.",
    "azure.",
    "bedrock.",
    "us-east-1.",
)
_MODEL_ALIASES = {
    "deepseek-chat": "deepseek-v4-flash",
    "deepseek-reasoner": "deepseek-v4-flash",
    "gemini-4-hydrogen-orchestrator": "gemini-4-hydrogen",
    "gemini-flash-worker-agy": "gemini-4-hydrogen",
}


class PricingError(ValueError):
    pass


class PricingFetchError(PricingError):
    pass


def normalize_model_id(model_id: Any) -> str:
    if model_id is None:
        return ""
    text = str(model_id).strip().lower()
    if not text:
        return ""
    text = text.rsplit("/", 1)[-1]
    text = text.split(":", 1)[0]
    text = text.replace("@", "-")
    while text.endswith("[1m]"):
        text = text[:-4].rstrip()
    changed = True
    while changed:
        changed = False
        for prefix in _WRAPPER_PREFIXES:
            if text.startswith(prefix):
                text = text[len(prefix) :]
                changed = True
    text = re.sub(r"-v\d+(?:\.\d+)*$", "", text)
    text = re.sub(r"-\d{4}-\d{2}-\d{2}$", "", text)
    text = re.sub(r"-(?:19|20)\d{6}$", "", text)
    text = text.strip("-._ ")
    if text in _MODEL_ALIASES:
        text = _MODEL_ALIASES[text]
    return text


def candidate_model_ids(model_id: Any) -> List[str]:
    base = normalize_model_id(model_id)
    if not base:
        return []
    candidates: List[str] = []

    def add(value: str) -> None:
        value = value.strip("-._ ")
        if value and value not in candidates:
            candidates.append(value)

    add(base)
    stripped = base
    if stripped.startswith("claude-") and stripped.endswith("-thinking"):
        stripped = stripped[: -len("-thinking")]
        add(stripped)
    if stripped.startswith("gemini-") and stripped.endswith("-tiered"):
        stripped = stripped[: -len("-tiered")]
        add(stripped)
    for suffix in ("-low", "-medium", "-high", "-minimal", "-none"):
        if stripped.endswith(suffix):
            add(stripped[: -len(suffix)])
    for value in list(candidates):
        if "." in value:
            add(value.replace(".", "-"))
    return candidates


class PricingService:
    def __init__(
        self,
        store: Any,
        *,
        clock: Any = None,
        fetcher: Optional[Callable[[str, float], Tuple[int, bytes]]] = None,
    ) -> None:
        self.store = store
        self.clock = clock or time.time
        self.fetcher = fetcher or self._default_fetch
        self.ensure_schema()
        self._seed_defaults()

    def ensure_schema(self) -> None:
        with self.store._lock:
            self.store._conn.execute(
                """CREATE TABLE IF NOT EXISTS model_pricing (
                    model_id TEXT PRIMARY KEY,
                    display_name TEXT,
                    input_per_m REAL DEFAULT 0,
                    output_per_m REAL DEFAULT 0,
                    cache_read_per_m REAL DEFAULT 0,
                    cache_write_per_m REAL DEFAULT 0,
                    currency TEXT DEFAULT 'USD',
                    source TEXT DEFAULT 'manual',
                    updated_at REAL
                )"""
            )
            self.store._conn.commit()

    def _now(self) -> float:
        try:
            return float(self.clock())
        except Exception:  # noqa: BLE001
            return time.time()

    def _seed_defaults(self) -> None:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT COUNT(*) AS c FROM model_pricing"
            ).fetchone()
            if row and int(row["c"] or 0) > 0:
                return
            now = self._now()
            for preset in PRESET_PRICES:
                self.store._conn.execute(
                    """INSERT OR IGNORE INTO model_pricing
                       (model_id, display_name, input_per_m, output_per_m,
                        cache_read_per_m, cache_write_per_m, currency, source, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (
                        preset["model_id"],
                        preset.get("display_name") or preset["model_id"],
                        float(preset.get("input_per_m") or 0),
                        float(preset.get("output_per_m") or 0),
                        float(preset.get("cache_read_per_m") or 0),
                        float(preset.get("cache_write_per_m") or 0),
                        preset.get("currency") or "USD",
                        "preset",
                        now,
                    ),
                )
            self.store._conn.commit()

    # -- exchange rates --------------------------------------------------

    def get_exchange_rates(self) -> Dict[str, float]:
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT value FROM daemon_settings WHERE key=?",
                (EXCHANGE_RATES_KEY,),
            ).fetchone()
        rates = dict(DEFAULT_EXCHANGE_RATES)
        if row is not None:
            try:
                stored = json.loads(row["value"] or "{}")
            except (TypeError, ValueError):
                stored = {}
            if isinstance(stored, dict):
                for key, value in stored.items():
                    if isinstance(key, str) and isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                        rates[key.upper()] = float(value)
        return rates

    def set_exchange_rates(self, updates: Any) -> Dict[str, float]:
        if not isinstance(updates, dict):
            raise PricingError("rates must be an object")
        rates = self.get_exchange_rates()
        for key, value in updates.items():
            if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z]{3,5}", key):
                raise PricingError("currency codes must be 3-5 letters")
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(float(value))
                or float(value) <= 0
                or float(value) > 1000000
            ):
                raise PricingError("exchange rates must be positive numbers")
            rates[key.upper()] = float(value)
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO daemon_settings (key, value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (EXCHANGE_RATES_KEY, json.dumps(rates, ensure_ascii=False)),
            )
            self.store._conn.commit()
        return rates

    # -- CRUD ------------------------------------------------------------

    @staticmethod
    def _row_to_dict(row: Any) -> Dict[str, Any]:
        return {
            "model_id": row["model_id"],
            "display_name": row["display_name"] or row["model_id"],
            "input_per_m": float(row["input_per_m"] or 0),
            "output_per_m": float(row["output_per_m"] or 0),
            "cache_read_per_m": float(row["cache_read_per_m"] or 0),
            "cache_write_per_m": float(row["cache_write_per_m"] or 0),
            "currency": row["currency"] or "USD",
            "source": row["source"] or "manual",
            "updated_at": row["updated_at"],
        }

    def list_pricing(self, query: str = "") -> List[Dict[str, Any]]:
        tokens = [
            token
            for token in str(query or "").strip().lower().split()
            if token
        ]
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM model_pricing ORDER BY model_id ASC"
            ).fetchall()
        result = []
        for row in rows:
            item = self._row_to_dict(row)
            if tokens:
                haystack = f"{item['model_id']} {item['display_name']}".lower()
                if not all(token in haystack for token in tokens):
                    continue
            result.append(item)
        return result

    def _validate_price_fields(self, payload: Dict[str, Any], partial: bool) -> Dict[str, Any]:
        cleaned: Dict[str, Any] = {}
        for field in PRICE_FIELDS:
            if field not in payload:
                if not partial:
                    cleaned[field] = 0.0
                continue
            value = payload[field]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise PricingError(f"{field} must be a number")
            number = float(value)
            if not math.isfinite(number) or number < 0 or number > 1e9:
                raise PricingError(f"{field} must be a non-negative finite number")
            cleaned[field] = number
        if "currency" in payload:
            currency = payload["currency"]
            if not isinstance(currency, str) or not re.fullmatch(r"[A-Za-z]{3}", currency.strip()):
                raise PricingError("currency must be a 3-letter code")
            cleaned["currency"] = currency.strip().upper()
        elif not partial:
            cleaned["currency"] = "USD"
        if "display_name" in payload:
            name = payload["display_name"]
            if name is None:
                name = ""
            if not isinstance(name, str) or len(name) > 200:
                raise PricingError("display_name must be a string up to 200 characters")
            cleaned["display_name"] = name.strip()
        elif not partial:
            cleaned["display_name"] = ""
        return cleaned

    def upsert_pricing(self, payload: Any) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise PricingError("pricing payload must be an object")
        raw_id = payload.get("model_id")
        if not isinstance(raw_id, str) or not raw_id.strip() or len(raw_id.strip()) > 200:
            raise PricingError("model_id is required")
        model_id = normalize_model_id(raw_id)
        if not model_id:
            raise PricingError("model_id is invalid")
        cleaned = self._validate_price_fields(payload, partial=False)
        display_name = cleaned.get("display_name") or raw_id.strip() or model_id
        now = self._now()
        with self.store._lock:
            existing = self.store._conn.execute(
                "SELECT model_id, source FROM model_pricing WHERE model_id=?",
                (model_id,),
            ).fetchone()
            created = existing is None
            source = "manual"
            self.store._conn.execute(
                """INSERT INTO model_pricing
                   (model_id, display_name, input_per_m, output_per_m,
                    cache_read_per_m, cache_write_per_m, currency, source, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(model_id) DO UPDATE SET
                       display_name=excluded.display_name,
                       input_per_m=excluded.input_per_m,
                       output_per_m=excluded.output_per_m,
                       cache_read_per_m=excluded.cache_read_per_m,
                       cache_write_per_m=excluded.cache_write_per_m,
                       currency=excluded.currency,
                       source=excluded.source,
                       updated_at=excluded.updated_at""",
                (
                    model_id,
                    display_name,
                    cleaned["input_per_m"],
                    cleaned["output_per_m"],
                    cleaned["cache_read_per_m"],
                    cleaned["cache_write_per_m"],
                    cleaned["currency"],
                    source,
                    now,
                ),
            )
            self.store._conn.commit()
            row = self.store._conn.execute(
                "SELECT * FROM model_pricing WHERE model_id=?", (model_id,)
            ).fetchone()
        return {"created": created, "pricing": self._row_to_dict(row)}

    def _lookup_row(self, model_id: Any) -> Optional[Any]:
        raw = str(model_id or "").strip()
        if not raw:
            return None
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT * FROM model_pricing WHERE model_id=?", (raw,)
            ).fetchone()
            if row is not None:
                return row
            normalized = normalize_model_id(raw)
            if not normalized:
                return None
            return self.store._conn.execute(
                "SELECT * FROM model_pricing WHERE model_id=?", (normalized,)
            ).fetchone()

    def get_pricing(self, model_id: Any) -> Dict[str, Any]:
        row = self._lookup_row(model_id)
        if row is None:
            raise KeyError("pricing_not_found")
        return self._row_to_dict(row)

    def update_pricing(self, model_id: Any, payload: Any) -> Dict[str, Any]:
        if not isinstance(payload, dict):
            raise PricingError("pricing payload must be an object")
        row = self._lookup_row(model_id)
        if row is None:
            raise KeyError("pricing_not_found")
        key = row["model_id"]
        if "model_id" in payload and normalize_model_id(payload["model_id"]) not in ("", key):
            raise PricingError("model_id cannot be changed; delete and re-create instead")
        cleaned = self._validate_price_fields(payload, partial=True)
        fields = []
        values: List[Any] = []
        for field in (
            "display_name",
            "input_per_m",
            "output_per_m",
            "cache_read_per_m",
            "cache_write_per_m",
            "currency",
        ):
            if field in cleaned:
                fields.append(f"{field}=?")
                values.append(cleaned[field])
        if not fields:
            return self._row_to_dict(row)
        fields.append("source=?")
        values.append("manual")
        fields.append("updated_at=?")
        values.append(self._now())
        values.append(key)
        with self.store._lock:
            self.store._conn.execute(
                f"UPDATE model_pricing SET {', '.join(fields)} WHERE model_id=?",
                tuple(values),
            )
            self.store._conn.commit()
            updated = self.store._conn.execute(
                "SELECT * FROM model_pricing WHERE model_id=?", (key,)
            ).fetchone()
        return self._row_to_dict(updated)

    def delete_pricing(self, model_id: Any) -> Dict[str, Any]:
        row = self._lookup_row(model_id)
        if row is None:
            raise KeyError("pricing_not_found")
        key = row["model_id"]
        with self.store._lock:
            self.store._conn.execute(
                "DELETE FROM model_pricing WHERE model_id=?", (key,)
            )
            self.store._conn.commit()
        return {"ok": True, "model_id": key}

    # -- matching + cost -------------------------------------------------

    def match_pricing(self, model_id: Any) -> Optional[Dict[str, Any]]:
        candidates = candidate_model_ids(model_id)
        if not candidates:
            return None
        with self.store._lock:
            rows = self.store._conn.execute(
                "SELECT * FROM model_pricing"
            ).fetchall()
        by_norm: Dict[str, Any] = {}
        for row in rows:
            norm = normalize_model_id(row["model_id"])
            if norm and norm not in by_norm:
                by_norm[norm] = row
        for candidate in candidates:
            if candidate in by_norm:
                return self._row_to_dict(by_norm[candidate])
        for candidate in candidates:
            matches = []
            prefix = candidate + "-"
            for norm, row in by_norm.items():
                if not norm.startswith(prefix):
                    continue
                remainder = norm[len(prefix) :]
                if re.fullmatch(r"\d{8}", remainder) or re.fullmatch(
                    r"\d{4}-\d{2}-\d{2}", remainder
                ):
                    matches.append(row)
            if matches:
                matches.sort(key=lambda item: item["model_id"])
                return self._row_to_dict(matches[-1])
        return None

    def calculate_cost(
        self,
        model_id: Any,
        input_tokens: Any = 0,
        output_tokens: Any = 0,
        cache_read_tokens: Any = 0,
        cache_write_tokens: Any = 0,
    ) -> Dict[str, Any]:
        entry = self.match_pricing(model_id)
        normalized = normalize_model_id(model_id)
        if entry is None:
            return {
                "priced": False,
                "model_id": normalized,
                "matched_model_id": None,
                "currency": None,
                "input_cost": 0.0,
                "output_cost": 0.0,
                "cache_read_cost": 0.0,
                "cache_write_cost": 0.0,
                "total": 0.0,
                "total_usd": 0.0,
                "exchange_rate": None,
            }
        input_value = max(0, int(input_tokens or 0))
        output_value = max(0, int(output_tokens or 0))
        cache_read_value = max(0, int(cache_read_tokens or 0))
        cache_write_value = max(0, int(cache_write_tokens or 0))
        input_cost = input_value / 1_000_000.0 * entry["input_per_m"]
        output_cost = output_value / 1_000_000.0 * entry["output_per_m"]
        cache_read_cost = cache_read_value / 1_000_000.0 * entry["cache_read_per_m"]
        cache_write_cost = cache_write_value / 1_000_000.0 * entry["cache_write_per_m"]
        total = input_cost + output_cost + cache_read_cost + cache_write_cost
        rates = self.get_exchange_rates()
        rate = float(rates.get(entry["currency"], 1.0))
        return {
            "priced": True,
            "model_id": normalized,
            "matched_model_id": entry["model_id"],
            "currency": entry["currency"],
            "input_cost": round(input_cost, 10),
            "output_cost": round(output_cost, 10),
            "cache_read_cost": round(cache_read_cost, 10),
            "cache_write_cost": round(cache_write_cost, 10),
            "total": round(total, 10),
            "total_usd": round(total * rate, 10),
            "exchange_rate": rate,
        }

    # -- models.dev import ----------------------------------------------

    @staticmethod
    def _default_fetch(url: str, timeout: float) -> Tuple[int, bytes]:
        request = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": "DearSoft-SkillSwitch"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                data = response.read(MAX_MODELS_DEV_BYTES + 1)
                if len(data) > MAX_MODELS_DEV_BYTES:
                    raise PricingFetchError("models.dev response too large")
                return int(response.status), data
        except urllib.error.URLError as exc:
            raise PricingFetchError(f"models.dev fetch failed: {exc}") from exc
        except OSError as exc:
            raise PricingFetchError(f"models.dev fetch failed: {exc}") from exc

    @staticmethod
    def _flatten_models_dev(payload: Any) -> List[Dict[str, Any]]:
        entries: List[Dict[str, Any]] = []
        seen = set()

        def add_model(model_key: Any, model: Any) -> None:
            if not isinstance(model, dict):
                return
            model_id = str(model.get("id") or model_key or "").strip()
            if not model_id:
                return
            cost = model.get("cost")
            if not isinstance(cost, dict):
                cost = {}
            try:
                input_price = float(cost.get("input") or 0)
                output_price = float(cost.get("output") or 0)
                cache_read = float(cost.get("cache_read") or 0)
                cache_write = float(cost.get("cache_write") or cost.get("cache_creation") or 0)
            except (TypeError, ValueError):
                return
            if min(input_price, output_price, cache_read, cache_write) < 0:
                return
            normalized = normalize_model_id(model_id) or model_id.lower()
            if normalized in seen:
                return
            seen.add(normalized)
            entries.append(
                {
                    "model_id": normalized,
                    "display_name": str(model.get("name") or model_id)[:200],
                    "input_per_m": input_price,
                    "output_per_m": output_price,
                    "cache_read_per_m": cache_read,
                    "cache_write_per_m": cache_write,
                    "currency": "USD",
                }
            )

        if isinstance(payload, dict):
            if isinstance(payload.get("models"), dict):
                for key, value in payload["models"].items():
                    add_model(key, value)
            else:
                for _provider_id, provider in payload.items():
                    if not isinstance(provider, dict):
                        continue
                    models = provider.get("models")
                    if isinstance(models, dict):
                        for key, value in models.items():
                            add_model(key, value)
                    elif isinstance(models, list):
                        for value in models:
                            if isinstance(value, dict):
                                add_model(value.get("id"), value)
        elif isinstance(payload, list):
            for item in payload:
                if isinstance(item, dict):
                    add_model(item.get("id"), item)
        return entries

    def import_models_dev(
        self,
        *,
        selected: Optional[Any] = None,
        query: Optional[str] = None,
    ) -> Dict[str, Any]:
        status, raw = self.fetcher(MODELS_DEV_URL, 15.0)
        if status != 200:
            raise PricingFetchError(f"models.dev returned HTTP {status}")
        try:
            payload = json.loads(
                raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
            )
        except (UnicodeDecodeError, ValueError) as exc:
            raise PricingFetchError("models.dev returned invalid JSON") from exc
        entries = self._flatten_models_dev(payload)
        selected_norms = None
        if selected is not None:
            if not isinstance(selected, list) or not all(
                isinstance(item, str) for item in selected
            ):
                raise PricingError("models must be a list of model ids")
            selected_norms = {normalize_model_id(item) for item in selected if item.strip()}
        query_text = str(query or "").strip().lower()
        imported: List[str] = []
        skipped = 0
        for entry in entries:
            norm = entry["model_id"]
            if selected_norms is not None and norm not in selected_norms:
                skipped += 1
                continue
            if query_text and query_text not in (
                entry["model_id"] + " " + entry["display_name"]
            ).lower():
                skipped += 1
                continue
            self.upsert_pricing({**entry, "source": "models_dev"})
            with self.store._lock:
                self.store._conn.execute(
                    "UPDATE model_pricing SET source='models_dev' WHERE model_id=?",
                    (norm,),
                )
                self.store._conn.commit()
            imported.append(norm)
        return {
            "ok": True,
            "imported": len(imported),
            "skipped": skipped,
            "models": imported,
        }

    def backfill_usage_costs(self, limit: int = 5000) -> Dict[str, Any]:
        try:
            with self.store._lock:
                rows = self.store._conn.execute(
                    "SELECT id, model, requested_model, input_tokens, output_tokens, "
                    "cache_read_tokens, cache_write_tokens FROM usage_events "
                    "WHERE (cost_usd IS NULL OR cost_usd = 0) "
                    "AND (COALESCE(input_tokens,0) + COALESCE(output_tokens,0) + "
                    "COALESCE(cache_read_tokens,0) + COALESCE(cache_write_tokens,0)) > 0 "
                    "ORDER BY id ASC LIMIT ?",
                    (max(1, min(int(limit), 20000)),),
                ).fetchall()
        except Exception:  # noqa: BLE001
            return {"ok": True, "scanned": 0, "updated": 0, "total_usd": 0.0}
        updated = 0
        total_usd = 0.0
        computed: List[tuple[int, float]] = []
        for row in rows:
            result = self.calculate_cost(
                row["model"] or row["requested_model"],
                row["input_tokens"],
                row["output_tokens"],
                row["cache_read_tokens"],
                row["cache_write_tokens"],
            )
            if not result["priced"] or result["total_usd"] <= 0:
                continue
            value = round(result["total_usd"], 8)
            computed.append((int(row["id"]), value))
            updated += 1
            total_usd += result["total_usd"]
        if computed:
            with self.store._lock:
                for event_id, value in computed:
                    self.store._conn.execute(
                        "UPDATE usage_events SET cost_usd=? WHERE id=?",
                        (value, event_id),
                    )
                self.store._conn.commit()
        return {
            "ok": True,
            "scanned": len(rows),
            "updated": updated,
            "total_usd": round(total_usd, 8),
        }


__all__ = [
    "DEFAULT_EXCHANGE_RATES",
    "MODELS_DEV_URL",
    "PRESET_PRICES",
    "PricingError",
    "PricingFetchError",
    "PricingService",
    "candidate_model_ids",
    "normalize_model_id",
]
