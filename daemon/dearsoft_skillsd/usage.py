"""Usage analytics backend (M4a).

Queries the gateway's ``usage_events`` table: summary, trends, 365-day
heatmap, paginated logs, provider/model breakdowns and filter metadata.
Also ensures usage-related tables exist (additive IF NOT EXISTS) and keeps
daily rollups updated for newly recorded events.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

RANGES: Dict[str, Optional[int]] = {
    "24h": 24 * 3600,
    "7d": 7 * 86400,
    "30d": 30 * 86400,
    "90d": 90 * 86400,
    "365d": 365 * 86400,
    "all": None,
}
DEFAULT_RANGE = "30d"

_SCHEMA_SQL = [
    """CREATE TABLE IF NOT EXISTS usage_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL,
        app_id TEXT,
        card_id TEXT,
        provider_label TEXT,
        model TEXT,
        requested_model TEXT,
        input_tokens INTEGER DEFAULT 0,
        output_tokens INTEGER DEFAULT 0,
        cache_read_tokens INTEGER DEFAULT 0,
        cache_write_tokens INTEGER DEFAULT 0,
        cost_usd REAL DEFAULT 0,
        latency_ms INTEGER,
        ttft_ms INTEGER,
        speed_tps REAL,
        status_code INTEGER,
        source TEXT DEFAULT 'gateway',
        request_id TEXT,
        details_json TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS usage_rollups_daily (
        day TEXT NOT NULL,
        app_id TEXT NOT NULL DEFAULT '',
        card_id TEXT NOT NULL DEFAULT '',
        model TEXT NOT NULL DEFAULT '',
        requests INTEGER DEFAULT 0,
        input_tokens INTEGER DEFAULT 0,
        output_tokens INTEGER DEFAULT 0,
        cache_read_tokens INTEGER DEFAULT 0,
        cache_write_tokens INTEGER DEFAULT 0,
        cost_usd REAL DEFAULT 0,
        PRIMARY KEY (day, app_id, card_id, model)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_usage_events_ts ON usage_events(ts)",
    "CREATE INDEX IF NOT EXISTS idx_usage_events_app ON usage_events(app_id)",
    "CREATE INDEX IF NOT EXISTS idx_usage_events_model ON usage_events(model)",
]


def _utc_date(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%d")


class UsageService:
    def __init__(self, store: Any, *, clock: Any = None, home: Any = None) -> None:
        self.store = store
        self.clock = clock or time.time
        self.home = home
        self.ensure_schema()

    def _now(self) -> float:
        try:
            return float(self.clock())
        except Exception:  # noqa: BLE001
            return time.time()

    def ensure_schema(self) -> None:
        with self.store._lock:
            for statement in _SCHEMA_SQL:
                self.store._conn.execute(statement)
            self.store._conn.commit()

    # -- recording -------------------------------------------------------

    def record(self, event: Dict[str, Any]) -> int:
        if not isinstance(event, dict):
            raise ValueError("usage event must be an object")
        details = event.get("details")
        details_json = None
        if details is not None:
            try:
                details_json = json.dumps(details, ensure_ascii=False, separators=(",", ":"))
            except (TypeError, ValueError):
                details_json = "{}"
        ts = float(event.get("ts") or self._now())
        app_id = str(event.get("app_id") or "")
        card_id = str(event.get("card_id") or "")
        model = str(event.get("model") or "")
        provider_label = str(event.get("provider_label") or "")
        requested_model = str(event.get("requested_model") or "")
        input_tokens = int(event.get("input_tokens") or 0)
        output_tokens = int(event.get("output_tokens") or 0)
        cache_read = int(event.get("cache_read_tokens") or 0)
        cache_write = int(event.get("cache_write_tokens") or 0)
        cost_usd = float(event.get("cost_usd") or 0)
        values = {
            "ts": ts,
            "app_id": app_id or None,
            "card_id": card_id or None,
            "provider_label": provider_label or None,
            "model": model,
            "requested_model": requested_model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_read_tokens": cache_read,
            "cache_write_tokens": cache_write,
            "cost_usd": cost_usd,
            "latency_ms": event.get("latency_ms"),
            "ttft_ms": event.get("ttft_ms"),
            "speed_tps": event.get("speed_tps"),
            "status_code": event.get("status_code"),
            "source": str(event.get("source") or "gateway"),
            "request_id": event.get("request_id"),
            "details_json": details_json,
        }
        day = _utc_date(ts)
        with self.store._lock:
            cursor = self.store._conn.execute(
                """INSERT INTO usage_events
                   (ts, app_id, card_id, provider_label, model, requested_model,
                    input_tokens, output_tokens, cache_read_tokens, cache_write_tokens,
                    cost_usd, latency_ms, ttft_ms, speed_tps, status_code, source,
                    request_id, details_json)
                   VALUES (:ts,:app_id,:card_id,:provider_label,:model,:requested_model,
                        :input_tokens,:output_tokens,:cache_read_tokens,:cache_write_tokens,
                        :cost_usd,:latency_ms,:ttft_ms,:speed_tps,:status_code,:source,
                        :request_id,:details_json)""",
                values,
            )
            self.store._conn.execute(
                """INSERT INTO usage_rollups_daily
                   (day, app_id, card_id, model, requests, input_tokens, output_tokens,
                    cache_read_tokens, cache_write_tokens, cost_usd)
                   VALUES (?,?,?,?,1,?,?,?,?,?)
                   ON CONFLICT(day, app_id, card_id, model) DO UPDATE SET
                       requests=requests+1,
                       input_tokens=input_tokens+excluded.input_tokens,
                       output_tokens=output_tokens+excluded.output_tokens,
                       cache_read_tokens=cache_read_tokens+excluded.cache_read_tokens,
                       cache_write_tokens=cache_write_tokens+excluded.cache_write_tokens,
                       cost_usd=cost_usd+excluded.cost_usd""",
                (
                    day,
                    app_id,
                    card_id,
                    model,
                    input_tokens,
                    output_tokens,
                    cache_read,
                    cache_write,
                    cost_usd,
                ),
            )
            self.store._conn.commit()
            return int(cursor.lastrowid)

    # -- filters ---------------------------------------------------------

    def _resolve_range(
        self,
        *,
        range_name: Optional[str],
        start: Optional[Any],
        end: Optional[Any],
    ) -> Tuple[float, float, str]:
        now = self._now()
        label = (range_name or DEFAULT_RANGE).strip().lower()
        if label not in RANGES:
            raise ValueError(
                "range must be one of: " + ", ".join(sorted(RANGES))
            )
        end_ts = now
        if end not in (None, ""):
            try:
                end_ts = float(end)
            except (TypeError, ValueError) as exc:
                raise ValueError("end must be a timestamp") from exc
        if start not in (None, ""):
            try:
                start_ts = float(start)
            except (TypeError, ValueError) as exc:
                raise ValueError("start must be a timestamp") from exc
        else:
            seconds = RANGES[label]
            if seconds is None:
                start_ts = 0.0
            else:
                start_ts = end_ts - seconds
        if start_ts > end_ts:
            raise ValueError("start must be before end")
        return start_ts, end_ts, label

    def _build_where(
        self,
        *,
        start_ts: float,
        end_ts: float,
        filters: Optional[Dict[str, Any]] = None,
    ) -> Tuple[str, List[Any]]:
        f = filters or {}
        clauses = ["ts >= ?", "ts <= ?"]
        params: List[Any] = [start_ts, end_ts]
        if f.get("app"):
            clauses.append("app_id = ?")
            params.append(str(f["app"]))
        if f.get("card"):
            clauses.append("card_id = ?")
            params.append(str(f["card"]))
        if f.get("model"):
            clauses.append("(model = ? OR requested_model = ?)")
            model = str(f["model"])
            params.extend([model, model])
        if f.get("provider"):
            clauses.append("provider_label = ?")
            params.append(str(f["provider"]))
        if f.get("source"):
            clauses.append("source = ?")
            params.append(str(f["source"]))
        if f.get("status") not in (None, ""):
            try:
                clauses.append("status_code = ?")
                params.append(int(f["status"]))
            except (TypeError, ValueError) as exc:
                raise ValueError("status must be an integer") from exc
        return " AND ".join(clauses), params

    @staticmethod
    def _round(value: Any, digits: int = 6) -> float:
        try:
            return round(float(value or 0), digits)
        except (TypeError, ValueError):
            return 0.0

    # -- summary ---------------------------------------------------------

    def _summary_totals(self, where: str, params: List[Any]) -> Dict[str, Any]:
        with self.store._lock:
            row = self.store._conn.execute(
                f"""SELECT COUNT(*) AS requests,
                           COALESCE(SUM(input_tokens), 0) AS input_tokens,
                           COALESCE(SUM(output_tokens), 0) AS output_tokens,
                           COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
                           COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
                           COALESCE(SUM(cost_usd), 0) AS cost_usd,
                           AVG(latency_ms) AS avg_latency_ms,
                           AVG(ttft_ms) AS avg_ttft_ms,
                           AVG(speed_tps) AS avg_speed_tps,
                           SUM(CASE WHEN status_code IS NOT NULL AND status_code >= 200
                                    AND status_code < 400 THEN 1 ELSE 0 END) AS success_requests,
                           SUM(CASE WHEN status_code IS NOT NULL AND status_code >= 400
                                    THEN 1 ELSE 0 END) AS error_requests
                    FROM usage_events WHERE {where}""",
                tuple(params),
            ).fetchone()
        if row is None:
            row = {}
        input_tokens = int(row["input_tokens"] or 0)
        output_tokens = int(row["output_tokens"] or 0)
        return {
            "requests": int(row["requests"] or 0),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_read_tokens": int(row["cache_read_tokens"] or 0),
            "cache_write_tokens": int(row["cache_write_tokens"] or 0),
            "total_tokens": input_tokens + output_tokens,
            "cost_usd": self._round(row["cost_usd"]),
            "avg_latency_ms": self._round(row["avg_latency_ms"], 1),
            "avg_ttft_ms": self._round(row["avg_ttft_ms"], 1),
            "avg_speed_tps": self._round(row["avg_speed_tps"], 2),
            "success_requests": int(row["success_requests"] or 0),
            "error_requests": int(row["error_requests"] or 0),
        }

    def summary(
        self,
        *,
        range_name: Optional[str] = None,
        start: Optional[Any] = None,
        end: Optional[Any] = None,
        filters: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        start_ts, end_ts, label = self._resolve_range(
            range_name=range_name, start=start, end=end
        )
        where, params = self._build_where(
            start_ts=start_ts, end_ts=end_ts, filters=filters
        )
        totals = self._summary_totals(where, params)
        previous = None
        if label != "all":
            span = end_ts - start_ts
            prev_where, prev_params = self._build_where(
                start_ts=start_ts - span,
                end_ts=start_ts - 0.001,
                filters=filters,
            )
            previous = self._summary_totals(prev_where, prev_params)
        with self.store._lock:
            source_rows = self.store._conn.execute(
                f"SELECT COALESCE(source, 'unknown') AS source, COUNT(*) AS requests, "
                f"COALESCE(SUM(input_tokens), 0) + COALESCE(SUM(output_tokens), 0) AS tokens, "
                f"COALESCE(SUM(cost_usd), 0) AS cost_usd "
                f"FROM usage_events WHERE {where} GROUP BY source "
                f"ORDER BY requests DESC",
                tuple(params),
            ).fetchall()
        by_source = [
            {
                "source": row["source"],
                "requests": int(row["requests"] or 0),
                "tokens": int(row["tokens"] or 0),
                "cost_usd": self._round(row["cost_usd"]),
            }
            for row in source_rows
        ]
        return {
            "range": label,
            "start": start_ts,
            "end": end_ts,
            "totals": totals,
            "previous": previous,
            "by_source": by_source,
        }

    # -- trends ----------------------------------------------------------

    def trends(
        self,
        *,
        range_name: Optional[str] = None,
        start: Optional[Any] = None,
        end: Optional[Any] = None,
        filters: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        start_ts, end_ts, label = self._resolve_range(
            range_name=range_name, start=start, end=end
        )
        where, params = self._build_where(
            start_ts=start_ts, end_ts=end_ts, filters=filters
        )
        with self.store._lock:
            rows = self.store._conn.execute(
                f"""SELECT date(ts, 'unixepoch') AS day,
                           COUNT(*) AS requests,
                           COALESCE(SUM(input_tokens), 0) AS input_tokens,
                           COALESCE(SUM(output_tokens), 0) AS output_tokens,
                           COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
                           COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
                           COALESCE(SUM(cost_usd), 0) AS cost_usd
                    FROM usage_events WHERE {where}
                    GROUP BY day ORDER BY day ASC""",
                tuple(params),
            ).fetchall()
        points = []
        for row in rows:
            input_tokens = int(row["input_tokens"] or 0)
            output_tokens = int(row["output_tokens"] or 0)
            points.append(
                {
                    "date": row["day"],
                    "requests": int(row["requests"] or 0),
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "total_tokens": input_tokens + output_tokens,
                    "cache_read_tokens": int(row["cache_read_tokens"] or 0),
                    "cache_write_tokens": int(row["cache_write_tokens"] or 0),
                    "cost_usd": self._round(row["cost_usd"]),
                }
            )
        return {
            "range": label,
            "start": start_ts,
            "end": end_ts,
            "points": points,
        }

    # -- heatmap ---------------------------------------------------------

    def heatmap(
        self,
        *,
        range_name: Optional[str] = None,
        start: Optional[Any] = None,
        end: Optional[Any] = None,
        filters: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        start_ts, end_ts, label = self._resolve_range(
            range_name=range_name, start=start, end=end
        )
        where, params = self._build_where(
            start_ts=start_ts, end_ts=end_ts, filters=filters
        )
        with self.store._lock:
            rows = self.store._conn.execute(
                f"""SELECT date(ts, 'unixepoch') AS day,
                           COUNT(*) AS requests,
                           COALESCE(SUM(input_tokens), 0) AS input_tokens,
                           COALESCE(SUM(output_tokens), 0) AS output_tokens,
                           COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
                           COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
                           COALESCE(SUM(cost_usd), 0) AS cost_usd
                    FROM usage_events WHERE {where}
                    GROUP BY day""",
                tuple(params),
            ).fetchall()
        by_day: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            by_day[row["day"]] = {
                "date": row["day"],
                "requests": int(row["requests"] or 0),
                "input_tokens": int(row["input_tokens"] or 0),
                "output_tokens": int(row["output_tokens"] or 0),
                "cache_read_tokens": int(row["cache_read_tokens"] or 0),
                "cache_write_tokens": int(row["cache_write_tokens"] or 0),
                "cost_usd": self._round(row["cost_usd"]),
            }
        end_dt = datetime.fromtimestamp(end_ts, tz=timezone.utc).date()
        if start_ts and start_ts > 0:
            start_dt = datetime.fromtimestamp(start_ts, tz=timezone.utc).date()
        elif by_day:
            start_dt = datetime.strptime(min(by_day), "%Y-%m-%d").date()
        else:
            start_dt = end_dt
        max_days = 365
        earliest = end_dt - timedelta(days=max_days - 1)
        if start_dt < earliest:
            start_dt = earliest
        if start_dt > end_dt:
            start_dt = end_dt
        days: List[Dict[str, Any]] = []
        cursor = start_dt
        max_requests = 0
        max_cost = 0.0
        total_requests = 0
        while cursor <= end_dt:
            key = cursor.strftime("%Y-%m-%d")
            entry = by_day.get(key) or {
                "date": key,
                "requests": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "cost_usd": 0.0,
            }
            days.append(entry)
            max_requests = max(max_requests, entry["requests"])
            max_cost = max(max_cost, entry["cost_usd"])
            total_requests += entry["requests"]
            cursor += timedelta(days=1)
        return {
            "range": label,
            "start": start_ts,
            "end": end_ts,
            "start_date": days[0]["date"] if days else None,
            "end_date": days[-1]["date"] if days else None,
            "days": days,
            "max_requests": max_requests,
            "max_cost_usd": max_cost,
            "total_requests": total_requests,
        }

    # -- logs ------------------------------------------------------------

    def logs(
        self,
        *,
        range_name: Optional[str] = None,
        start: Optional[Any] = None,
        end: Optional[Any] = None,
        filters: Optional[Dict[str, Any]] = None,
        limit: Any = 100,
        offset: Any = 0,
    ) -> Dict[str, Any]:
        start_ts, end_ts, label = self._resolve_range(
            range_name=range_name, start=start, end=end
        )
        where, params = self._build_where(
            start_ts=start_ts, end_ts=end_ts, filters=filters
        )
        try:
            limit_value = int(limit)
        except (TypeError, ValueError) as exc:
            raise ValueError("limit must be an integer") from exc
        try:
            offset_value = int(offset)
        except (TypeError, ValueError) as exc:
            raise ValueError("offset must be an integer") from exc
        if limit_value < 1 or limit_value > 500:
            raise ValueError("limit must be between 1 and 500")
        if offset_value < 0:
            raise ValueError("offset must be non-negative")
        with self.store._lock:
            total_row = self.store._conn.execute(
                f"SELECT COUNT(*) AS c FROM usage_events WHERE {where}",
                tuple(params),
            ).fetchone()
            rows = self.store._conn.execute(
                f"SELECT * FROM usage_events WHERE {where} "
                f"ORDER BY ts DESC, id DESC LIMIT ? OFFSET ?",
                (*params, limit_value, offset_value),
            ).fetchall()
        logs: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["details"] = json.loads(item.get("details_json") or "null")
            except (TypeError, ValueError):
                item["details"] = None
            item.pop("details_json", None)
            item["cost_usd"] = self._round(item.get("cost_usd"))
            logs.append(item)
        return {
            "range": label,
            "start": start_ts,
            "end": end_ts,
            "total": int(total_row["c"] if total_row else 0),
            "limit": limit_value,
            "offset": offset_value,
            "logs": logs,
        }

    # -- breakdowns ------------------------------------------------------

    def providers(
        self,
        *,
        range_name: Optional[str] = None,
        start: Optional[Any] = None,
        end: Optional[Any] = None,
        filters: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        start_ts, end_ts, label = self._resolve_range(
            range_name=range_name, start=start, end=end
        )
        where, params = self._build_where(
            start_ts=start_ts, end_ts=end_ts, filters=filters
        )
        with self.store._lock:
            rows = self.store._conn.execute(
                f"""SELECT COALESCE(provider_label, '') AS provider_label,
                           COALESCE(card_id, '') AS card_id,
                           COALESCE(app_id, '') AS app_id,
                           COUNT(*) AS requests,
                           COALESCE(SUM(input_tokens), 0) AS input_tokens,
                           COALESCE(SUM(output_tokens), 0) AS output_tokens,
                           COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
                           COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
                           COALESCE(SUM(cost_usd), 0) AS cost_usd,
                           AVG(latency_ms) AS avg_latency_ms
                    FROM usage_events WHERE {where}
                    GROUP BY provider_label, card_id, app_id
                    ORDER BY cost_usd DESC, requests DESC""",
                tuple(params),
            ).fetchall()
        result = []
        for row in rows:
            input_tokens = int(row["input_tokens"] or 0)
            output_tokens = int(row["output_tokens"] or 0)
            result.append(
                {
                    "provider_label": row["provider_label"],
                    "card_id": row["card_id"],
                    "app_id": row["app_id"],
                    "requests": int(row["requests"] or 0),
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "total_tokens": input_tokens + output_tokens,
                    "cache_read_tokens": int(row["cache_read_tokens"] or 0),
                    "cache_write_tokens": int(row["cache_write_tokens"] or 0),
                    "cost_usd": self._round(row["cost_usd"]),
                    "avg_latency_ms": self._round(row["avg_latency_ms"], 1),
                }
            )
        return {"range": label, "start": start_ts, "end": end_ts, "providers": result}

    def models(
        self,
        *,
        range_name: Optional[str] = None,
        start: Optional[Any] = None,
        end: Optional[Any] = None,
        filters: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        start_ts, end_ts, label = self._resolve_range(
            range_name=range_name, start=start, end=end
        )
        where, params = self._build_where(
            start_ts=start_ts, end_ts=end_ts, filters=filters
        )
        with self.store._lock:
            rows = self.store._conn.execute(
                f"""SELECT model,
                           COUNT(*) AS requests,
                           COALESCE(SUM(input_tokens), 0) AS input_tokens,
                           COALESCE(SUM(output_tokens), 0) AS output_tokens,
                           COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
                           COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens,
                           COALESCE(SUM(cost_usd), 0) AS cost_usd
                    FROM usage_events WHERE {where}
                    GROUP BY model ORDER BY cost_usd DESC, requests DESC""",
                tuple(params),
            ).fetchall()
        result = []
        for row in rows:
            input_tokens = int(row["input_tokens"] or 0)
            output_tokens = int(row["output_tokens"] or 0)
            result.append(
                {
                    "model": row["model"] or "",
                    "requests": int(row["requests"] or 0),
                    "input_tokens": input_tokens,
                    "output_tokens": output_tokens,
                    "total_tokens": input_tokens + output_tokens,
                    "cache_read_tokens": int(row["cache_read_tokens"] or 0),
                    "cache_write_tokens": int(row["cache_write_tokens"] or 0),
                    "cost_usd": self._round(row["cost_usd"]),
                }
            )
        return {"range": label, "start": start_ts, "end": end_ts, "models": result}

    # -- metadata + sync -------------------------------------------------

    def filters(self) -> Dict[str, Any]:
        with self.store._lock:
            apps = [
                row["app_id"]
                for row in self.store._conn.execute(
                    "SELECT DISTINCT app_id FROM usage_events "
                    "WHERE app_id IS NOT NULL AND app_id != '' ORDER BY app_id"
                ).fetchall()
            ]
            cards = [
                row["card_id"]
                for row in self.store._conn.execute(
                    "SELECT DISTINCT card_id FROM usage_events "
                    "WHERE card_id IS NOT NULL AND card_id != '' ORDER BY card_id"
                ).fetchall()
            ]
            models = [
                row["model"]
                for row in self.store._conn.execute(
                    "SELECT DISTINCT model FROM usage_events "
                    "WHERE model IS NOT NULL AND model != '' ORDER BY model"
                ).fetchall()
            ]
            providers = [
                row["provider_label"]
                for row in self.store._conn.execute(
                    "SELECT DISTINCT provider_label FROM usage_events "
                    "WHERE provider_label IS NOT NULL AND provider_label != '' "
                    "ORDER BY provider_label"
                ).fetchall()
            ]
            sources = [
                row["source"]
                for row in self.store._conn.execute(
                    "SELECT DISTINCT source FROM usage_events "
                    "WHERE source IS NOT NULL AND source != '' ORDER BY source"
                ).fetchall()
            ]
            bounds = self.store._conn.execute(
                "SELECT MIN(ts) AS first_ts, MAX(ts) AS last_ts FROM usage_events"
            ).fetchone()
        return {
            "apps": apps,
            "cards": cards,
            "models": models,
            "providers": providers,
            "sources": sources,
            "first_ts": bounds["first_ts"] if bounds else None,
            "last_ts": bounds["last_ts"] if bounds else None,
            "ranges": list(RANGES.keys()),
            "default_range": DEFAULT_RANGE,
        }

    def sync(self, app_id: Optional[str] = None) -> Dict[str, Any]:
        if app_id not in (None, "") and not isinstance(app_id, str):
            raise ValueError("app_id must be a string")
        if self.home is None:
            return {
                "ok": True,
                "scanned_sessions": 0,
                "scanned_files": 0,
                "inserted": 0,
                "skipped_duplicates": 0,
                "skipped_invalid": 0,
                "sources": [],
                "app_id": app_id or None,
            }
        from .usage_scan import UsageScanner

        scanner = UsageScanner(
            self.store,
            self,
            home=Path(self.home),
            clock=self.clock,
        )
        return scanner.scan(app_id or None)


__all__ = ["DEFAULT_RANGE", "RANGES", "UsageService"]
