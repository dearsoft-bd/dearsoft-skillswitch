"use strict";

// Settings page: daemon connection, general settings, feature flags, per-app
// config directory overrides and database backups.

const { escapeHtml } = require("./sidebar");
const { createDaemonClient } = require("./api");
const { friendlyError, isSessionError } = require("./app_page");

const THEME_OPTIONS = [
  { id: "system", label: "System" },
  { id: "light", label: "Light" },
  { id: "dark", label: "Dark" },
];

const LANGUAGE_OPTIONS = [
  { id: "en", label: "English" },
  { id: "bn", label: "বাংলা" },
  { id: "zh-CN", label: "简体中文" },
  { id: "zh-TW", label: "繁體中文" },
  { id: "ja", label: "日本語" },
  { id: "ko", label: "한국어" },
  { id: "tr", label: "Türkçe" },
  { id: "ru", label: "Русский" },
  { id: "de", label: "Deutsch" },
];

const BACKUP_INTERVAL_OPTIONS = [
  { id: 0, label: "Off" },
  { id: 6, label: "Every 6 hours" },
  { id: 12, label: "Every 12 hours" },
  { id: 24, label: "Every 24 hours" },
  { id: 48, label: "Every 48 hours" },
  { id: 168, label: "Every week" },
];

const SETTING_TOGGLES = [
  { key: "close_to_tray", label: "Close to tray", hint: "Keep Skill Switch resident in the tray." },
  { key: "launch_at_startup", label: "Launch at startup" },
  { key: "silent_start", label: "Silent start" },
  { key: "auto_update_check", label: "Automatic update checks" },
  { key: "record_request_usage", label: "Record request usage" },
  { key: "usage_scripts_enabled", label: "Usage scripts" },
  { key: "accounts_enabled", label: "Accounts" },
  { key: "project_switcher_enabled", label: "Project switcher" },
];

const FLAG_LABELS = {
  gateway_v2: "Gateway v2",
  accounts: "Accounts",
  mcp_center: "MCP center",
  prompts: "Prompts",
  sessions: "Sessions",
  usage_v2: "Usage v2",
  cloud_sync: "Cloud sync",
  deep_links: "Deep links",
  plugins: "Plugins",
  projects: "Projects",
  tools_manager: "Tools manager",
  theme_i18n: "Theme and i18n",
};

function chip(text, cls) {
  const suffix = cls ? ` ${cls}` : "";
  return `<span class="chip${suffix}">${escapeHtml(text)}</span>`;
}

function formatBytes(value) {
  const bytes = Number(value);
  if (!Number.isFinite(bytes) || bytes < 0) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatTime(seconds) {
  const value = Number(seconds);
  if (!Number.isFinite(value)) return "";
  try {
    return new Date(value * 1000).toLocaleString();
  } catch (error) {
    return "";
  }
}

function readControl(form, name) {
  if (!form) return null;
  try {
    if (form.elements && typeof form.elements.namedItem === "function") {
      const item = form.elements.namedItem(name);
      if (item) return item;
    }
    if (typeof form.querySelector === "function") {
      return form.querySelector(`[name="${name}"]`);
    }
  } catch (error) {
    return null;
  }
  return null;
}

function readNamedValue(form, name) {
  const element = readControl(form, name);
  if (element && typeof element.value === "string") return element.value;
  return "";
}

function readChecked(form, name) {
  const element = readControl(form, name);
  return Boolean(element && element.checked);
}

function datasetValue(element, key) {
  if (!element) return "";
  if (element.dataset && element.dataset[key] != null) return element.dataset[key];
  if (typeof element.getAttribute === "function") {
    const attr = "data-" + key.replace(/[A-Z]/g, (match) => `-${match.toLowerCase()}`);
    return element.getAttribute(attr) || "";
  }
  return "";
}

function makeSettingsPageState() {
  return {
    loading: false,
    error: "",
    notice: "",
    connection: {
      connected: false,
      reachable: false,
      checking: false,
      loggingIn: false,
      profile: "default",
      error: "",
    },
    settings: null,
    featureFlags: null,
    apps: [],
    appEdits: {},
    appOptionsText: {},
    busy: {},
    backups: [],
    backupLabel: "",
    saving: false,
    confirmBackupDelete: null,
    confirmBackupRestore: null,
    universal: {
      loading: false,
      error: "",
      providers: [],
      presets: [],
      confirmDeleteId: null,
      editor: null,
    },
    icons: {
      loading: false,
      error: "",
      icons: [],
      builtin: [],
      uploadName: "",
      uploadDataUrl: "",
      uploadError: "",
      uploading: false,
      renameId: null,
      renameName: "",
      confirmDeleteId: null,
    },
    routing: {
      loading: false,
      error: "",
      status: null,
      config: null,
      saving: false,
      starting: false,
      stopping: false,
      rotating: false,
      switchingDirect: false,
      confirmSwitchDirect: false,
    },
    diagnostics: {
      loading: false,
      externalLoading: false,
      error: "",
      externalError: "",
      data: null,
    },
    updates: {
      loading: false,
      error: "",
      data: null,
    },
  };
}

function makeNewUniversalForm() {
  return {
    name: "",
    provider_type: "custom_gateway",
    base_url: "",
    api_key: "",
    clear_api_key: false,
    website_url: "",
    icon: "",
    icon_color: "",
    notes: "",
    sync: true,
    has_credential: false,
    apps: { claude: true, codex: true, gemini: true },
    models: {
      claude: {
        model: "claude-sonnet-4-5",
        haikuModel: "claude-haiku-4-5",
        sonnetModel: "claude-sonnet-4-5",
        opusModel: "claude-opus-4-1",
        fableModel: "",
      },
      codex: { model: "gpt-5", reasoningEffort: "medium" },
      gemini: { model: "gemini-2.5-pro" },
    },
  };
}

function universalFormFromProvider(provider) {
  const p = provider || {};
  const apps = p.apps || {};
  const models = p.models || {};
  const claude = models.claude || {};
  const codex = models.codex || {};
  const gemini = models.gemini || {};
  return {
    name: p.name || "",
    provider_type: p.provider_type || "custom_gateway",
    base_url: p.base_url || "",
    api_key: "",
    clear_api_key: false,
    website_url: p.website_url || "",
    icon: p.icon || "",
    icon_color: p.icon_color || "",
    notes: p.notes || "",
    sync: true,
    has_credential: Boolean(p.has_credential),
    apps: {
      claude: apps.claude !== false,
      codex: apps.codex !== false,
      gemini: apps.gemini !== false,
    },
    models: {
      claude: {
        model: claude.model || "",
        haikuModel: claude.haikuModel || "",
        sonnetModel: claude.sonnetModel || "",
        opusModel: claude.opusModel || "",
        fableModel: claude.fableModel || "",
      },
      codex: {
        model: codex.model || "",
        reasoningEffort: codex.reasoningEffort || "",
      },
      gemini: { model: gemini.model || "" },
    },
  };
}

function collectUniversalForm(formEl) {
  const form = {
    name: readNamedValue(formEl, "name").trim(),
    provider_type: readNamedValue(formEl, "provider_type").trim() || "custom_gateway",
    base_url: readNamedValue(formEl, "base_url").trim(),
    api_key: readNamedValue(formEl, "api_key"),
    clear_api_key: readChecked(formEl, "clear_api_key"),
    website_url: readNamedValue(formEl, "website_url").trim(),
    icon: readNamedValue(formEl, "icon").trim(),
    icon_color: readNamedValue(formEl, "icon_color").trim(),
    notes: readNamedValue(formEl, "notes").trim(),
    sync: readChecked(formEl, "sync"),
    apps: {
      claude: readChecked(formEl, "app_claude"),
      codex: readChecked(formEl, "app_codex"),
      gemini: readChecked(formEl, "app_gemini"),
    },
    models: {
      claude: {
        model: readNamedValue(formEl, "claude_model").trim(),
        haikuModel: readNamedValue(formEl, "claude_haikuModel").trim(),
        sonnetModel: readNamedValue(formEl, "claude_sonnetModel").trim(),
        opusModel: readNamedValue(formEl, "claude_opusModel").trim(),
        fableModel: readNamedValue(formEl, "claude_fableModel").trim(),
      },
      codex: {
        model: readNamedValue(formEl, "codex_model").trim(),
        reasoningEffort: readNamedValue(formEl, "codex_reasoningEffort").trim(),
      },
      gemini: { model: readNamedValue(formEl, "gemini_model").trim() },
    },
  };
  return form;
}

function buildUniversalPayload(form, options) {
  const opts = options || {};
  const isNew = Boolean(opts.isNew);
  const f = form || {};
  const name = String(f.name == null ? "" : f.name).trim();
  if (!name) return { ok: false, error: "Universal provider name is required." };
  const baseUrl = String(f.base_url == null ? "" : f.base_url).trim();
  if (!baseUrl) return { ok: false, error: "Base URL is required." };
  if (!/^https?:\/\//i.test(baseUrl)) {
    return { ok: false, error: "Base URL must start with http:// or https://." };
  }
  const appsRaw = f.apps || {};
  const apps = {
    claude: Boolean(appsRaw.claude),
    codex: Boolean(appsRaw.codex),
    gemini: Boolean(appsRaw.gemini),
  };
  if (!apps.claude && !apps.codex && !apps.gemini) {
    return { ok: false, error: "Select at least one app to sync." };
  }
  const iconColor = String(f.icon_color == null ? "" : f.icon_color).trim();
  if (iconColor && !/^#[0-9A-Fa-f]{3,8}$/.test(iconColor)) {
    return { ok: false, error: "Icon color must be a hex color such as #00A67E." };
  }
  const websiteUrl = String(f.website_url == null ? "" : f.website_url).trim();
  if (websiteUrl && !/^https?:\/\//i.test(websiteUrl)) {
    return { ok: false, error: "Website URL must start with http:// or https://." };
  }
  const modelsRaw = f.models || {};
  const cleanModels = (source, fields) => {
    const result = {};
    const src = source || {};
    for (const field of fields) {
      const value = String(src[field] == null ? "" : src[field]).trim();
      result[field] = value;
    }
    return result;
  };
  const models = {
    claude: cleanModels(modelsRaw.claude, [
      "model",
      "haikuModel",
      "sonnetModel",
      "opusModel",
      "fableModel",
    ]),
    codex: cleanModels(modelsRaw.codex, ["model", "reasoningEffort"]),
    gemini: cleanModels(modelsRaw.gemini, ["model"]),
  };
  const payload = {
    name,
    provider_type: String(f.provider_type || "custom_gateway").trim() || "custom_gateway",
    base_url: baseUrl,
    website_url: websiteUrl,
    icon: String(f.icon || "").trim() || null,
    icon_color: iconColor || null,
    notes: String(f.notes || ""),
    apps,
    models,
    sync: Boolean(f.sync),
  };
  if (isNew) {
    const apiKey = String(f.api_key || "").trim();
    if (apiKey) payload.api_key = apiKey;
    if (f.sync === undefined) payload.sync = true;
  } else {
    const apiKey = String(f.api_key || "").trim();
    if (f.clear_api_key) payload.api_key = "";
    else if (apiKey) payload.api_key = apiKey;
  }
  return { ok: true, payload };
}

function renderConnectPanel(connection) {
  const c = connection || {};
  return [
    '<div class="connect-panel">',
    "  <h3>Connect to the local daemon</h3>",
    '  <p class="muted">Settings, app directories, backups, universal providers and icons are served by the local DearSoft daemon on 127.0.0.1:8768.</p>',
    c.error ? `  <div class="banner banner-error">${escapeHtml(c.error)}</div>` : "",
    '  <form data-form="login" class="connect-form">',
    `    <label>Profile<input name="profile" value="${escapeHtml(c.profile || "default")}" maxlength="64" /></label>`,
    '    <label>Secret<input name="secret" type="password" autocomplete="off" maxlength="4096" required /></label>',
    `    <button type="submit" class="btn btn-primary"${c.loggingIn ? " disabled" : ""}>${c.loggingIn ? "Connecting…" : "Connect"}</button>`,
    "  </form>",
    "</div>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderGeneralSection(state) {
  const s = state.settings;
  if (!s) return "";
  const selectOptions = (options, selected) =>
    options
      .map(
        (item) =>
          `<option value="${escapeHtml(item.id)}"${String(item.id) === String(selected) ? " selected" : ""}>${escapeHtml(item.label)}</option>`
      )
      .join("");
  const toggles = SETTING_TOGGLES.map(
    (field) =>
      `<label class="pref-row"><input type="checkbox" name="${field.key}"${s[field.key] ? " checked" : ""}${state.saving ? " disabled" : ""} /><span><strong>${escapeHtml(field.label)}</strong>${field.hint ? `<small>${escapeHtml(field.hint)}</small>` : ""}</span></label>`
  ).join("\n");
  return [
    '<section class="settings-section">',
    '  <div class="prefs-head"><h3>General</h3><span class="muted">Stored in local daemon settings.</span></div>',
    '  <form data-form="settings" class="editor-form">',
    '    <div class="form-grid">',
    `      <label>Theme<select name="theme">${selectOptions(THEME_OPTIONS, s.theme || "system")}</select></label>`,
    `      <label>Language<select name="language">${selectOptions(LANGUAGE_OPTIONS, s.language || "en")}</select></label>`,
    `      <label>Preferred terminal<input name="preferred_terminal" value="${escapeHtml(s.preferred_terminal || "")}" maxlength="500" /></label>`,
    `      <label>Backup interval<select name="backup_auto_interval_hours">${selectOptions(BACKUP_INTERVAL_OPTIONS, s.backup_auto_interval_hours != null ? s.backup_auto_interval_hours : 0)}</select></label>`,
    `      <label>Backup retention (3–50)<input name="backup_retention" type="number" min="3" max="50" value="${escapeHtml(s.backup_retention != null ? s.backup_retention : 10)}" /></label>`,
    "    </div>",
    `    <div class="prefs-grid">${toggles}</div>`,
    '    <div class="modal-actions"><button type="submit" class="btn btn-primary">Save settings</button></div>',
    "  </form>",
    "</section>",
  ].join("\n");
}

function renderFlagsSection(state) {
  const flags = state.featureFlags || {};
  const keys = Object.keys(flags);
  const rows = keys
    .map(
      (name) =>
        `<label class="pref-row"><input type="checkbox" data-flag="${escapeHtml(name)}"${flags[name] ? " checked" : ""} /><span><strong>${escapeHtml(FLAG_LABELS[name] || name)}</strong><small>${escapeHtml(name)}</small></span></label>`
    )
    .join("\n");
  return [
    '<section class="settings-section">',
    '  <div class="prefs-head"><h3>Feature flags</h3><span class="muted">Opt-in switches for roadmap features.</span></div>',
    keys.length ? `<div class="prefs-grid">${rows}</div>` : '<p class="muted">No feature flags reported.</p>',
    "</section>",
  ].join("\n");
}

function renderAppsSection(state) {
  const apps = Array.isArray(state.apps) ? state.apps : [];
  const rows = apps
    .map((app) => {
      const hasEdit = Object.prototype.hasOwnProperty.call(state.appEdits, app.id);
      const editValue = hasEdit ? state.appEdits[app.id] : app.config_dir || "";
      const hasOptionsEdit = Object.prototype.hasOwnProperty.call(
        state.appOptionsText || {},
        app.id
      );
      const optionsText = hasOptionsEdit
        ? state.appOptionsText[app.id]
        : JSON.stringify(app.options || {}, null, 2);
      const files = Array.isArray(app.config_files) ? app.config_files : [];
      const present = files.filter((file) => file && file.exists).length;
      const fileText = files.length ? `${present}/${files.length} files present` : "";
      const busy = state.busy[`app:${app.id}`] ? " disabled" : "";
      return [
        `<div class="app-dir-row" data-app-row="${escapeHtml(app.id)}">`,
        `  <div class="app-dir-head"><strong>${escapeHtml(app.label || app.id)}</strong>${app.installed ? chip("installed") : chip("not detected", "chip-muted")}${app.config_dir_overridden ? chip("custom dir", "chip-active") : ""}${fileText ? ` <span class="muted">${escapeHtml(fileText)}</span>` : ""}</div>`,
        `  <div class="app-dir-input"><input data-app-dir="${escapeHtml(app.id)}" value="${escapeHtml(editValue)}" /><button class="btn btn-small" type="button" data-action="save-app-dir" data-app="${escapeHtml(app.id)}"${busy}>Save dir</button><button class="btn btn-small" type="button" data-action="reset-app-dir" data-app="${escapeHtml(app.id)}"${busy}>Reset to default</button></div>`,
        `  <div class="muted config-path">Default: ${escapeHtml(app.default_config_dir || "")}</div>`,
        `  <details class="app-options"><summary>Per-app options (JSON)</summary><textarea data-app-options="${escapeHtml(app.id)}" rows="4">${escapeHtml(optionsText)}</textarea><div class="provider-actions"><button class="btn btn-small" type="button" data-action="save-app-options" data-app="${escapeHtml(app.id)}"${busy}>Save options</button></div></details>`,
        "</div>",
      ].join("\n");
    })
    .join("\n");
  return [
    '<section class="settings-section">',
    '  <div class="prefs-head"><h3>App config directories</h3><span class="muted">Override where each app reads its config (absolute path or ~/…).</span></div>',
    rows ? `<div class="app-dir-list">${rows}</div>` : '<p class="muted">No apps reported.</p>',
    "</section>",
  ].join("\n");
}

function renderBackupsSection(state) {
  const backups = Array.isArray(state.backups) ? state.backups : [];
  const rows = backups.length
    ? backups
        .map((backup) => {
          const label = backup.meta && backup.meta.label ? backup.meta.label : backup.kind || "backup";
          const deleteLabel = state.confirmBackupDelete === backup.id ? "Confirm delete" : "Delete";
          const restoreLabel = state.confirmBackupRestore === backup.id ? "Confirm restore" : "Restore";
          const busy = state.busy[`backup:${backup.id}`] ? " disabled" : "";
          return `<div class="backup-row"><div class="backup-info"><strong>${escapeHtml(backup.name || backup.id)}</strong> ${chip(label, "chip-muted")}${backup.exists === false ? ` ${chip("missing", "chip-muted")}` : ""}<span class="muted">${escapeHtml(formatBytes(backup.size_bytes))} · ${escapeHtml(formatTime(backup.created_at))}</span></div><div class="provider-actions"><button class="btn btn-small" type="button" data-action="restore-backup" data-backup="${escapeHtml(backup.id)}"${busy}>${escapeHtml(restoreLabel)}</button><button class="btn btn-small btn-danger" type="button" data-action="delete-backup" data-backup="${escapeHtml(backup.id)}"${busy}>${escapeHtml(deleteLabel)}</button></div></div>`;
        })
        .join("\n")
    : '<p class="muted">No backups yet.</p>';
  return [
    '<section class="settings-section">',
    '  <div class="prefs-head"><h3>Database backups</h3><span class="muted">SQLite snapshots stored locally in the daemon data directory.</span></div>',
    '  <form data-form="backup-create" class="backup-form">',
    `    <input name="label" data-backup-label placeholder="Backup label (optional)" maxlength="32" value="${escapeHtml(state.backupLabel || "")}" />`,
    `    <button type="submit" class="btn btn-primary"${state.busy["backup:create"] ? " disabled" : ""}>Create backup</button>`,
    "  </form>",
    `  <div class="backup-list">${rows}</div>`,
    "</section>",
  ].join("\n");
}

function renderUniversalSection(state) {
  const u = state.universal || {};
  const providers = Array.isArray(u.providers) ? u.providers : [];
  const rows = providers
    .map((provider) => {
      const apps = provider.apps || {};
      const appChips = ["claude", "codex", "gemini"]
        .filter((app) => apps[app])
        .map((app) => chip(app, "chip-active"))
        .join(" ");
      const confirmDelete = u.confirmDeleteId === provider.id;
      const busy = (key) => (state.busy[`universal:${provider.id}:${key}`] ? " disabled" : "");
      return [
        `<div class="universal-row" data-universal-id="${escapeHtml(provider.id)}">`,
        `  <div class="universal-info"><strong>${escapeHtml(provider.name)}</strong> ${chip(provider.provider_type || "custom")} ${provider.has_credential ? chip("vault key", "chip-muted") : chip("no key", "chip-muted")} ${appChips}<span class="muted">${escapeHtml(provider.base_url || "")}</span></div>`,
        `  <div class="provider-actions"><button class="btn btn-small" type="button" data-action="universal-edit" data-universal="${escapeHtml(provider.id)}">Edit</button><button class="btn btn-small" type="button" data-action="universal-sync" data-universal="${escapeHtml(provider.id)}"${busy("sync")}>Sync</button><button class="btn btn-small" type="button" data-action="universal-duplicate" data-universal="${escapeHtml(provider.id)}"${busy("duplicate")}>Duplicate</button><button class="btn btn-small btn-danger" type="button" data-action="universal-delete" data-universal="${escapeHtml(provider.id)}"${busy("delete")}>${confirmDelete ? "Confirm delete" : "Delete"}</button></div>`,
        "</div>",
      ].join("\n");
    })
    .join("\n");
  return [
    '<section class="settings-section universal-section">',
    '  <div class="prefs-head"><h3>Universal providers</h3><span class="muted">One shared provider synced into Claude Code, Codex and Gemini cards.</span><button class="btn btn-small btn-primary" type="button" data-action="universal-new">Add universal provider</button></div>',
    u.error ? `  <div class="banner banner-error">${escapeHtml(u.error)}</div>` : "",
    rows ? `<div class="universal-list">${rows}</div>` : '<p class="muted">No universal providers yet.</p>',
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderUniversalModal(state) {
  const u = state.universal || {};
  const editor = u.editor;
  if (!editor) return "";
  const form = editor.form || {};
  const isNew = editor.mode === "create";
  const typeOptions = ["custom_gateway", "newapi"];
  if (form.provider_type && typeOptions.indexOf(form.provider_type) === -1) {
    typeOptions.push(form.provider_type);
  }
  const typeLabels = { custom_gateway: "Custom Gateway", newapi: "NewAPI" };
  const providerTypeSelect = typeOptions
    .map(
      (value) =>
        `<option value="${escapeHtml(value)}"${value === (form.provider_type || "custom_gateway") ? " selected" : ""}>${escapeHtml(typeLabels[value] || value)}</option>`
    )
    .join("");
  const appCheckbox = (key, label) =>
    `<label class="pref-row"><input type="checkbox" name="app_${key}"${form.apps && form.apps[key] ? " checked" : ""} /><span><strong>${escapeHtml(label)}</strong></span></label>`;
  const inputField = (name, label, value, attrs) =>
    `<label>${escapeHtml(label)}<input name="${name}" value="${escapeHtml(value || "")}"${attrs || ""} /></label>`;
  const claude = form.models && form.models.claude ? form.models.claude : {};
  const codex = form.models && form.models.codex ? form.models.codex : {};
  const gemini = form.models && form.models.gemini ? form.models.gemini : {};
  const clearApiRow =
    !isNew && form.has_credential
      ? `<label class="pref-row"><input type="checkbox" name="clear_api_key"${form.clear_api_key ? " checked" : ""} /><span><strong>Clear stored API key</strong></span></label>`
      : "";
  return [
    '<div class="modal-backdrop" data-modal="universal">',
    '  <div class="modal modal-wide" role="dialog" aria-modal="true" aria-label="Universal provider editor">',
    `    <div class="modal-head"><h3>${isNew ? "Add universal provider" : "Edit universal provider"}</h3><button type="button" class="btn btn-icon" data-action="universal-close" aria-label="Close">×</button></div>`,
    editor.error ? `    <div class="banner banner-error">${escapeHtml(editor.error)}</div>` : "",
    '    <form data-form="universal" class="editor-form">',
    '      <div class="form-grid">',
    inputField("name", "Name", form.name, ' maxlength="120" required'),
    `      <label>Provider type<select name="provider_type">${providerTypeSelect}</select></label>`,
    inputField("base_url", "Base URL", form.base_url, ' placeholder="https://gateway.example.com"'),
    inputField("website_url", "Website URL", form.website_url),
    inputField("icon", "Icon", form.icon, ' placeholder="newapi or custom:<id>"'),
    inputField("icon_color", "Icon color", form.icon_color, ' placeholder="#00A67E"'),
    `      <label>API key (vault only)<input name="api_key" type="password" autocomplete="off" placeholder="${form.has_credential ? "Leave blank to keep current key" : "Optional"}" /></label>`,
    "      </div>",
    clearApiRow,
    `<label class="pref-row"><input type="checkbox" name="sync"${form.sync !== false ? " checked" : ""} /><span><strong>Sync linked cards after saving</strong></span></label>`,
    `<fieldset class="editor-fieldset"><legend>Apps to sync</legend><div class="prefs-grid">${appCheckbox("claude", "Claude Code")}${appCheckbox("codex", "Codex")}${appCheckbox("gemini", "Gemini CLI")}</div></fieldset>`,
    '<fieldset class="editor-fieldset"><legend>Claude Code models</legend><div class="form-grid">',
    inputField("claude_model", "Default model", claude.model),
    inputField("claude_sonnetModel", "Sonnet model", claude.sonnetModel),
    inputField("claude_opusModel", "Opus model", claude.opusModel),
    inputField("claude_haikuModel", "Haiku model", claude.haikuModel),
    inputField("claude_fableModel", "Fable model", claude.fableModel),
    "</div></fieldset>",
    '<fieldset class="editor-fieldset"><legend>Codex models</legend><div class="form-grid">',
    inputField("codex_model", "Model", codex.model),
    inputField("codex_reasoningEffort", "Reasoning effort", codex.reasoningEffort),
    "</div></fieldset>",
    '<fieldset class="editor-fieldset"><legend>Gemini models</legend><div class="form-grid">',
    inputField("gemini_model", "Model", gemini.model),
    "</div></fieldset>",
    `      <label>Notes<textarea name="notes" rows="2">${escapeHtml(form.notes || "")}</textarea></label>`,
    '      <div class="modal-actions"><button type="button" class="btn" data-action="universal-close">Cancel</button>',
    `      <button type="submit" class="btn btn-primary"${editor.saving ? " disabled" : ""}>${editor.saving ? "Saving…" : isNew ? "Add and sync" : "Save changes"}</button></div>`,
    "    </form>",
    "  </div>",
    "</div>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderIconsSection(state) {
  const ic = state.icons || {};
  const icons = Array.isArray(ic.icons) ? ic.icons : [];
  const rows = icons
    .map((icon) => {
      const confirmDelete = ic.confirmDeleteId === icon.id;
      const renaming = ic.renameId === icon.id;
      const busyDel = state.busy[`icon:${icon.id}:delete`] ? " disabled" : "";
      const busyRen = state.busy[`icon:${icon.id}:rename`] ? " disabled" : "";
      const actionHtml = renaming
        ? `<form data-form="icon-rename" class="icon-rename"><input name="name" value="${escapeHtml(ic.renameName || "")}" maxlength="80" /><button type="submit" class="btn btn-small btn-primary"${busyRen}>Save</button><button type="button" class="btn btn-small" data-action="icon-rename-cancel">Cancel</button></form>`
        : `<div class="provider-actions"><button class="btn btn-small" type="button" data-action="icon-rename" data-icon="${escapeHtml(icon.id)}">Rename</button><button class="btn btn-small btn-danger" type="button" data-action="icon-delete" data-icon="${escapeHtml(icon.id)}"${busyDel}>${confirmDelete ? "Confirm delete" : "Delete"}</button></div>`;
      return [
        `<div class="icon-row" data-icon-id="${escapeHtml(icon.id)}">`,
        `  <div class="icon-info"><strong>${escapeHtml(icon.name)}</strong> ${chip(icon.ref || `custom:${icon.id}`, "chip-muted")} <span class="muted">${escapeHtml(icon.width)}×${escapeHtml(icon.height)} · ${escapeHtml(formatBytes(icon.size_bytes))}</span></div>`,
        `  ${actionHtml}`,
        "</div>",
      ].join("\n");
    })
    .join("\n");
  const builtin = Array.isArray(ic.builtin) ? ic.builtin : [];
  const builtinHtml = builtin.length
    ? `<p class="muted">Built-in icons: ${builtin
        .slice(0, 24)
        .map((name) => chip(name, "chip-muted"))
        .join(" ")}${builtin.length > 24 ? ` +${builtin.length - 24} more` : ""}</p>`
    : "";
  return [
    '<section class="settings-section icons-section">',
    '  <div class="prefs-head"><h3>Custom icons</h3><span class="muted">PNG up to 2 MB and 1024×1024; referenced from provider cards as custom:&lt;id&gt;.</span></div>',
    ic.error ? `  <div class="banner banner-error">${escapeHtml(ic.error)}</div>` : "",
    '  <form data-form="icon-upload" class="icon-upload">',
    `    <input name="name" data-icon-name placeholder="Icon name" maxlength="80" value="${escapeHtml(ic.uploadName || "")}" />`,
    '    <input type="file" name="file" accept="image/png" data-icon-file />',
    `    <button type="submit" class="btn btn-primary"${ic.uploading ? " disabled" : ""}>${ic.uploading ? "Uploading…" : "Upload PNG"}</button>`,
    ic.uploadError ? `    <div class="banner banner-error">${escapeHtml(ic.uploadError)}</div>` : "",
    "  </form>",
    rows ? `<div class="icon-list">${rows}</div>` : '<p class="muted">No custom icons uploaded yet.</p>',
    builtinHtml,
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderRoutingSection(state) {
  const r = state.routing || {};
  const status = r.status || {};
  const config = r.config || status.config || {};
  const running = Boolean(status.running);
  const stats = status.stats || {};
  const routed = status.routed_apps || {};
  const routedCount =
    routed && typeof routed === "object" ? Object.keys(routed).length : 0;
  const host = config.host || "127.0.0.1";
  const port = config.port != null ? config.port : 8790;
  const keyConfigured = Boolean(
    config.access_key_configured || status.access_key_configured
  );
  const keyMasked =
    config.access_key_masked || status.access_key_masked || "configured";
  const confirmDirect = Boolean(r.confirmSwitchDirect);
  return [
    '<section class="settings-section routing-section">',
    '  <div class="prefs-head"><h3>Local routing gateway</h3><span class="muted">Loopback OpenAI/Anthropic/Gemini gateway with format conversion, failover and circuit breaker.</span></div>',
    r.error ? `  <div class="banner banner-error">${escapeHtml(r.error)}</div>` : "",
    '  <div class="routing-status">',
    `    <span>${running ? chip("running", "chip-active") : chip("stopped", "chip-muted")}</span>`,
    `    <span class="muted">Address: <code>${escapeHtml(status.address || config.address || "—")}</code></span>`,
    `    <span class="muted">Access key: ${keyConfigured ? escapeHtml(keyMasked) : "not generated"}</span>`,
    `    <span class="muted">Requests: ${escapeHtml(stats.requests || 0)} · Streamed: ${escapeHtml(stats.streamed || 0)} · Errors: ${escapeHtml(stats.errors || 0)}</span>`,
    `    <span class="muted">Routed clients: ${escapeHtml(routedCount)}</span>`,
    "  </div>",
    '  <form data-form="routing-service" class="editor-form">',
    '    <div class="form-grid">',
    `      <label>Loopback host<input name="host" value="${escapeHtml(host)}" maxlength="64" /></label>`,
    `      <label>Port<input name="port" type="number" min="0" max="65535" value="${escapeHtml(port)}" /></label>`,
    "    </div>",
    `    <label class="pref-row"><input type="checkbox" name="auto_start"${config.auto_start ? " checked" : ""} /><span><strong>Start gateway when daemon starts</strong></span></label>`,
    `    <label class="pref-row"><input type="checkbox" name="restore_direct_on_quit"${config.restore_direct_on_quit ? " checked" : ""} /><span><strong>Restore direct client configs on quit</strong></span></label>`,
    `    <div class="provider-actions"><button type="submit" class="btn btn-primary"${r.saving ? " disabled" : ""}>${r.saving ? "Saving…" : "Save routing service"}</button><button class="btn" type="button" data-action="routing-start"${running || r.starting ? " disabled" : ""}>${r.starting ? "Starting…" : "Start gateway"}</button><button class="btn" type="button" data-action="routing-stop"${!running || r.stopping ? " disabled" : ""}>${r.stopping ? "Stopping…" : "Stop gateway"}</button><button class="btn" type="button" data-action="routing-rotate-key"${r.rotating ? " disabled" : ""}>Rotate key</button><button class="btn btn-danger" type="button" data-action="routing-switch-all-direct"${r.switchingDirect ? " disabled" : ""}>${confirmDirect ? "Confirm switch all direct" : "Switch all clients to direct"}</button></div>`,
    "  </form>",
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderDiagnosticsSection(state) {
  const d = state.diagnostics || {};
  const data = d.data || null;
  const ports = data && Array.isArray(data.ports) ? data.ports : [];
  const proxies = data && Array.isArray(data.proxies) ? data.proxies : [];
  const addresses = data && Array.isArray(data.addresses) ? data.addresses : [];
  const portItems = ports
    .map(
      (item) =>
        `<li><code>127.0.0.1:${escapeHtml(item.port)}</code> ${escapeHtml(item.label || "")} ${chip(item.state || "error", item.state === "open" ? "chip-active" : "chip-muted")}</li>`
    )
    .join("");
  const proxyItems = proxies
    .map(
      (item) =>
        `<li><code>${escapeHtml(item.name || "")}</code> ${escapeHtml(item.value || "")}</li>`
    )
    .join("");
  const addressText = addresses.length
    ? addresses.map((item) => `<code>${escapeHtml(item)}</code>`).join(" ")
    : '<span class="muted">No addresses reported</span>';
  let body = '<p class="muted">No diagnostics run yet.</p>';
  if (data) {
    const publicIp = data.external_checked
      ? data.public_ip
        ? `<code>${escapeHtml(data.public_ip)}</code>`
        : `<span class="bad">${escapeHtml(data.public_ip_error || "lookup failed")}</span>`
      : '<span class="muted">not checked (click Check public IP)</span>';
    body = [
      '<div class="diagnostics-grid">',
      `  <div><span class="muted">Hostname</span><strong>${escapeHtml(data.hostname || "—")}</strong></div>`,
      `  <div><span class="muted">Platform</span><strong>${escapeHtml(data.platform || "—")}</strong></div>`,
      `  <div><span class="muted">Local addresses</span>${addressText}</div>`,
      `  <div><span class="muted">Public IP (opt-in)</span>${publicIp}</div>`,
      "</div>",
      ports.length
        ? `<div><span class="muted">Loopback ports</span><ul class="diagnostics-list">${portItems}</ul></div>`
        : "",
      `<div><span class="muted">Proxy environment</span>${
        proxyItems
          ? `<ul class="diagnostics-list">${proxyItems}</ul>`
          : '<p class="muted">No proxy environment variables set.</p>'
      }</div>`,
    ]
      .filter(Boolean)
      .join("\n");
  }
  return [
    '<section class="settings-section diagnostics-section">',
    '  <div class="prefs-head"><h3>Network &amp; IP diagnostics</h3><span class="muted">Loopback ports, local addresses and proxy environment. Public IP is queried only when you click.</span></div>',
    `  <div class="provider-actions"><button class="btn" type="button" data-action="diagnostics-run"${d.loading ? " disabled" : ""}>${d.loading ? "Checking…" : "Run diagnostics"}</button><button class="btn" type="button" data-action="diagnostics-public-ip"${d.externalLoading ? " disabled" : ""}>${d.externalLoading ? "Checking public IP…" : "Check public IP"}</button></div>`,
    d.error ? `  <div class="banner banner-error">${escapeHtml(d.error)}</div>` : "",
    d.externalError ? `  <div class="banner banner-error">${escapeHtml(d.externalError)}</div>` : "",
    `  <div class="diagnostics-body">${body}</div>`,
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderUpdatesSection(state) {
  const u = state.updates || {};
  const data = u.data || null;
  let result = '<p class="muted">Check GitHub releases for a newer version. Nothing is downloaded or installed automatically.</p>';
  if (data) {
    if (data.ok === false) {
      result = `<div class="banner banner-error">${escapeHtml(data.detail || data.error || "Update check failed.")}</div>`;
    } else if (data.update_available) {
      result = [
        '<div class="banner banner-ok">',
        `Update available: <strong>${escapeHtml(data.latest_version || "")}</strong> (current ${escapeHtml(data.current_version || "")})${data.release_name ? ` — ${escapeHtml(data.release_name)}` : ""}`,
        data.published_at ? ` <span class="muted">Published ${escapeHtml(data.published_at)}</span>` : "",
        "</div>",
        data.download_url
          ? `<p class="muted">Asset: <code>${escapeHtml(data.asset_name || data.download_url)}</code></p>`
          : "",
      ]
        .filter(Boolean)
        .join("");
    } else {
      result = `<div class="banner banner-ok">You are up to date (${escapeHtml(data.latest_version || data.current_version || "")}).</div>`;
    }
  }
  const openUrl =
    data && data.ok !== false && data.release_url
      ? '<button class="btn" type="button" data-action="update-open-release">Open release page</button>'
      : "";
  return [
    '<section class="settings-section updates-section">',
    '  <div class="prefs-head"><h3>Application updates</h3><span class="muted">Checks the configured GitHub repository for a newer release; install remains manual.</span></div>',
    `  <div class="provider-actions"><button class="btn" type="button" data-action="update-check"${u.loading ? " disabled" : ""}>${u.loading ? "Checking…" : "Check for updates"}</button>${openUrl}</div>`,
    u.error ? `  <div class="banner banner-error">${escapeHtml(u.error)}</div>` : "",
    `  <div class="updates-result">${result}</div>`,
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderSettingsPage(state) {
  const connected = Boolean(state.connection && state.connection.connected);
  let content = "";
  if (!connected) {
    content = renderConnectPanel(state.connection);
  } else {
    content = [
      renderGeneralSection(state),
      renderFlagsSection(state),
      renderAppsSection(state),
      renderUniversalSection(state),
      renderIconsSection(state),
      renderRoutingSection(state),
      renderDiagnosticsSection(state),
      renderUpdatesSection(state),
      renderBackupsSection(state),
    ]
      .filter(Boolean)
      .join("\n");
  }
  return [
    '<section class="app-page settings-page" data-page="settings">',
    '  <header class="app-page-head">',
    "    <div>",
    '      <span class="page-eyebrow">Workspace</span>',
    "      <h2>Settings</h2>",
    "      <p>Daemon connection, general preferences, feature flags, app config directories and backups.</p>",
    "    </div>",
    '    <div class="app-head-side">',
    connected
      ? '      <div class="app-head-actions"><button class="btn" type="button" data-action="refresh">Refresh</button><button class="btn" type="button" data-action="logout">Disconnect</button></div>'
      : "",
    "    </div>",
    "  </header>",
    state.notice ? `  <div class="banner banner-ok">${escapeHtml(state.notice)}</div>` : "",
    state.error ? `  <div class="banner banner-error">${escapeHtml(state.error)}</div>` : "",
    '  <div class="app-content">',
    content,
    "  </div>",
    renderUniversalModal(state),
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function createSettingsPage(options) {
  const opts = options || {};
  const root = opts.root || null;
  const client = opts.client || createDaemonClient(opts.bridge);
  let state = makeSettingsPageState();
  let active = false;
  let attached = false;

  function render(renderOptions) {
    if (!root) return;
    const ro = renderOptions || {};
    const focusSelector = ro.focus || null;
    root.innerHTML = renderSettingsPage(state);
    if (focusSelector && typeof root.querySelector === "function") {
      const el = root.querySelector(focusSelector);
      if (el && typeof el.focus === "function") el.focus();
    }
  }

  function handleSessionLoss(error) {
    if (!isSessionError(error)) return false;
    state.connection.connected = false;
    state.connection.reachable = false;
    state.connection.error = friendlyError(error);
    state.loading = false;
    state.busy = {};
    state.universal.editor = null;
    return true;
  }

  function handleActionError(result) {
    const error = result && result.error ? result.error : "request_failed";
    if (!handleSessionLoss(error)) {
      state.error = friendlyError(error, result && result.detail);
    }
  }

  async function loadAll() {
    state.loading = true;
    state.error = "";
    render();
    const routingPromise =
      typeof client.routingStatus === "function"
        ? client.routingStatus()
        : Promise.resolve({ ok: true, data: null });
    const [settingsRes, appsRes, backupsRes, universalRes, iconsRes, routingRes] =
      await Promise.all([
        client.getSettings(),
        client.listApps(),
        client.listBackups(),
        client.listUniversalProviders(),
        client.listIcons(),
        routingPromise,
      ]);
    if (!active) return false;
    state.loading = false;
    const failed = [settingsRes, appsRes, backupsRes, universalRes, iconsRes].find(
      (item) => !item.ok
    );
    if (failed) {
      if (!handleSessionLoss(failed.error)) state.error = friendlyError(failed.error);
      render();
      return false;
    }
    if (routingRes && routingRes.data) {
      state.routing.status = routingRes.data;
      state.routing.config = routingRes.data.config || routingRes.data;
      state.routing.error = "";
    } else if (routingRes && !routingRes.ok) {
      state.routing.error = friendlyError(routingRes.error);
    }
    state.settings =
      settingsRes.data && settingsRes.data.settings ? settingsRes.data.settings : {};
    state.featureFlags =
      settingsRes.data && settingsRes.data.feature_flags
        ? settingsRes.data.feature_flags
        : {};
    state.apps = appsRes.data && Array.isArray(appsRes.data.apps) ? appsRes.data.apps : [];
    state.backups =
      backupsRes.data && Array.isArray(backupsRes.data.backups)
        ? backupsRes.data.backups
        : [];
    state.universal.providers =
      universalRes.data && Array.isArray(universalRes.data.universal_providers)
        ? universalRes.data.universal_providers
        : [];
    state.universal.presets =
      universalRes.data && Array.isArray(universalRes.data.presets)
        ? universalRes.data.presets
        : [];
    state.universal.error = "";
    state.icons.icons =
      iconsRes.data && Array.isArray(iconsRes.data.icons) ? iconsRes.data.icons : [];
    state.icons.builtin =
      iconsRes.data && Array.isArray(iconsRes.data.builtin) ? iconsRes.data.builtin : [];
    state.icons.error = "";
    render();
    return true;
  }

  async function show() {
    if (!root) return;
    active = true;
    state.connection.checking = true;
    state.notice = "";
    state.error = "";
    render();
    let conn = { connected: false, reachable: false };
    try {
      conn = await client.status();
    } catch (error) {
      conn = { connected: false, reachable: false };
    }
    if (!active) return;
    state.connection.checking = false;
    state.connection.reachable = Boolean(conn && conn.reachable);
    state.connection.connected = Boolean(conn && conn.connected);
    if (!state.connection.connected) {
      state.connection.error = "";
      render();
      return;
    }
    await loadAll();
  }

  function hide() {
    active = false;
  }

  async function login(profile, secret) {
    state.connection.loggingIn = true;
    state.connection.error = "";
    state.connection.profile = profile || "default";
    render();
    const res = await client.login(profile || "default", secret);
    state.connection.loggingIn = false;
    if (!res || !res.ok) {
      state.connection.error = friendlyError(res && res.error ? res.error : "login_failed");
      render();
      return;
    }
    state.connection.connected = true;
    state.connection.reachable = true;
    await loadAll();
  }

  async function logout() {
    await client.logout();
    state.connection.connected = false;
    state.connection.reachable = false;
    state.connection.error = "";
    state.settings = null;
    state.featureFlags = null;
    state.apps = [];
    state.backups = [];
    state.appEdits = {};
    state.appOptionsText = {};
    state.universal.providers = [];
    state.universal.editor = null;
    state.icons.icons = [];
    state.icons.renameId = null;
    state.icons.uploadDataUrl = "";
    state.routing.status = null;
    state.routing.config = null;
    state.routing.error = "";
    state.routing.confirmSwitchDirect = false;
    state.diagnostics = {
      loading: false,
      externalLoading: false,
      error: "",
      externalError: "",
      data: null,
    };
    state.updates = { loading: false, error: "", data: null };
    state.notice = "Disconnected from the local daemon.";
    state.error = "";
    render();
  }

  async function saveSettings(formEl) {
    const current = state.settings || {};
    const intervalRaw = parseInt(readNamedValue(formEl, "backup_auto_interval_hours"), 10);
    const retentionRaw = parseInt(readNamedValue(formEl, "backup_retention"), 10);
    const settings = {
      language: readNamedValue(formEl, "language") || current.language || "en",
      theme: readNamedValue(formEl, "theme") || current.theme || "system",
      preferred_terminal: readNamedValue(formEl, "preferred_terminal") || "",
      backup_auto_interval_hours: Number.isFinite(intervalRaw)
        ? intervalRaw
        : current.backup_auto_interval_hours || 0,
      backup_retention: Number.isFinite(retentionRaw)
        ? retentionRaw
        : current.backup_retention || 10,
    };
    for (const field of SETTING_TOGGLES) {
      settings[field.key] = readChecked(formEl, field.key);
    }
    state.saving = true;
    state.error = "";
    const res = await client.updateSettings({ settings });
    state.saving = false;
    if (!res.ok) {
      handleActionError(res);
      render();
      return;
    }
    if (res.data && res.data.settings) state.settings = res.data.settings;
    if (res.data && res.data.feature_flags) state.featureFlags = res.data.feature_flags;
    state.notice = "Settings saved.";
    render();
  }

  async function toggleFlag(flag, checked) {
    state.error = "";
    const res = await client.updateSettings({ feature_flags: { [flag]: Boolean(checked) } });
    if (!res.ok) {
      handleActionError(res);
      render();
      return;
    }
    if (res.data && res.data.settings) state.settings = res.data.settings;
    if (res.data && res.data.feature_flags) state.featureFlags = res.data.feature_flags;
    state.notice = `Feature flag "${FLAG_LABELS[flag] || flag}" ${checked ? "enabled" : "disabled"}.`;
    render();
  }

  async function refreshRoutingStatus() {
    if (typeof client.routingStatus !== "function") return;
    const res = await client.routingStatus();
    if (!res || !res.ok) {
      if (res && handleSessionLoss(res.error)) return;
      state.routing.error = friendlyError(res && res.error ? res.error : "request_failed");
      return;
    }
    const data = res.data || {};
    state.routing.status = data;
    state.routing.config = data.config || state.routing.config || data;
    state.routing.error = "";
  }

  async function saveRoutingService(formEl) {
    if (state.routing.saving) return;
    const host = (readNamedValue(formEl, "host") || "").trim() || "127.0.0.1";
    const portRaw = parseInt(readNamedValue(formEl, "port"), 10);
    if (!Number.isFinite(portRaw)) {
      state.routing.error = "Port must be a number (0 or 1024–65535).";
      render();
      return;
    }
    const payload = {
      host,
      port: portRaw,
      auto_start: readChecked(formEl, "auto_start"),
      restore_direct_on_quit: readChecked(formEl, "restore_direct_on_quit"),
    };
    state.routing.saving = true;
    state.routing.error = "";
    state.error = "";
    render();
    const res = await client.updateRoutingService(payload);
    state.routing.saving = false;
    if (!res.ok) {
      if (!handleSessionLoss(res.error)) {
        state.routing.error = friendlyError(res.error, res.detail);
      }
      render();
      return;
    }
    state.routing.config = res.data || payload;
    state.notice = "Routing service configuration saved.";
    await refreshRoutingStatus();
    render();
  }

  async function runRoutingAction(kind) {
    state.routing[kind] = true;
    state.routing.error = "";
    state.error = "";
    render();
    let res;
    if (kind === "starting") res = await client.startRoutingService();
    else if (kind === "stopping") res = await client.stopRoutingService();
    else res = await client.rotateRoutingKey();
    state.routing[kind] = false;
    if (!res.ok) {
      if (!handleSessionLoss(res.error)) {
        state.routing.error = friendlyError(res.error, res.detail);
      }
      render();
      return;
    }
    const data = res.data || {};
    if (data.status) state.routing.status = data.status;
    if (data.config) state.routing.config = data.config;
    if (kind === "starting") state.notice = "Routing service started.";
    else if (kind === "stopping") state.notice = "Routing service stopped.";
    else {
      state.notice = `Routing access key rotated (${data.access_key_masked || "updated"}).`;
    }
    await refreshRoutingStatus();
    render();
  }

  async function switchAllDirect() {
    state.routing.switchingDirect = true;
    state.routing.error = "";
    state.error = "";
    render();
    const res = await client.switchAllDirect();
    state.routing.switchingDirect = false;
    if (!res.ok) {
      if (!handleSessionLoss(res.error)) {
        state.routing.error = friendlyError(res.error, res.detail);
      }
      render();
      return;
    }
    const data = res.data || {};
    const count =
      data.results && typeof data.results === "object"
        ? Object.keys(data.results).length
        : 0;
    state.notice = count
      ? `Switched ${count} routed client(s) back to direct configs.`
      : "No routed clients to restore.";
    await refreshRoutingStatus();
    render();
  }

  async function checkForUpdates() {
    const u = state.updates;
    u.loading = true;
    u.error = "";
    render();
    let res;
    try {
      res =
        typeof client.checkAppUpdate === "function"
          ? await client.checkAppUpdate()
          : { ok: false, error: "unsupported" };
    } catch (error) {
      res = { ok: false, error: "unexpected_error" };
    }
    u.loading = false;
    if (!res || !res.ok) {
      if (!handleSessionLoss(res && res.error)) {
        u.error = friendlyError(
          res && res.error ? res.error : "request_failed",
          res && res.detail
        );
      }
      render();
      return;
    }
    u.data = res.data || null;
    render();
  }

  async function refreshDiagnostics(external) {
    const d = state.diagnostics;
    if (external) {
      d.externalLoading = true;
      d.externalError = "";
    } else {
      d.loading = true;
      d.error = "";
    }
    render();
    let res;
    try {
      res =
        typeof client.networkDiagnostics === "function"
          ? await client.networkDiagnostics({ external: Boolean(external) })
          : { ok: false, error: "unsupported" };
    } catch (error) {
      res = { ok: false, error: "unexpected_error" };
    }
    if (external) d.externalLoading = false;
    else d.loading = false;
    if (!res || !res.ok) {
      const message = friendlyError(
        res && res.error ? res.error : "request_failed",
        res && res.detail
      );
      if (external) d.externalError = message;
      else d.error = message;
      render();
      return;
    }
    d.data = res.data || null;
    render();
  }

  async function saveAppDir(appId, value) {
    const key = `app:${appId}`;
    state.busy[key] = true;
    state.error = "";
    render();
    const res = await client.updateAppSettings(appId, {
      config_dir: value ? value : null,
    });
    delete state.busy[key];
    if (!res.ok) {
      handleActionError(res);
      render();
      return;
    }
    const updated = res.data;
    if (updated && updated.id) {
      state.apps = state.apps.map((app) => (app.id === updated.id ? updated : app));
    }
    delete state.appEdits[appId];
    state.notice = `Saved config directory for ${updated && updated.label ? updated.label : appId}.`;
    render();
  }

  async function saveAppOptions(appId, options) {
    const key = `app:${appId}`;
    state.busy[key] = true;
    state.error = "";
    render();
    const res = await client.updateAppSettings(appId, { options });
    delete state.busy[key];
    if (!res.ok) {
      handleActionError(res);
      render();
      return;
    }
    const updated = res.data;
    if (updated && updated.id) {
      state.apps = state.apps.map((app) => (app.id === updated.id ? updated : app));
    }
    delete state.appOptionsText[appId];
    state.notice = `Saved options for ${updated && updated.label ? updated.label : appId}.`;
    render();
  }

  async function createBackup(label) {
    const key = "backup:create";
    state.busy[key] = true;
    state.error = "";
    render();
    const res = await client.createBackup(label || "manual");
    delete state.busy[key];
    if (!res.ok) {
      handleActionError(res);
      render();
      return;
    }
    state.backupLabel = "";
    state.notice = "Backup created.";
    const backupsRes = await client.listBackups();
    if (backupsRes.ok && backupsRes.data) {
      state.backups = backupsRes.data.backups || [];
    }
    render();
  }

  async function deleteBackup(backupId) {
    const key = `backup:${backupId}`;
    state.busy[key] = true;
    state.error = "";
    render();
    const res = await client.deleteBackup(backupId);
    delete state.busy[key];
    if (!res.ok) {
      handleActionError(res);
      render();
      return;
    }
    state.backups = state.backups.filter((item) => item.id !== backupId);
    state.notice = "Backup deleted.";
    render();
  }

  async function restoreBackup(backupId) {
    const key = `backup:${backupId}`;
    state.busy[key] = true;
    state.error = "";
    render();
    const res = await client.restoreBackup(backupId);
    delete state.busy[key];
    if (!res.ok) {
      handleActionError(res);
      render();
      return;
    }
    state.notice = "Backup restored.";
    await loadAll();
  }

  function openUniversalEditor(universalId) {
    const u = state.universal;
    u.error = "";
    if (!universalId) {
      u.editor = {
        mode: "create",
        id: null,
        saving: false,
        error: "",
        form: makeNewUniversalForm(),
      };
      render();
      return;
    }
    const provider = (u.providers || []).find((item) => item.id === universalId);
    if (!provider) return;
    u.editor = {
      mode: "edit",
      id: universalId,
      saving: false,
      error: "",
      form: universalFormFromProvider(provider),
    };
    render();
  }

  async function submitUniversal(formEl) {
    const u = state.universal;
    const editor = u.editor;
    if (!editor) return;
    const previous = editor.form || {};
    const form = collectUniversalForm(formEl);
    form.has_credential = Boolean(previous.has_credential);
    editor.form = form;
    editor.error = "";
    const built = buildUniversalPayload(form, { isNew: editor.mode === "create" });
    if (!built.ok) {
      editor.error = built.error;
      render();
      return;
    }
    editor.saving = true;
    render();
    const res =
      editor.mode === "create"
        ? await client.createUniversalProvider(built.payload)
        : await client.updateUniversalProvider(editor.id, built.payload);
    if (!state.universal.editor) return;
    state.universal.editor.saving = false;
    if (!res.ok) {
      if (handleSessionLoss(res.error)) {
        render();
        return;
      }
      state.universal.editor.error = friendlyError(res.error);
      render();
      return;
    }
    const saved =
      res.data && res.data.universal_provider ? res.data.universal_provider : null;
    const sync = res.data && res.data.sync ? res.data.sync : null;
    state.universal.editor = null;
    state.universal.error = "";
    state.notice = saved
      ? `${editor.mode === "create" ? "Created" : "Updated"} universal provider "${saved.name}"${sync ? ` (${sync.created || 0} cards created, ${sync.updated || 0} updated, ${sync.removed || 0} removed)` : ""}.`
      : "Universal provider saved.";
    await loadAll();
  }

  async function runUniversalAction(kind, universalId) {
    const provider = (state.universal.providers || []).find((item) => item.id === universalId);
    if (!provider) return;
    const key = `universal:${universalId}:${kind}`;
    state.busy[key] = true;
    state.error = "";
    render();
    let res;
    if (kind === "sync") res = await client.syncUniversalProvider(universalId);
    else if (kind === "duplicate") res = await client.duplicateUniversalProvider(universalId, {});
    else res = await client.deleteUniversalProvider(universalId);
    delete state.busy[key];
    if (!res.ok) {
      handleActionError(res);
      render();
      return;
    }
    if (kind === "sync") {
      const summary = res.data || {};
      state.notice = `Synced "${provider.name}": ${summary.created || 0} created, ${summary.updated || 0} updated, ${summary.removed || 0} removed.`;
    } else if (kind === "duplicate") {
      const copy = res.data && res.data.universal_provider ? res.data.universal_provider : null;
      state.notice = copy
        ? `Duplicated universal provider as "${copy.name}".`
        : `Duplicated universal provider "${provider.name}".`;
    } else {
      const removed =
        res.data && Array.isArray(res.data.removed_cards) ? res.data.removed_cards.length : 0;
      state.notice = `Deleted universal provider "${provider.name}"${removed ? ` and removed ${removed} linked card(s)` : ""}.`;
    }
    await loadAll();
  }

  async function uploadIcon(formEl) {
    const ic = state.icons;
    const name = (readNamedValue(formEl, "name") || ic.uploadName || "").trim();
    ic.uploadName = name;
    if (!name) {
      ic.uploadError = "Icon name is required.";
      render();
      return;
    }
    if (!ic.uploadDataUrl) {
      ic.uploadError = "Choose a PNG file first.";
      render();
      return;
    }
    ic.uploading = true;
    ic.uploadError = "";
    ic.error = "";
    render();
    const res = await client.createIcon({ name, data: ic.uploadDataUrl });
    ic.uploading = false;
    if (!res.ok) {
      if (handleSessionLoss(res.error)) {
        render();
        return;
      }
      ic.uploadError = friendlyError(res.error);
      render();
      return;
    }
    const created = res.data && res.data.icon ? res.data.icon : null;
    ic.uploadName = "";
    ic.uploadDataUrl = "";
    ic.uploadError = "";
    state.notice = created ? `Uploaded icon "${created.name}".` : "Icon uploaded.";
    const iconsRes = await client.listIcons();
    if (iconsRes.ok && iconsRes.data) {
      ic.icons = iconsRes.data.icons || [];
      ic.builtin = iconsRes.data.builtin || [];
    }
    render();
  }

  async function submitIconRename(formEl) {
    const ic = state.icons;
    const iconId = ic.renameId;
    if (!iconId) return;
    const name = readNamedValue(formEl, "name").trim();
    if (!name) {
      ic.error = "Icon name is required.";
      render();
      return;
    }
    const key = `icon:${iconId}:rename`;
    state.busy[key] = true;
    ic.error = "";
    render();
    const res = await client.renameIcon(iconId, name);
    delete state.busy[key];
    if (!res.ok) {
      if (handleSessionLoss(res.error)) {
        render();
        return;
      }
      ic.error = friendlyError(res.error);
      render();
      return;
    }
    const updated = res.data && res.data.icon ? res.data.icon : null;
    ic.icons = ic.icons.map((icon) =>
      icon.id === iconId ? updated || { ...icon, name } : icon
    );
    ic.renameId = null;
    ic.renameName = "";
    state.notice = "Icon renamed.";
    render();
  }

  async function deleteIcon(iconId) {
    const ic = state.icons;
    const icon = ic.icons.find((item) => item.id === iconId);
    if (!icon) return;
    const key = `icon:${iconId}:delete`;
    state.busy[key] = true;
    ic.error = "";
    render();
    const res = await client.deleteIcon(iconId);
    delete state.busy[key];
    if (!res.ok) {
      if (handleSessionLoss(res.error)) {
        render();
        return;
      }
      ic.error = friendlyError(res.error);
      render();
      return;
    }
    const usage = res.data && res.data.usage_count ? res.data.usage_count : 0;
    ic.icons = ic.icons.filter((item) => item.id !== iconId);
    ic.confirmDeleteId = null;
    state.notice = `Deleted icon "${icon.name}"${usage ? ` (still referenced by ${usage} card(s))` : ""}.`;
    render();
  }

  function runSafely(task) {
    Promise.resolve()
      .then(task)
      .catch((error) => {
        state.error = friendlyError(error && error.message ? error.message : "unexpected_error");
        state.loading = false;
        state.busy = {};
        render();
      });
  }

  function handleClick(event) {
    if (!active) return;
    const target = event && event.target;
    const btn =
      target && typeof target.closest === "function" ? target.closest("[data-action]") : null;
    if (!btn) return;
    if (root && typeof root.contains === "function" && !root.contains(btn)) return;
    const action = datasetValue(btn, "action");
    if (!action) return;
    const appId = datasetValue(btn, "app");
    const backupId = datasetValue(btn, "backup");
    const universalId = datasetValue(btn, "universal");
    const iconId = datasetValue(btn, "icon");
    if (action !== "delete-backup" && action !== "restore-backup") {
      state.confirmBackupDelete = null;
      state.confirmBackupRestore = null;
    }
    if (action !== "universal-delete") state.universal.confirmDeleteId = null;
    if (action !== "icon-delete") state.icons.confirmDeleteId = null;
    if (action !== "routing-switch-all-direct") {
      state.routing.confirmSwitchDirect = false;
    }
    switch (action) {
      case "refresh":
        runSafely(() => loadAll());
        break;
      case "logout":
        runSafely(() => logout());
        break;
      case "save-app-dir": {
        if (!Object.prototype.hasOwnProperty.call(state.appEdits, appId)) {
          state.notice = "Edit the path before saving.";
          render();
          break;
        }
        const value = state.appEdits[appId];
        runSafely(() => saveAppDir(appId, value));
        break;
      }
      case "reset-app-dir":
        runSafely(() => saveAppDir(appId, null));
        break;
      case "save-app-options": {
        if (!Object.prototype.hasOwnProperty.call(state.appOptionsText, appId)) {
          state.notice = "Edit the app options JSON before saving.";
          render();
          break;
        }
        let parsed;
        try {
          parsed = JSON.parse(state.appOptionsText[appId] || "{}");
        } catch (error) {
          state.error = "App options must be valid JSON.";
          render();
          break;
        }
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
          state.error = "App options must be a JSON object.";
          render();
          break;
        }
        runSafely(() => saveAppOptions(appId, parsed));
        break;
      }
      case "delete-backup":
        if (state.confirmBackupDelete === backupId) {
          state.confirmBackupDelete = null;
          state.confirmBackupRestore = null;
          runSafely(() => deleteBackup(backupId));
        } else {
          state.confirmBackupDelete = backupId;
          state.confirmBackupRestore = null;
          state.notice = "Click Confirm delete to remove this backup.";
          render();
        }
        break;
      case "restore-backup":
        if (state.confirmBackupRestore === backupId) {
          state.confirmBackupRestore = null;
          state.confirmBackupDelete = null;
          runSafely(() => restoreBackup(backupId));
        } else {
          state.confirmBackupRestore = backupId;
          state.confirmBackupDelete = null;
          state.notice = "Click Confirm restore to restore this database snapshot.";
          render();
        }
        break;
      case "universal-new":
        openUniversalEditor(null);
        break;
      case "universal-edit":
        openUniversalEditor(universalId);
        break;
      case "universal-close":
        state.universal.editor = null;
        render();
        break;
      case "universal-sync":
        runSafely(() => runUniversalAction("sync", universalId));
        break;
      case "universal-duplicate":
        runSafely(() => runUniversalAction("duplicate", universalId));
        break;
      case "universal-delete":
        if (state.universal.confirmDeleteId === universalId) {
          state.universal.confirmDeleteId = null;
          runSafely(() => runUniversalAction("delete", universalId));
        } else {
          state.universal.confirmDeleteId = universalId;
          state.notice = "Click Confirm delete to remove this universal provider and its linked cards.";
          render();
        }
        break;
      case "icon-rename": {
        const icon = (state.icons.icons || []).find((item) => item.id === iconId);
        if (!icon) break;
        state.icons.renameId = iconId;
        state.icons.renameName = icon.name || "";
        state.icons.confirmDeleteId = null;
        render();
        break;
      }
      case "icon-rename-cancel":
        state.icons.renameId = null;
        state.icons.renameName = "";
        render();
        break;
      case "icon-delete":
        if (state.icons.confirmDeleteId === iconId) {
          state.icons.confirmDeleteId = null;
          runSafely(() => deleteIcon(iconId));
        } else {
          state.icons.confirmDeleteId = iconId;
          state.notice = "Click Confirm delete to remove this icon (cards keep their custom reference).";
          render();
        }
        break;
      case "routing-start":
        runSafely(() => runRoutingAction("starting"));
        break;
      case "routing-stop":
        runSafely(() => runRoutingAction("stopping"));
        break;
      case "routing-rotate-key":
        runSafely(() => runRoutingAction("rotating"));
        break;
      case "routing-switch-all-direct":
        if (state.routing.confirmSwitchDirect) {
          state.routing.confirmSwitchDirect = false;
          runSafely(() => switchAllDirect());
        } else {
          state.routing.confirmSwitchDirect = true;
          state.notice = "Click Confirm switch all direct to restore every routed client config.";
          render();
        }
        break;
      case "diagnostics-run":
        runSafely(() => refreshDiagnostics(false));
        break;
      case "diagnostics-public-ip":
        runSafely(() => refreshDiagnostics(true));
        break;
      case "update-check":
        runSafely(() => checkForUpdates());
        break;
      case "update-open-release": {
        const data = state.updates && state.updates.data;
        if (data && data.release_url) {
          try {
            if (
              typeof window !== "undefined" &&
              window.skillSwitch &&
              typeof window.skillSwitch.openUrl === "function"
            ) {
              window.skillSwitch.openUrl(data.release_url);
            }
          } catch {
            /* opening the release page is best-effort */
          }
        }
        break;
      }
      default:
        break;
    }
  }

  function handleInput(event) {
    if (!active) return;
    const target = event && event.target;
    if (!target || !target.dataset) return;
    if (target.dataset.appDir !== undefined) {
      state.appEdits[target.dataset.appDir] = target.value || "";
    } else if (target.dataset.appOptions !== undefined) {
      state.appOptionsText[target.dataset.appOptions] = target.value || "";
    } else if (target.dataset.backupLabel !== undefined) {
      state.backupLabel = target.value || "";
    } else if (target.dataset.iconName !== undefined) {
      state.icons.uploadName = target.value || "";
    }
  }

  function handleChange(event) {
    if (!active) return;
    const target = event && event.target;
    if (!target || !target.dataset) return;
    if (target.dataset.iconFile !== undefined) {
      const files = target.files;
      const file = files && files.length ? files[0] : null;
      if (!file) {
        state.icons.uploadDataUrl = "";
        return;
      }
      if (file.size > 2 * 1024 * 1024) {
        state.icons.uploadError = "PNG must be 2 MB or smaller.";
        state.icons.uploadDataUrl = "";
        render();
        return;
      }
      if (typeof FileReader !== "undefined") {
        const reader = new FileReader();
        reader.onload = () => {
          state.icons.uploadDataUrl = typeof reader.result === "string" ? reader.result : "";
          state.icons.uploadError = "";
        };
        reader.onerror = () => {
          state.icons.uploadError = "Could not read the selected PNG.";
          render();
        };
        reader.readAsDataURL(file);
      }
      return;
    }
    if (target.dataset.flag) {
      const flag = target.dataset.flag;
      const checked = Boolean(target.checked);
      runSafely(() => toggleFlag(flag, checked));
    }
  }

  function handleSubmit(event) {
    if (!active) return;
    const form = event && event.target;
    if (!form) return;
    const formType = form.dataset ? form.dataset.form : "";
    if (typeof event.preventDefault === "function") event.preventDefault();
    if (formType === "login") {
      const profile = readNamedValue(form, "profile").trim() || "default";
      const secret = readNamedValue(form, "secret");
      if (!secret) {
        state.connection.error = "Enter the local daemon secret.";
        render({ focus: '[name="secret"]' });
        return;
      }
      runSafely(() => login(profile, secret));
      return;
    }
    if (formType === "settings") {
      runSafely(() => saveSettings(form));
      return;
    }
    if (formType === "backup-create") {
      const label = readNamedValue(form, "label").trim() || "manual";
      runSafely(() => createBackup(label));
      return;
    }
    if (formType === "universal") {
      runSafely(() => submitUniversal(form));
      return;
    }
    if (formType === "icon-upload") {
      runSafely(() => uploadIcon(form));
      return;
    }
    if (formType === "icon-rename") {
      runSafely(() => submitIconRename(form));
      return;
    }
    if (formType === "routing-service") {
      runSafely(() => saveRoutingService(form));
    }
  }

  function attach() {
    if (!root || attached || typeof root.addEventListener !== "function") return;
    root.addEventListener("click", handleClick);
    root.addEventListener("input", handleInput);
    root.addEventListener("change", handleChange);
    root.addEventListener("submit", handleSubmit);
    attached = true;
  }

  function destroy() {
    if (root && attached && typeof root.removeEventListener === "function") {
      root.removeEventListener("click", handleClick);
      root.removeEventListener("input", handleInput);
      root.removeEventListener("change", handleChange);
      root.removeEventListener("submit", handleSubmit);
    }
    attached = false;
  }

  attach();

  return {
    show,
    hide,
    destroy,
    render,
    handleClick,
    handleInput,
    handleChange,
    handleSubmit,
    getState: () => state,
    client,
  };
}

module.exports = {
  THEME_OPTIONS,
  LANGUAGE_OPTIONS,
  SETTING_TOGGLES,
  makeSettingsPageState,
  renderSettingsPage,
  renderGeneralSection,
  renderFlagsSection,
  renderAppsSection,
  renderUniversalSection,
  renderUniversalModal,
  renderIconsSection,
  renderRoutingSection,
  renderDiagnosticsSection,
  renderUpdatesSection,
  renderBackupsSection,
  makeNewUniversalForm,
  universalFormFromProvider,
  collectUniversalForm,
  buildUniversalPayload,
  createSettingsPage,
};
