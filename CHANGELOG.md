# Changelog

## 1.8.2 — 2026-12-18

### Fixed

- Provider-store navigation now opens Provider routing, Configuration profiles, and Usage directly, or guides the user to connect the local profile first.
- Configuration profiles now save and restore the connection mode, failover queue, aggregation roster, and selected provider together with the provider/model set.
- Routing mode now switches to a fallback provider's default model when that provider does not advertise the requested model.
- Paid-provider budget caps are enforced consistently by both the fallback router and the local provider gateway.

## 1.8.1 — 2026-12-14

### Added

- A visible navigation bar for Dashboard, Provider routing, Configuration profiles, and Usage.
- Direct, Routing, and Aggregation connection modes for the authenticated local provider gateway.
- A persistent failover queue with move-up/move-down ordering.
- Aggregated model IDs in the form `dearsoft/<provider-id>/<model-id>`.
- OpenAI-compatible Chat Completions and Anthropic Messages gateway endpoints on loopback port 8768.
- Local gateway access keys generated in memory and shown only after the provider store is unlocked.
- The desktop app starts the packaged provider daemon and asks before paid-provider requests when Token gate is enabled.

### Improved

- Routing mode tries providers in saved queue order and retries after upstream connection failures, 408, 401, 403, 429, or 5xx responses.
- The Debian package includes the daemon source and requires Python 3.
- The token permission service remains available while the gate is off and approves requests according to that explicit setting.

### Compatibility and limitations

- The gateway is global, not configured separately for each AI client. Set a supported client's base URL to `http://127.0.0.1:8768/v1` and use the local gateway key.
- Aggregation model IDs must use the `dearsoft/<provider-id>/<model-id>` form. Aggregation does not provide failover.
- Provider credentials remain in the existing vault. The generated gateway key is held in daemon memory and changes when the daemon restarts.
- The gateway buffers each upstream response before returning it; it does not provide live token streaming or per-provider circuit-breaker health.
- Provider token totals and costs are still unavailable and are not estimated.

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
