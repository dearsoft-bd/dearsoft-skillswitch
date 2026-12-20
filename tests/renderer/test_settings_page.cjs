"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const RENDERER_DIR = path.join(APP_DIR, "renderer");
const SRC_DIR = path.join(RENDERER_DIR, "src");
const BUILD_SCRIPT = path.join(APP_DIR, "scripts", "build-renderer.cjs");

const { validateDaemonRequest } = require(path.join(APP_DIR, "engine", "daemon-bridge.cjs"));
const { createDaemonClient } = require(path.join(SRC_DIR, "shell", "api.js"));
const appPage = require(path.join(SRC_DIR, "shell", "app_page.js"));
const settingsPage = require(path.join(SRC_DIR, "shell", "settings_page.js"));
const { createPageHost } = require(path.join(SRC_DIR, "shell", "pages.js"));
const { parseRoute } = require(path.join(SRC_DIR, "shell", "router.js"));
const { DEFAULT_APPS, PAGES } = require(path.join(SRC_DIR, "shell", "routes.js"));

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

function flush(rounds) {
  let chain = Promise.resolve();
  const count = rounds || 5;
  for (let i = 0; i < count; i += 1) {
    chain = chain.then(() => new Promise((resolve) => setImmediate(resolve)));
  }
  return chain;
}

function makeRoot() {
  return {
    innerHTML: "",
    handlers: {},
    addEventListener(type, fn) {
      this.handlers[type] = fn;
    },
    removeEventListener(type) {
      delete this.handlers[type];
    },
    contains() {
      return true;
    },
    querySelector() {
      return null;
    },
  };
}

function clickAction(root, dataset) {
  const btn = { dataset, tagName: "BUTTON", getAttribute: () => "" };
  root.handlers.click({
    target: {
      closest: (selector) => (selector === "[data-action]" ? btn : null),
    },
    preventDefault() {},
  });
}

test("daemon client covers settings, backups and Claude import routes", async () => {
  const calls = [];
  const bridge = {
    daemonRequest: async (method, route, body) => {
      calls.push({ method, route, body });
      return { ok: true, data: {} };
    },
  };
  const client = createDaemonClient(bridge);
  await client.getSettings();
  await client.updateSettings({ settings: { theme: "dark" } });
  await client.listApps();
  await client.getAppSettings("claude");
  await client.updateAppSettings("claude", { config_dir: "~/my-claude" });
  await client.listBackups();
  await client.createBackup("before upgrade");
  await client.restoreBackup("backup-abc");
  await client.deleteBackup("backup-abc");
  await client.claudeImportPreview();
  await client.claudeImportApply();
  await client.listUniversalProviders();
  await client.createUniversalProvider({ name: "U", base_url: "https://u.test" });
  await client.updateUniversalProvider("uni-1", { name: "U2" });
  await client.syncUniversalProvider("uni-1");
  await client.duplicateUniversalProvider("uni-1", {});
  await client.deleteUniversalProvider("uni-1");
  await client.listIcons();
  await client.createIcon({ name: "I", data: "data:image/png;base64,AAAA" });
  await client.renameIcon("icon-1", "J");
  await client.deleteIcon("icon-1");

  assert.deepEqual(
    calls.map((call) => `${call.method} ${call.route}`),
    [
      "GET /api/settings",
      "PUT /api/settings",
      "GET /api/apps",
      "GET /api/apps/claude/settings",
      "PUT /api/apps/claude/settings",
      "GET /api/backups",
      "POST /api/backups",
      "POST /api/backups/backup-abc/restore",
      "DELETE /api/backups/backup-abc",
      "GET /api/apps/claude-desktop/import-from-claude",
      "POST /api/apps/claude-desktop/import-from-claude",
      "GET /api/universal-providers",
      "POST /api/universal-providers",
      "PUT /api/universal-providers/uni-1",
      "POST /api/universal-providers/uni-1/sync",
      "POST /api/universal-providers/uni-1/duplicate",
      "DELETE /api/universal-providers/uni-1",
      "GET /api/icons",
      "POST /api/icons",
      "PUT /api/icons/icon-1",
      "DELETE /api/icons/icon-1",
    ]
  );
  for (const call of calls) {
    assert.equal(
      validateDaemonRequest(call.method, call.route, call.body).ok,
      true,
      `${call.method} ${call.route}`
    );
  }
  assert.deepEqual(calls[1].body, { settings: { theme: "dark" } });
  assert.deepEqual(calls[4].body, { config_dir: "~/my-claude" });
  assert.deepEqual(calls[6].body, { label: "before upgrade" });
  assert.equal(calls[9].body, undefined);
  assert.deepEqual(calls[10].body, {});
});

function sampleSettingsState() {
  const state = settingsPage.makeSettingsPageState();
  state.connection.connected = true;
  state.settings = {
    language: "bn",
    theme: "dark",
    close_to_tray: true,
    launch_at_startup: false,
    silent_start: true,
    preferred_terminal: "alacritty",
    backup_auto_interval_hours: 24,
    backup_retention: 12,
    usage_scripts_enabled: false,
    accounts_enabled: true,
    record_request_usage: true,
    sidebar_hidden_apps: [],
    project_switcher_enabled: false,
    auto_update_check: true,
  };
  state.featureFlags = { gateway_v2: true, accounts: false, mcp_center: false };
  state.apps = [
    {
      id: "claude",
      label: "Claude Code",
      config_dir: "/home/u/.claude",
      default_config_dir: "/home/u/.claude",
      config_dir_overridden: false,
      installed: true,
      config_files: [{ name: "settings.json", path: "/home/u/.claude/settings.json", exists: true }],
      hidden: false,
      sort_order: 0,
      options: {},
    },
    {
      id: "codex",
      label: "Codex <script>",
      config_dir: "/home/u/.codex",
      default_config_dir: "/home/u/.codex",
      config_dir_overridden: true,
      installed: false,
      config_files: [],
      hidden: false,
      sort_order: 1,
      options: {},
    },
  ];
  state.appEdits = { claude: "/home/u/custom-claude" };
  state.backups = [
    {
      id: "backup-1",
      kind: "db",
      name: "20261218-manual-abc.db",
      size_bytes: 2048,
      created_at: 1766000000,
      exists: true,
      meta: { label: "manual" },
    },
  ];
  state.confirmBackupDelete = "backup-1";
  return state;
}

test("settings markup renders sections, escaped fields and two-step backup actions", () => {
  const state = sampleSettingsState();
  const html = settingsPage.renderSettingsPage(state);
  assert.ok(html.includes("General"));
  assert.ok(html.includes("Feature flags"));
  assert.ok(html.includes("App config directories"));
  assert.ok(html.includes("Database backups"));
  assert.ok(html.includes('data-form="settings"'));
  assert.ok(html.includes('<option value="dark" selected>Dark</option>'));
  assert.ok(html.includes('<option value="bn" selected>বাংলা</option>'));
  assert.ok(html.includes('name="close_to_tray" checked'));
  assert.ok(html.includes('name="launch_at_startup"'));
  assert.ok(html.includes('data-flag="gateway_v2" checked'));
  assert.ok(html.includes('data-flag="accounts"'));
  assert.ok(html.includes('data-app-dir="claude" value="/home/u/custom-claude"'));
  assert.ok(html.includes("Per-app options (JSON)"));
  assert.ok(html.includes('data-app-options="claude"'));
  assert.ok(html.includes("custom dir"));
  assert.ok(html.includes("1/1 files present"));
  assert.ok(!html.includes("<script>"));
  assert.ok(html.includes("&lt;script&gt;"));
  assert.ok(html.includes("20261218-manual-abc.db"));
  assert.ok(html.includes("2.0 KB"));
  assert.ok(html.includes("Confirm delete"));
  assert.ok(html.includes("Restore"));

  state.connection.connected = false;
  const gate = settingsPage.renderSettingsPage(state);
  assert.ok(gate.includes('data-form="login"'));
  assert.ok(gate.includes("Connect to the local daemon"));
  assert.ok(!gate.includes("General"));
});

function makeFakeSettingsClient(overrides) {
  const opts = overrides || {};
  const calls = [];
  let settingsPayload = opts.settingsPayload || {
    settings: {
      language: "en",
      theme: "system",
      close_to_tray: true,
      launch_at_startup: false,
      silent_start: false,
      preferred_terminal: "",
      backup_auto_interval_hours: 0,
      backup_retention: 10,
      usage_scripts_enabled: false,
      accounts_enabled: false,
      record_request_usage: true,
      sidebar_hidden_apps: [],
      project_switcher_enabled: false,
      auto_update_check: true,
    },
    feature_flags: { gateway_v2: false, accounts: false, mcp_center: false },
  };
  let apps = opts.apps || [
    {
      id: "claude",
      label: "Claude Code",
      config_dir: "/home/u/.claude",
      default_config_dir: "/home/u/.claude",
      config_dir_overridden: false,
      installed: true,
      config_files: [],
      hidden: false,
      sort_order: 0,
      options: {},
    },
  ];
  let backups = opts.backups || [];
  let universalProviders = opts.universalProviders || [];
  let iconsPayload = opts.iconsPayload || {
    icons: [],
    builtin: ["openai", "claude"],
    max_bytes: 2097152,
    max_dimension: 1024,
    ref_prefix: "custom:",
  };
  const client = {
    calls,
    status: async () => opts.status || { connected: true, reachable: true },
    login: async (profile, secret) => {
      calls.push(["login", profile, secret]);
      return opts.loginResult || { ok: true };
    },
    logout: async () => ({ ok: true }),
    getSettings: async () => {
      calls.push(["getSettings"]);
      return { ok: true, data: settingsPayload };
    },
    updateSettings: async (payload) => {
      calls.push(["updateSettings", payload]);
      if (payload.settings) {
        settingsPayload = {
          ...settingsPayload,
          settings: { ...settingsPayload.settings, ...payload.settings },
        };
      }
      if (payload.feature_flags) {
        settingsPayload = {
          ...settingsPayload,
          feature_flags: { ...settingsPayload.feature_flags, ...payload.feature_flags },
        };
      }
      return { ok: true, data: settingsPayload };
    },
    listApps: async () => {
      calls.push(["listApps"]);
      return { ok: true, data: { apps } };
    },
    getAppSettings: async (appId) => ({
      ok: true,
      data: apps.find((app) => app.id === appId) || null,
    }),
    updateAppSettings: async (appId, payload) => {
      calls.push(["updateAppSettings", appId, payload]);
      apps = apps.map((app) => {
        if (app.id !== appId) return app;
        const next = { ...app };
        if (payload.config_dir !== undefined) {
          next.config_dir = payload.config_dir || app.default_config_dir;
          next.config_dir_overridden = Boolean(payload.config_dir);
        }
        if (payload.options !== undefined) next.options = payload.options;
        return next;
      });
      return { ok: true, data: apps.find((app) => app.id === appId) };
    },
    listBackups: async () => {
      calls.push(["listBackups"]);
      return { ok: true, data: { backups } };
    },
    createBackup: async (label) => {
      calls.push(["createBackup", label]);
      const backup = {
        id: "backup-new",
        kind: "db",
        name: "20261218-new.db",
        size_bytes: 4096,
        created_at: 1766000100,
        exists: true,
        meta: { label },
      };
      backups = [backup, ...backups];
      return { ok: true, data: { ok: true, backup } };
    },
    restoreBackup: async (backupId) => {
      calls.push(["restoreBackup", backupId]);
      return { ok: true, data: { ok: true } };
    },
    deleteBackup: async (backupId) => {
      calls.push(["deleteBackup", backupId]);
      backups = backups.filter((item) => item.id !== backupId);
      return { ok: true, data: { ok: true } };
    },
    listUniversalProviders: async () => {
      calls.push(["listUniversalProviders"]);
      return {
        ok: true,
        data: { universal_providers: universalProviders, presets: [] },
      };
    },
    createUniversalProvider: async (payload) => {
      calls.push(["createUniversalProvider", payload]);
      const created = {
        id: "uni-new",
        name: payload.name,
        provider_type: payload.provider_type,
        apps: payload.apps,
        base_url: payload.base_url,
        has_credential: Boolean(payload.api_key),
        models: payload.models,
        website_url: payload.website_url || "",
        icon: payload.icon || null,
        icon_color: payload.icon_color || null,
        notes: payload.notes || "",
      };
      universalProviders = [...universalProviders, created];
      return {
        ok: true,
        data: {
          ok: true,
          universal_provider: created,
          sync: { ok: true, created: 3, updated: 0, removed: 0 },
        },
      };
    },
    updateUniversalProvider: async (id, payload) => {
      calls.push(["updateUniversalProvider", id, payload]);
      let updated = null;
      universalProviders = universalProviders.map((provider) => {
        if (provider.id !== id) return provider;
        updated = {
          ...provider,
          name: payload.name,
          provider_type: payload.provider_type,
          apps: payload.apps,
          base_url: payload.base_url,
          models: payload.models,
          website_url: payload.website_url || "",
          icon: payload.icon,
          icon_color: payload.icon_color,
          notes: payload.notes || "",
          has_credential:
            payload.api_key === ""
              ? false
              : payload.api_key
                ? true
                : provider.has_credential,
        };
        return updated;
      });
      return {
        ok: true,
        data: {
          ok: true,
          universal_provider: updated,
          sync: { ok: true, created: 0, updated: 1, removed: 0 },
        },
      };
    },
    deleteUniversalProvider: async (id) => {
      calls.push(["deleteUniversalProvider", id]);
      universalProviders = universalProviders.filter((provider) => provider.id !== id);
      return { ok: true, data: { ok: true, id, removed_cards: ["card-1"] } };
    },
    syncUniversalProvider: async (id) => {
      calls.push(["syncUniversalProvider", id]);
      return {
        ok: true,
        data: {
          ok: true,
          universal_id: id,
          apps: ["claude"],
          synced: [],
          created: ["card-9"],
          updated: [],
          removed: [],
        },
      };
    },
    duplicateUniversalProvider: async (id, payload) => {
      calls.push(["duplicateUniversalProvider", id, payload]);
      const source = universalProviders.find((provider) => provider.id === id);
      const copy = {
        ...(source || { apps: {}, models: {} }),
        id: "uni-copy",
        name: "Copy of " + (source ? source.name : id),
      };
      universalProviders = [...universalProviders, copy];
      return { ok: true, data: { ok: true, universal_provider: copy, sync: null } };
    },
    listIcons: async () => {
      calls.push(["listIcons"]);
      return { ok: true, data: { ...iconsPayload } };
    },
    createIcon: async (payload) => {
      calls.push(["createIcon", payload]);
      const icon = {
        id: "icon-new",
        ref: "custom:icon-new",
        name: payload.name,
        width: 16,
        height: 16,
        size_bytes: 70,
        created_at: 1,
      };
      iconsPayload = { ...iconsPayload, icons: [...iconsPayload.icons, icon] };
      return { ok: true, data: { ok: true, icon } };
    },
    renameIcon: async (id, name) => {
      calls.push(["renameIcon", id, name]);
      let updated = null;
      iconsPayload = {
        ...iconsPayload,
        icons: iconsPayload.icons.map((icon) => {
          if (icon.id !== id) return icon;
          updated = { ...icon, name };
          return updated;
        }),
      };
      return { ok: true, data: { ok: true, icon: updated } };
    },
    deleteIcon: async (id) => {
      calls.push(["deleteIcon", id]);
      iconsPayload = {
        ...iconsPayload,
        icons: iconsPayload.icons.filter((icon) => icon.id !== id),
      };
      return { ok: true, data: { ok: true, id, usage_count: 2 } };
    },
  };
  return Object.assign(client, opts.client || {});
}

test("settings controller saves settings, flags, app dirs and backups", async () => {
  const client = makeFakeSettingsClient();
  const root = makeRoot();
  const page = settingsPage.createSettingsPage({ root, client });
  await page.show();
  assert.ok(root.innerHTML.includes("General"));
  assert.ok(root.innerHTML.includes("Feature flags"));
  assert.ok(root.innerHTML.includes("App config directories"));
  assert.ok(root.innerHTML.includes("Database backups"));
  assert.equal(typeof root.handlers.click, "function");
  assert.equal(typeof root.handlers.submit, "function");

  const settingsValues = {
    theme: "dark",
    language: "en",
    preferred_terminal: "xterm",
    backup_auto_interval_hours: "24",
    backup_retention: "15",
    close_to_tray: false,
    launch_at_startup: true,
    silent_start: false,
    auto_update_check: false,
    record_request_usage: true,
    usage_scripts_enabled: true,
    accounts_enabled: false,
    project_switcher_enabled: true,
  };
  const settingsForm = {
    dataset: { form: "settings" },
    elements: {
      namedItem: (name) => ({
        value: settingsValues[name] != null ? String(settingsValues[name]) : "",
        checked: Boolean(settingsValues[name]),
      }),
    },
  };
  root.handlers.submit({ target: settingsForm, preventDefault() {} });
  await flush();
  const updateCall = client.calls.find(
    (call) => call[0] === "updateSettings" && call[1].settings
  );
  assert.ok(updateCall);
  assert.equal(updateCall[1].settings.theme, "dark");
  assert.equal(updateCall[1].settings.preferred_terminal, "xterm");
  assert.equal(updateCall[1].settings.backup_auto_interval_hours, 24);
  assert.equal(updateCall[1].settings.backup_retention, 15);
  assert.equal(updateCall[1].settings.launch_at_startup, true);
  assert.equal(updateCall[1].settings.close_to_tray, false);
  assert.equal(updateCall[1].settings.accounts_enabled, false);
  assert.ok(root.innerHTML.includes("Settings saved."));

  root.handlers.change({ target: { dataset: { flag: "gateway_v2" }, checked: true } });
  await flush();
  const flagCall = client.calls.find(
    (call) => call[0] === "updateSettings" && call[1].feature_flags
  );
  assert.ok(flagCall);
  assert.deepEqual(flagCall[1], { feature_flags: { gateway_v2: true } });
  assert.ok(root.innerHTML.includes('data-flag="gateway_v2" checked'));

  root.handlers.input({
    target: { dataset: { appDir: "claude" }, value: "/home/u/my-claude" },
  });
  clickAction(root, { action: "save-app-dir", app: "claude" });
  await flush();
  const appCall = client.calls.find((call) => call[0] === "updateAppSettings");
  assert.ok(appCall);
  assert.equal(appCall[1], "claude");
  assert.deepEqual(appCall[2], { config_dir: "/home/u/my-claude" });
  assert.ok(root.innerHTML.includes('value="/home/u/my-claude"'));

  clickAction(root, { action: "reset-app-dir", app: "claude" });
  await flush();
  const resetCall = client.calls.filter((call) => call[0] === "updateAppSettings").pop();
  assert.deepEqual(resetCall[2], { config_dir: null });
  assert.ok(root.innerHTML.includes('value="/home/u/.claude"'));

  root.handlers.input({
    target: { dataset: { appOptions: "claude" }, value: '{"extension_sync": true}' },
  });
  clickAction(root, { action: "save-app-options", app: "claude" });
  await flush();
  const optionsCall = client.calls
    .filter((call) => call[0] === "updateAppSettings")
    .pop();
  assert.deepEqual(optionsCall[2], { options: { extension_sync: true } });
  assert.ok(root.innerHTML.includes("Saved options for Claude Code."));

  root.handlers.input({
    target: { dataset: { appOptions: "claude" }, value: "not json" },
  });
  clickAction(root, { action: "save-app-options", app: "claude" });
  assert.ok(root.innerHTML.includes("App options must be valid JSON."));

  const backupForm = {
    dataset: { form: "backup-create" },
    elements: {
      namedItem: (name) => ({ value: name === "label" ? "before upgrade" : "" }),
    },
  };
  root.handlers.submit({ target: backupForm, preventDefault() {} });
  await flush();
  assert.ok(
    client.calls.some((call) => call[0] === "createBackup" && call[1] === "before upgrade")
  );
  assert.ok(root.innerHTML.includes("20261218-new.db"));

  clickAction(root, { action: "delete-backup", backup: "backup-new" });
  assert.ok(root.innerHTML.includes("Confirm delete"));
  clickAction(root, { action: "delete-backup", backup: "backup-new" });
  await flush();
  assert.ok(
    client.calls.some((call) => call[0] === "deleteBackup" && call[1] === "backup-new")
  );

  root.handlers.submit({ target: backupForm, preventDefault() {} });
  await flush();
  clickAction(root, { action: "restore-backup", backup: "backup-new" });
  assert.ok(root.innerHTML.includes("Confirm restore"));
  clickAction(root, { action: "restore-backup", backup: "backup-new" });
  await flush();
  assert.ok(
    client.calls.some((call) => call[0] === "restoreBackup" && call[1] === "backup-new")
  );
  assert.ok(root.innerHTML.includes("Backup restored."));
});

test("settings controller offers daemon login when disconnected", async () => {
  let connected = false;
  let client = null;
  client = makeFakeSettingsClient({
    client: {
      status: async () => ({ connected, reachable: connected }),
      login: async (profile, secret) => {
        client.calls.push(["login", profile, secret]);
        connected = true;
        return { ok: true };
      },
    },
  });
  const root = makeRoot();
  const page = settingsPage.createSettingsPage({ root, client });
  await page.show();
  assert.ok(root.innerHTML.includes('data-form="login"'));
  const loginForm = {
    dataset: { form: "login" },
    elements: {
      namedItem: (name) => ({
        value: name === "profile" ? "default" : name === "secret" ? "pw" : "",
      }),
    },
  };
  root.handlers.submit({ target: loginForm, preventDefault() {} });
  await flush();
  assert.ok(client.calls.some((call) => call[0] === "login" && call[2] === "pw"));
  assert.ok(root.innerHTML.includes("General"));
});

test("page host delegates settings routes to page factories", () => {
  function makeEl() {
    return {
      hidden: false,
      innerHTML: "",
      listeners: {},
      classList: { toggle() {} },
      addEventListener(type, fn) {
        this.listeners[type] = fn;
      },
      removeEventListener(type) {
        delete this.listeners[type];
      },
    };
  }
  const dashboardEl = makeEl();
  const pageEl = makeEl();
  let created = null;
  let createdCount = 0;
  let shown = null;
  let hidden = 0;
  const host = createPageHost({
    dashboardEl,
    pageEl,
    onNavigate: () => {},
    getPages: () => PAGES,
    getApps: () => DEFAULT_APPS,
    pageFactories: {
      settings: (opts) => {
        created = opts;
        createdCount += 1;
        return {
          show: (info) => {
            shown = info;
            return Promise.resolve();
          },
          hide: () => {
            hidden += 1;
          },
        };
      },
    },
  });
  const info = host.show(parseRoute("#/settings"));
  assert.equal(info.kind, "page");
  assert.equal(created.root, pageEl);
  assert.equal(shown.title, "Settings");
  assert.equal(createdCount, 1);
  host.show(parseRoute("#/mcp"));
  assert.ok(hidden >= 1);
  assert.ok(pageEl.innerHTML.includes("MCP"));
  host.show(parseRoute("#/settings"));
  assert.equal(createdCount, 1);
  host.show(parseRoute("#/dashboard"));
  assert.equal(dashboardEl.hidden, false);
  assert.equal(pageEl.hidden, true);
});

test("Claude Desktop import panel renders preview and applies", async () => {
  const previewFixture = {
    source_app: "claude",
    target_app: "claude-desktop",
    create_count: 1,
    skip_count: 1,
    skipped: ["c2"],
    official: { action: "create", preset_id: "claude-desktop:official" },
    items: [
      {
        source_card_id: "c1",
        name: "Acme <b>",
        action: "create",
        mode: "direct",
        base_url: "https://api.acme.test",
        upstream_format: "anthropic_messages",
        has_credential: true,
        models: ["m1"],
        mappings: [],
      },
      { source_card_id: "c2", name: "Official", action: "skip", reason: "official_source" },
    ],
  };
  const resultFixture = {
    ok: true,
    created: ["new-card"],
    skipped: ["c2"],
    official: { action: "create", card_id: "off-1" },
    items: [
      {
        source_card_id: "c1",
        name: "Acme",
        action: "create",
        mode: "direct",
        base_url: "https://api.acme.test",
        has_credential: true,
        models: ["m1"],
        mappings: [],
        created_card_id: "new-card",
      },
    ],
  };

  const state = appPage.makeAppPageState("claude-desktop", {
    title: "Claude Desktop",
    description: "",
  });
  state.connection.connected = true;
  state.status = { active_card: null, state: { active_card_id: null } };
  state.claudeImport = {
    loaded: true,
    loading: false,
    applying: false,
    error: "",
    result: null,
    preview: previewFixture,
  };
  let html = appPage.renderAppPage(state);
  assert.ok(html.includes("Import from Claude Code"));
  assert.ok(html.includes("Import now"));
  assert.ok(html.includes("Acme &lt;b&gt;"));
  assert.ok(html.includes("official_source"));
  assert.ok(html.includes("credential copied"));
  assert.ok(html.includes('data-action="import-apply"'));

  state.claudeImport.preview = null;
  state.claudeImport.result = resultFixture;
  html = appPage.renderAppPage(state);
  assert.ok(html.includes("Import complete"));
  assert.ok(html.includes("Claude Desktop Official created"));

  const calls = [];
  const client = {
    calls,
    status: async () => ({ connected: true, reachable: true }),
    listCards: async () => ({ ok: true, data: { cards: [] } }),
    appStatus: async () => ({
      ok: true,
      data: { active_card: null, state: { active_card_id: null } },
    }),
    claudeImportPreview: async () => {
      calls.push(["preview"]);
      return { ok: true, data: previewFixture };
    },
    claudeImportApply: async () => {
      calls.push(["apply"]);
      return { ok: true, data: resultFixture };
    },
    login: async () => ({ ok: true }),
    logout: async () => ({ ok: true }),
  };
  const root = makeRoot();
  const page = appPage.createAppPage({ root, client, getApps: () => DEFAULT_APPS });
  await page.show("claude-desktop", { title: "Claude Desktop", description: "" });
  assert.ok(root.innerHTML.includes("Import from Claude Code"));
  clickAction(root, { action: "import-preview" });
  await flush();
  assert.ok(calls.some((call) => call[0] === "preview"));
  assert.ok(root.innerHTML.includes("Import now"));
  clickAction(root, { action: "import-apply" });
  await flush();
  assert.ok(calls.some((call) => call[0] === "apply"));
  assert.ok(root.innerHTML.includes("Import complete"));
});

test("universal provider payload validation", () => {
  const base = settingsPage.makeNewUniversalForm();
  const built = settingsPage.buildUniversalPayload(
    {
      ...base,
      name: "Gateway",
      provider_type: "newapi",
      base_url: "https://gw.test",
      api_key: "sk",
      sync: true,
      apps: { claude: true, codex: false, gemini: true },
      models: {
        claude: { model: "m1", haikuModel: "", sonnetModel: "s", opusModel: "", fableModel: "" },
        codex: { model: "gpt-5", reasoningEffort: "high" },
        gemini: { model: "gem" },
      },
    },
    { isNew: true }
  );
  assert.equal(built.ok, true);
  assert.equal(built.payload.name, "Gateway");
  assert.equal(built.payload.api_key, "sk");
  assert.equal(built.payload.sync, true);
  assert.deepEqual(built.payload.apps, { claude: true, codex: false, gemini: true });
  assert.equal(built.payload.models.claude.sonnetModel, "s");
  assert.equal(built.payload.models.codex.reasoningEffort, "high");
  assert.equal(built.payload.icon, null);

  const edit = settingsPage.buildUniversalPayload(
    {
      ...base,
      name: "Gateway",
      base_url: "https://gw.test",
      api_key: "",
      clear_api_key: true,
      sync: false,
    },
    { isNew: false }
  );
  assert.equal(edit.ok, true);
  assert.equal(edit.payload.api_key, "");
  assert.equal(edit.payload.sync, false);

  assert.equal(
    settingsPage.buildUniversalPayload({ ...base, name: "", base_url: "https://x.test" }, { isNew: true }).ok,
    false
  );
  assert.equal(
    settingsPage.buildUniversalPayload({ ...base, name: "X", base_url: "ftp://x" }, { isNew: true }).ok,
    false
  );
  assert.equal(
    settingsPage.buildUniversalPayload(
      { ...base, name: "X", base_url: "https://x.test", apps: { claude: false, codex: false, gemini: false } },
      { isNew: true }
    ).ok,
    false
  );
  assert.equal(
    settingsPage.buildUniversalPayload(
      { ...base, name: "X", base_url: "https://x.test", icon_color: "green" },
      { isNew: true }
    ).ok,
    false
  );
});

test("settings markup and controller cover universal providers and custom icons", async () => {
  const universal = {
    id: "uni-1",
    name: "Gateway One",
    provider_type: "newapi",
    apps: { claude: true, codex: false, gemini: true },
    base_url: "https://gw.test",
    has_credential: true,
    models: { claude: { model: "m1" }, codex: {}, gemini: { model: "g1" } },
    website_url: "",
    icon: "newapi",
    icon_color: "#00A67E",
    notes: "",
  };
  const client = makeFakeSettingsClient({
    universalProviders: [universal],
    iconsPayload: {
      icons: [
        {
          id: "icon-1",
          ref: "custom:icon-1",
          name: "My Logo",
          width: 64,
          height: 64,
          size_bytes: 1200,
          created_at: 1,
        },
      ],
      builtin: ["openai", "claude"],
      max_bytes: 2097152,
      max_dimension: 1024,
      ref_prefix: "custom:",
    },
  });
  const root = makeRoot();
  const page = settingsPage.createSettingsPage({ root, client });
  await page.show();
  assert.ok(root.innerHTML.includes("Universal providers"));
  assert.ok(root.innerHTML.includes("Gateway One"));
  assert.ok(root.innerHTML.includes("vault key"));
  assert.ok(root.innerHTML.includes("Custom icons"));
  assert.ok(root.innerHTML.includes("My Logo"));
  assert.ok(root.innerHTML.includes("custom:icon-1"));
  assert.ok(root.innerHTML.includes("Built-in icons"));

  clickAction(root, { action: "universal-new" });
  assert.ok(root.innerHTML.includes('data-form="universal"'));
  assert.ok(root.innerHTML.includes("Add universal provider"));
  const values = {
    name: "My Gateway",
    provider_type: "newapi",
    base_url: "https://mygw.test",
    api_key: "sk-uni-secret",
    website_url: "https://mygw.test/site",
    icon: "newapi",
    icon_color: "#112233",
    notes: "shared",
    app_claude: true,
    app_codex: true,
    app_gemini: false,
    claude_model: "claude-sonnet-4-5",
    claude_haikuModel: "h",
    claude_sonnetModel: "s",
    claude_opusModel: "o",
    claude_fableModel: "",
    codex_model: "gpt-5",
    codex_reasoningEffort: "high",
    gemini_model: "gemini-2.5-pro",
    sync: true,
  };
  const universalForm = {
    dataset: { form: "universal" },
    elements: {
      namedItem: (name) => ({
        value: values[name] != null ? String(values[name]) : "",
        checked: Boolean(values[name]),
      }),
    },
  };
  root.handlers.submit({ target: universalForm, preventDefault() {} });
  await flush();
  const createCall = client.calls.find((call) => call[0] === "createUniversalProvider");
  assert.ok(createCall);
  assert.equal(createCall[1].name, "My Gateway");
  assert.equal(createCall[1].api_key, "sk-uni-secret");
  assert.deepEqual(createCall[1].apps, { claude: true, codex: true, gemini: false });
  assert.equal(createCall[1].models.codex.reasoningEffort, "high");
  assert.equal(createCall[1].sync, true);
  assert.ok(root.innerHTML.includes("Created universal provider"));
  assert.ok(root.innerHTML.includes("My Gateway"));

  clickAction(root, { action: "universal-edit", universal: "uni-1" });
  assert.ok(root.innerHTML.includes("Edit universal provider"));
  assert.ok(root.innerHTML.includes('data-form="universal"'));
  assert.ok(root.innerHTML.includes("Clear stored API key"));
  clickAction(root, { action: "universal-close" });
  assert.ok(!root.innerHTML.includes('data-form="universal"'));

  clickAction(root, { action: "universal-sync", universal: "uni-1" });
  await flush();
  assert.ok(
    client.calls.some((call) => call[0] === "syncUniversalProvider" && call[1] === "uni-1")
  );
  assert.ok(root.innerHTML.includes('Synced &quot;Gateway One&quot;'));

  clickAction(root, { action: "universal-duplicate", universal: "uni-1" });
  await flush();
  assert.ok(client.calls.some((call) => call[0] === "duplicateUniversalProvider"));
  assert.ok(root.innerHTML.includes("Copy of Gateway One"));

  clickAction(root, { action: "universal-delete", universal: "uni-1" });
  assert.ok(root.innerHTML.includes("Confirm delete"));
  clickAction(root, { action: "universal-delete", universal: "uni-1" });
  await flush();
  assert.ok(
    client.calls.some((call) => call[0] === "deleteUniversalProvider" && call[1] === "uni-1")
  );
  assert.ok(root.innerHTML.includes("linked card(s)"));

  page.getState().icons.uploadDataUrl = "data:image/png;base64,AAAA";
  const uploadForm = {
    dataset: { form: "icon-upload" },
    elements: {
      namedItem: (name) => ({ value: name === "name" ? "Uploaded Logo" : "" }),
    },
  };
  root.handlers.submit({ target: uploadForm, preventDefault() {} });
  await flush();
  const iconCall = client.calls.find((call) => call[0] === "createIcon");
  assert.ok(iconCall);
  assert.equal(iconCall[1].name, "Uploaded Logo");
  assert.equal(iconCall[1].data, "data:image/png;base64,AAAA");
  assert.ok(root.innerHTML.includes("Uploaded Logo"));

  clickAction(root, { action: "icon-rename", icon: "icon-1" });
  assert.ok(root.innerHTML.includes('data-form="icon-rename"'));
  const renameForm = {
    dataset: { form: "icon-rename" },
    elements: { namedItem: () => ({ value: "Renamed Logo" }) },
  };
  root.handlers.submit({ target: renameForm, preventDefault() {} });
  await flush();
  assert.ok(
    client.calls.some(
      (call) => call[0] === "renameIcon" && call[1] === "icon-1" && call[2] === "Renamed Logo"
    )
  );
  assert.ok(root.innerHTML.includes("Renamed Logo"));

  clickAction(root, { action: "icon-delete", icon: "icon-1" });
  assert.ok(root.innerHTML.includes("Click Confirm delete to remove this icon"));
  clickAction(root, { action: "icon-delete", icon: "icon-1" });
  await flush();
  assert.ok(client.calls.some((call) => call[0] === "deleteIcon" && call[1] === "icon-1"));
  assert.ok(root.innerHTML.includes("still referenced by 2 card(s)"));
});

test("renderer sources parse and bundle includes settings page", () => {
  for (const file of [
    "shell/api.js",
    "shell/app_page.js",
    "shell/settings_page.js",
    "shell/pages.js",
    "shell/app.js",
  ]) {
    const check = spawnSync(process.execPath, ["--check", path.join(SRC_DIR, file)], {
      encoding: "utf8",
    });
    assert.equal(check.status, 0, `${file}: ${check.stderr}`);
  }
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "dss-settings-page-"));
  try {
    const out = path.join(tmpDir, "app.js");
    const res = spawnSync(
      process.execPath,
      [BUILD_SCRIPT, "--renderer-dir", RENDERER_DIR, "--out", out],
      { encoding: "utf8" }
    );
    assert.equal(res.status, 0, res.stderr || res.stdout);
    const bundle = fs.readFileSync(out, "utf8");
    assert.ok(bundle.includes('"shell/settings_page.js"'));
    assert.ok(bundle.includes("createSettingsPage"));
    assert.ok(bundle.includes("renderClaudeImportPanel"));
    const syntax = spawnSync(process.execPath, ["--check", out], { encoding: "utf8" });
    assert.equal(syntax.status, 0, syntax.stderr);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

async function main() {
  let passed = 0;
  let failed = 0;
  for (const item of tests) {
    try {
      await item.fn();
      passed += 1;
    } catch (error) {
      failed += 1;
      console.error(`FAIL: ${item.name}`);
      console.error(error && error.stack ? error.stack : error);
      process.exitCode = 1;
    }
  }
  if (!failed) console.log(`renderer settings page tests: ${passed} passed`);
}

main();
