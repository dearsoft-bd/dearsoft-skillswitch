# Changelog

## 1.8.0 — 2026-12-13

### Added

- Provider profile management in the DearSoft SkillSwitch desktop app, backed by the existing SQLite provider store and daemon vault.
- Provider profile validation, model metadata editing, connection checks, deletion, and secret-free JSON import/export.
- Provider duplication that copies settings but deliberately leaves credentials behind.
- Configuration snapshots that save and restore an enabled provider/model set atomically through the existing SQLite store.
- Import/export for configuration snapshots, also without API keys or Keyring references.
- Authenticated daemon endpoints for provider deletion, test-by-GET, profile export, and profile import. Existing list and POST routes remain available.
- Provider profile management tests covering secret preservation, validation, local endpoints, and deletion.
- Quick provider/model selection that keeps other enabled providers available for fallback, plus a one-click return to automatic selection.
- Provider model discovery now adds returned model IDs to the saved profile.
- Provider call activity totals and provider breakdown for the last 30 days; token and cost tracking remain explicitly unavailable.
- GitHub Actions release workflow for Windows, macOS, and Linux desktop artifacts on version tags.

### Improved

- Provider edits preserve a saved key when the API key field is left blank. Clearing or replacing a key is explicit.
- The selected provider is tried after local skill and local-model tiers and before automatic remote provider selection.
- Restoring a snapshot changes which existing providers are enabled and restores their model settings. Credentials stay in the vault.
- Provider endpoints require HTTPS, except HTTP on loopback. Profile IDs, models, budgets, timeouts, and app bindings are validated.
- Anthropic-compatible and Gemini-compatible profile probes and fallback requests use their protocol-specific paths and headers.
- Vault fallback files now live under the configured vault directory, which keeps test vaults and custom homes isolated.
- Updated the desktop palette to DearSoft purple and blue, added responsive profile cards, and honors reduced-motion settings.

### Compatibility and limitations

- The daemon creates two additive SQLite tables for configuration snapshots and the selected snapshot. Existing provider, binding, usage, and guard-event data remains in place.
- Export files contain provider metadata only. API keys stay in the daemon vault and must be entered again on another machine.
- This release does not add CC Switch's account login systems, routing proxy, subscription/quota integrations, or its application-specific config engines.
- Provider/model activation across target AI applications and full database-file backup/restore are not included in this release.
