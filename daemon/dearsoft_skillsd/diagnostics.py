"""Local network / IP diagnostics (M6e).

Read-only local checks used by the Settings diagnostics panel: hostname,
local interface addresses, loopback port availability (daemon/token gate/
desktop daemon/routing gateway), and proxy environment variables with
credentials masked. Public IP lookup is opt-in only and injected for tests.
"""

from __future__ import annotations

import ipaddress
import os
import socket
import sys
import time
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlsplit

DEFAULT_PORTS = [
    {"port": 8765, "label": "daemon (standalone)"},
    {"port": 8766, "label": "token gate"},
    {"port": 8768, "label": "desktop daemon"},
    {"port": 8790, "label": "routing gateway"},
]
PROXY_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")


def _default_addresses(hostname: str) -> List[str]:
    addresses: List[str] = []
    try:
        infos = socket.getaddrinfo(hostname, None, socket.AF_INET)
        for info in infos:
            ip = info[4][0]
            if ip and ip not in addresses:
                addresses.append(ip)
    except OSError:
        pass
    if "127.0.0.1" not in addresses:
        addresses.append("127.0.0.1")
    return addresses


def _default_probe(port: int) -> str:
    sock = None
    try:
        sock = socket.create_connection(("127.0.0.1", int(port)), timeout=0.2)
        return "open"
    except ConnectionRefusedError:
        return "closed"
    except socket.timeout:
        return "timeout"
    except OSError:
        return "error"
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def _default_external_fetcher() -> str:
    import urllib.request

    with urllib.request.urlopen("https://api.ipify.org", timeout=3) as response:
        return response.read(64).decode("ascii", "ignore").strip()


def mask_proxy_value(name: str, value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if name.upper() == "NO_PROXY":
        return text[:300]
    if "://" not in text:
        if "@" in text:
            return "***@" + text.rsplit("@", 1)[1][:200]
        return text[:200]
    try:
        parts = urlsplit(text)
    except ValueError:
        return "***"
    host = parts.hostname or ""
    if not host:
        return "***"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    auth = "***@" if (parts.username is not None or parts.password is not None) else ""
    port = f":{parts.port}" if parts.port else ""
    path = parts.path if parts.path not in ("", "/") else ""
    return f"{parts.scheme}://{auth}{host}{port}{path}"[:300]


class DiagnosticsService:
    def __init__(
        self,
        *,
        env: Optional[Dict[str, str]] = None,
        platform: Optional[str] = None,
        hostname_provider: Optional[Callable[[], str]] = None,
        addresses_provider: Optional[Callable[[str], List[str]]] = None,
        port_probe: Optional[Callable[[int], str]] = None,
        external_fetcher: Optional[Callable[[], str]] = None,
        ports: Optional[List[Dict[str, Any]]] = None,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self.env = dict(os.environ if env is None else env)
        self.platform = platform or sys.platform
        self.hostname_provider = hostname_provider or socket.gethostname
        self.addresses_provider = addresses_provider or _default_addresses
        self.port_probe = port_probe or _default_probe
        self.external_fetcher = external_fetcher or _default_external_fetcher
        self.ports = list(ports) if ports is not None else [dict(item) for item in DEFAULT_PORTS]
        self.clock = clock or time.time

    def _now(self) -> float:
        try:
            return float(self.clock())
        except Exception:  # noqa: BLE001
            return time.time()

    def _hostname(self) -> str:
        try:
            return str(self.hostname_provider() or "")[:255]
        except Exception:  # noqa: BLE001
            return ""

    def _addresses(self, hostname: str) -> List[str]:
        try:
            values = self.addresses_provider(hostname)
        except Exception:  # noqa: BLE001
            return []
        result: List[str] = []
        for item in values or []:
            text = str(item or "").strip()
            if not text or text in result:
                continue
            try:
                ipaddress.ip_address(text)
            except ValueError:
                continue
            result.append(text)
            if len(result) >= 32:
                break
        return result

    def _ports(self) -> List[Dict[str, Any]]:
        result: List[Dict[str, Any]] = []
        for item in self.ports:
            try:
                port = int(item.get("port"))
            except (TypeError, ValueError):
                continue
            if port <= 0 or port > 65535:
                continue
            try:
                state = str(self.port_probe(port))
            except Exception:  # noqa: BLE001
                state = "error"
            if state not in ("open", "closed", "timeout", "error"):
                state = "error"
            result.append(
                {
                    "port": port,
                    "label": str(item.get("label") or ""),
                    "state": state,
                }
            )
        return result

    def _proxies(self) -> List[Dict[str, Any]]:
        result: List[Dict[str, Any]] = []
        for key in PROXY_KEYS:
            raw = self.env.get(key)
            if raw is None:
                raw = self.env.get(key.lower())
            if raw is None or str(raw).strip() == "":
                continue
            result.append(
                {
                    "name": key,
                    "value": mask_proxy_value(key, raw),
                }
            )
        return result

    def network(self, external: bool = False) -> Dict[str, Any]:
        hostname = self._hostname()
        result: Dict[str, Any] = {
            "hostname": hostname,
            "platform": self.platform,
            "addresses": self._addresses(hostname),
            "ports": self._ports(),
            "proxies": self._proxies(),
            "external_checked": False,
            "public_ip": None,
            "public_ip_error": None,
            "checked_at": self._now(),
        }
        if external:
            result["external_checked"] = True
            try:
                raw = str(self.external_fetcher() or "").strip()
                address = ipaddress.ip_address(raw)
                result["public_ip"] = str(address)
            except ValueError:
                result["public_ip_error"] = "invalid_public_ip_response"
            except Exception as exc:  # noqa: BLE001
                message = str(exc) or exc.__class__.__name__
                result["public_ip_error"] = message[:160]
        return result


__all__ = ["DiagnosticsService", "DEFAULT_PORTS", "mask_proxy_value"]
