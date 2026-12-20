"""Application update checker (M6j).

Checks the configured GitHub repository for the latest release or version tag
and compares it with the running version. Network access is read-only and
injectable for tests; this does not download or install anything.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Optional, Tuple

CURRENT_VERSION = "1.8.2"
DEFAULT_REPO = "dearsoft-bd/dearsoft-skillswitch"
VERSION_RE = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
MAX_BODY_BYTES = 512 * 1024


def parse_version(text: Any) -> Optional[Tuple[int, int, int]]:
    match = VERSION_RE.search(str(text or ""))
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def _clean_version(text: Any) -> str:
    value = str(text or "").strip()
    if value[:1] in ("v", "V"):
        value = value[1:]
    return value


def _default_fetcher(url: str) -> Tuple[int, bytes]:
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "DearSoft-SkillSwitch-UpdateCheck",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return int(response.status), response.read(MAX_BODY_BYTES)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read(MAX_BODY_BYTES)
        except Exception:  # noqa: BLE001
            body = b""
        return int(exc.code), body


class UpdateService:
    def __init__(
        self,
        *,
        current_version: str = CURRENT_VERSION,
        repo: str = DEFAULT_REPO,
        fetcher: Optional[Callable[[str], Tuple[int, bytes]]] = None,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self.current_version = _clean_version(current_version) or CURRENT_VERSION
        self.repo = str(repo or DEFAULT_REPO)
        self.fetcher = fetcher or _default_fetcher
        self.clock = clock or time.time

    def _now(self) -> float:
        try:
            return float(self.clock())
        except Exception:  # noqa: BLE001
            return time.time()

    def _fetch_json(self, url: str) -> Tuple[Optional[int], Any]:
        try:
            result = self.fetcher(url)
        except Exception:  # noqa: BLE001
            return None, None
        if not isinstance(result, tuple) or len(result) < 2:
            return None, None
        status, body = result[0], result[1]
        try:
            status = int(status)
        except (TypeError, ValueError):
            return None, None
        if isinstance(body, (bytes, bytearray)):
            text = bytes(body[:MAX_BODY_BYTES]).decode("utf-8", errors="replace")
        else:
            text = str(body or "")
        if status != 200:
            return status, None
        try:
            return status, json.loads(text) if text.strip() else None
        except ValueError:
            return status, None

    def _base(self) -> str:
        return f"https://api.github.com/repos/{self.repo}"

    def check(self) -> Dict[str, Any]:
        base = self._base()
        latest_tag = ""
        source = ""
        release_name = ""
        published_at = None
        release_url = ""
        download_url = None
        asset_name = None
        status, payload = self._fetch_json(base + "/releases/latest")
        if status == 200 and isinstance(payload, dict):
            tag = payload.get("tag_name") or payload.get("name") or ""
            if parse_version(tag):
                latest_tag = str(tag)
                source = "release"
                release_name = str(payload.get("name") or tag)
                published_at = payload.get("published_at")
                release_url = str(payload.get("html_url") or "")
                assets = payload.get("assets")
                if isinstance(assets, list) and assets and isinstance(assets[0], dict):
                    download_url = assets[0].get("browser_download_url")
                    asset_name = assets[0].get("name")
        if not latest_tag:
            status_tags, tags = self._fetch_json(base + "/tags?per_page=30")
            if status_tags == 200 and isinstance(tags, list):
                best = None
                best_tuple = None
                for item in tags:
                    if not isinstance(item, dict):
                        continue
                    name = str(item.get("name") or "")
                    parsed = parse_version(name)
                    if parsed and (best_tuple is None or parsed > best_tuple):
                        best_tuple = parsed
                        best = name
                if best:
                    latest_tag = best
                    source = "tags"
                    release_name = best
                    release_url = f"https://github.com/{self.repo}/releases/tag/{best}"
        current_tuple = parse_version(self.current_version) or (0, 0, 0)
        result: Dict[str, Any] = {
            "ok": True,
            "current_version": self.current_version,
            "latest_version": "",
            "update_available": False,
            "up_to_date": True,
            "source": source or "none",
            "release_name": "",
            "published_at": None,
            "release_url": "",
            "download_url": None,
            "asset_name": None,
            "repo": self.repo,
            "checked_at": self._now(),
        }
        if not latest_tag:
            if (
                status != 200
                and status_tags != 200
                and status != 404
                and status_tags != 404
            ):
                result["ok"] = False
                result["error"] = "update_check_failed"
                result["detail"] = (
                    "Could not reach GitHub."
                    if status is None and status_tags is None
                    else f"GitHub returned HTTP {status_tags or status}."
                )
                result["up_to_date"] = False
                return result
            result["ok"] = False
            result["error"] = "no_releases"
            result["detail"] = "No releases or version tags found."
            result["up_to_date"] = False
            return result
        latest_tuple = parse_version(latest_tag) or (0, 0, 0)
        update_available = latest_tuple > current_tuple
        result.update(
            {
                "latest_version": _clean_version(latest_tag),
                "update_available": update_available,
                "up_to_date": not update_available,
                "release_name": release_name or latest_tag,
                "published_at": published_at,
                "release_url": release_url,
                "download_url": download_url,
                "asset_name": asset_name,
            }
        )
        return result


__all__ = ["UpdateService", "parse_version", "CURRENT_VERSION", "DEFAULT_REPO"]
