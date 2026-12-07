# DearSoft SkillSwitch

A CC-Switch-style desktop + tray application with an authenticated, always-on
background daemon (`dearsoft-skillsd`) that keeps the **DearSoft Zero-Token Skills
Engine** running 24/7, routes API providers safely, and auto-configures & protects
VS Code and every AI interface so the Skills Engine always executes **first**.

See [work.md](./work.md) for the full master blueprint.

## Status

| Phase | Scope | State |
|---|---|---|
| 0 | Engine & guard recovery | Done (upstream) |
| 1 | Always-on daemon, auth vault, warm index, SQLite store, REST/SSE API | **Implemented + tested** |
| 2 | Real-time watchdog + hardened per-app adapters (backup/rollback/auto-heal) | **Implemented + tested** |
| 3 | API provider registry, keyring storage, health probe, 5-tier fallback router, exporters | **Implemented + tested** |
| 4 | Tauri v2 desktop + tray UI | Scaffolded |
| 5 | Packaging (.deb/.AppImage) + E2E | Pending |

## Layout

```
daemon/                 # Python background service (extends dearsoft-skills-engine)
  dearsoft_skillsd/
    app.py              # REST + SSE control API (127.0.0.1:8765)
    auth_vault.py       # login sessions + OS Keyring + AES-256-GCM headless fallback
    index_cache.py      # warm in-memory index + Unix-socket RPC (<10ms resolve_task)
    mcp_shim.py         # stdio shim: warm socket first, cold-load fallback
    store.py            # SQLite: providers, app_bindings, guard_events, metrics
    watcher.py          # config drift watcher with debounce + auto-heal
    adapters/           # per-app detect/backup/enforce/verify/rollback
    providers/          # registry, 5-tier fallback router, exporters
  tests/                # Phase 1-3 tests (pytest)
desktop/                # Tauri v2 (Rust shell + tray + React/TS UI)
packaging/              # systemd units + install.sh
```

## Run the daemon

```bash
cd daemon
pip install -e .            # optional extras: [keyring], [crypto], [watch]
dearsoft-skillsd            # serves 127.0.0.1:8765 + warm socket
```

Or install as a user service:

```bash
packaging/scripts/install.sh
```

## Test

```bash
cd daemon
python3 -m pytest tests/ -q
```

## API (127.0.0.1:8765)

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/auth/login` | — | issue `sess_...` bearer token |
| GET | `/api/guard/status` | — | engine + per-app guard status |
| POST | `/api/guard/enforce` | Bearer | enforce dearsoft-skills-first |
| POST | `/api/guard/rollback` | Bearer | restore last backup |
| GET | `/api/metrics/savings` | — | 0-token savings summary |
| GET/POST | `/api/providers` | Bearer (POST) | list / upsert provider |
| POST | `/api/providers/{id}/test` | Bearer | live latency/auth probe |
| GET | `/api/events/stream` | — | SSE guard-event stream |

## Design invariants

- **Zero-token first**: `resolve_task` runs before any paid provider.
- **Secrets never in git/SQLite**: provider keys live only in the OS Keyring.
- **Self-healing**: config wipe auto-repairs within ~3s; verify failure → auto-rollback.
- **Zero mandatory deps**: keyring / cryptography / watchdog are optional.

## Desktop app (`app/`)

A standalone Electron application, separate from DearSoft AI:
own app id `com.dearsoft.skillswitch`, own install path and installer.

- Enforces `dearsoft-skills` first in the MCP configs of VS Code (all profiles),
  Claude Code, Codex, Gemini, Copilot, OpenCode and Hermes, with backups,
  verification, restore and a 5-second auto-heal watcher.
- Skills engine connect/disconnect, auto-update pulled from
  `dearsoft-bd/dearsoft-skills-private`, and import-skill-by-URL.
- Token permission gate: AI tools ask 127.0.0.1:8766 before spending tokens;
  requests appear as notifications and require an explicit approve/deny.
- Provider checks (NVIDIA NIM, OpenRouter, Antigravity CLI) and an uninstall
  path that restores every config from backup.

Build:

```bash
cd app
npm install
npm run build:linux   # .deb + AppImage
npm run build:win     # NSIS setup + portable (cross-builds with wine)
```

## License

Apache License 2.0 — see [LICENSE](./LICENSE). Copyright 2026 DearSoft
(Dhaka, Bangladesh). Attribution notices are in [NOTICE](./NOTICE).
