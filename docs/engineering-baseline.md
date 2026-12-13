# Engineering baseline for v1.8.0

## Source versions and licenses

- DearSoft SkillSwitch source is in `dearsoft-skillswitch-source/`, on branch `codex/v1.8.0-cc-switch-integration`. Baseline commit: `d0855abd08642134cd160145addc2e60ba0fd780` (2026-12-08). The original source checkout had an uncommitted `app/package.json` change to 1.7.8; it was retained in this isolated copy and then advanced to the requested 1.8.0 release.
- A packaged 1.7.9 DearSoft Debian build was also supplied in the parent `new-update` directory. It was preserved unchanged.
- CC Switch reference source is `cc-switch-v4.0.53-source/`, tag `v4.0.53`, commit `8f0a0e4d067040fb55416babf117e2ee35e5d48c`. The supplied AppImage is v4.0.46. CC Switch is MIT; DearSoft SkillSwitch is Apache-2.0. The CC Switch engine and source files were not copied into the product.

## Architecture and dependencies

- DearSoft desktop release: Electron 45, CommonJS main/preload, static HTML/CSS/JS renderer.
- DearSoft daemon: Python 3.10+, `http.server` REST/SSE service on loopback, SQLite store, adapters, provider registry, fallback router, OS Keyring with encrypted-file fallback.
- Existing provider schema: `providers`, `app_bindings`, `guard_events`, and `skill_usage_metrics`. Provider records hold metadata and Keyring references; raw API keys are kept in the Keyring or encrypted fallback vault.
- Existing provider router is zero-token first, then local, free, and paid fallback tiers. The 1.8.0 work adds protocol handling and saved provider sets without creating another router or provider database.
- The 1.8.0 daemon adds `configuration_profiles` and `daemon_settings` tables with idempotent `CREATE TABLE IF NOT EXISTS`. Existing tables and records are not rewritten at startup.
- Desktop dependencies remain the existing Electron/electron-builder packages. No new package dependency was added. CC Switch itself is a Tauri/React/Rust desktop app with a separate provider/config engine.

## Configuration and backup scope

- The Electron UI stores local application preferences in Electron `userData/settings.json`; existing built-in provider checks store their keys through Electron `safeStorage` when available. New entries are rejected when OS secure storage is unavailable. Existing legacy encoded entries are migrated to `safeStorage` when it becomes available.
- Daemon data defaults to `~/.local/share/dearsoft-skillswitch` (overridable with `DEARSOFT_SKILLSWITCH_HOME`); SQLite is `skillswitch.db`, and fallback vault is `vault.enc`.
- Only source-defined schemas and paths were recorded. Live user databases, provider credentials, and AI-tool configuration files were not read or changed.
- Baseline source archive: `backups/dearsoft-skillswitch-1.7.8-source-20261213.tar.gz` (14 MiB). It excludes `.git`, dependency trees, caches, and prior build outputs; the isolated source copy and the supplied 1.7.9 package remain available in `new-update`.
