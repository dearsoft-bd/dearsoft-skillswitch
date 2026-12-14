"""dearsoft-skillsd — always-on background daemon for the DearSoft Zero-Token Skills Engine.

Extends the existing ``dearsoft-skills-engine`` (``hub.*``) with:
  * a warm, in-memory skill index served over a Unix socket (<10ms resolve_task)
  * authenticated REST + SSE control API and provider gateway on 127.0.0.1:8765 by default
  * an OS-Keyring-backed auth vault with headless encrypted fallback
  * a SQLite store for providers, app bindings, guard events and 0-token metrics
"""

from __future__ import annotations

__version__ = "0.1.0"

__all__ = ["__version__"]
