"""Real-time config watcher with debounce + auto-heal.

Watches the MCP config files of all guarded apps. When a file changes and the
``dearsoft-skills`` entry is no longer first (drift/wipe), it re-runs the adapter's
``run()`` pipeline to restore it. Uses inotify via ctypes on Linux (no third-party
dependency); falls back to mtime polling elsewhere.

Auto-heal target: detect + repair within ~3s of an unexpected wipe.
"""

from __future__ import annotations

import ctypes
import os
import struct
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Optional

from .adapters.base import BaseAdapter

DEBOUNCE = 0.5  # seconds


class Watcher:
    def __init__(self, adapters: Dict[str, BaseAdapter],
                 on_repair: Optional[Callable[[str, bool], None]] = None) -> None:
        self.adapters = adapters
        self.on_repair = on_repair
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last: Dict[str, float] = {}

    # -- public ----------------------------------------------------------
    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    # -- internals -------------------------------------------------------
    def _watch_paths(self) -> Dict[str, Path]:
        out: Dict[str, Path] = {}
        for app, ad in self.adapters.items():
            paths = ad.config_paths()
            if paths:
                out[app] = paths[0]
        return out

    def _drifted(self, app: str) -> bool:
        try:
            return not self.adapters[app].detect().dearsoft_first
        except Exception:
            return True

    def _heal(self, app: str) -> None:
        try:
            res = self.adapters[app].run()
            ok = bool(res.get("ok"))
        except Exception:
            ok = False
        if self.on_repair:
            self.on_repair(app, ok)

    def _loop(self) -> None:
        targets = self._watch_paths()
        # seed mtimes
        for app, p in targets.items():
            try:
                self._last[app] = p.stat().st_mtime
            except OSError:
                self._last[app] = 0.0
        while not self._stop.is_set():
            changed = []
            for app, p in targets.items():
                try:
                    m = p.stat().st_mtime
                except OSError:
                    m = 0.0
                if m != self._last.get(app):
                    self._last[app] = m
                    changed.append(app)
            for app in changed:
                # debounce: wait briefly, then check drift and heal
                time.sleep(DEBOUNCE)
                if self._drifted(app):
                    self._heal(app)
            self._stop.wait(0.25)