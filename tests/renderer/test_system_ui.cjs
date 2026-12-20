"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const RENDERER_DIR = path.join(APP_DIR, "renderer");
const SRC_DIR = path.join(RENDERER_DIR, "src");

const systemPage = require(path.join(SRC_DIR, "shell", "system_page.js"));
const { PAGES } = require(path.join(SRC_DIR, "shell", "routes.js"));

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

function flush(rounds) {
  let chain = Promise.resolve();
  const count = rounds || 24;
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

function formWith(dataset, values) {
  return {
    dataset,
    elements: {
      namedItem: (name) => ({
        value: values[name] != null ? String(values[name]) : "",
        checked: Boolean(values[name]),
      }),
    },
  };
}

const PROJECTS = [
  {
    id: "proj-1",
    name: "Alpha",
    path: "/work/alpha",
    description: "First project",
    is_active: true,
    summary: { mcp_servers: 2, mcp_bindings: 3, prompts: 1, prompt_states: 0, skills: 2, skill_bindings: 1 },
  },
  {
    id: "proj-2",
    name: "Beta",
    path: "",
    description: "",
    is_active: false,
    summary: { mcp_servers: 1, prompts: 2, skills: 0 },
  },
];

const BACKUPS = [
  { id: "20261218-100000-before.sqlite3", label: "before", size_bytes: 4096, created_at: 1700000000 },
  { id: "20261218-110000-nightly.sqlite3", label: "nightly", size_bytes: 8192, created_at: 1700003600 },
];

const CLOUD_CONFIG = {
  provider: "webdav",
  enabled: true,
  encryption: true,
  auto_sync: true,
  url: "https://dav.example.com/root",
  username: "alice",
  endpoint: "",
  bucket: "",
  prefix: "backups/switch",
  region: "us-east-1",
  has_password: true,
  has_access_key_id: false,
  has_secret_access_key: false,
  remote_file: "dearsoft-skillswitch-sync.json",
  last_sync_at: 1700000100,
};

const EMPTY_ENV = {
  entries: [],
  conflicts: [],
  conflict_count: 0,
  unset_commands: [],
};

function renderState() {
  const state = systemPage.makeSystemState();
  state.projects = JSON.parse(JSON.stringify(PROJECTS));
  state.activeProjectId = "proj-1";
  state.projectsLoaded = true;
  state.dataInfo = {
    db_name: "skillswitch.db",
    db_size_bytes: 2048,
    data_dir: "/home/u/.local/share/dearsoft-skillswitch",
    table_count: 12,
    backup_count: 2,
  };
  state.backups = JSON.parse(JSON.stringify(BACKUPS));
  state.backupSettings = { auto_interval_hours: 24, retention_count: 10 };
  state.sqlExport = {
    filename: "dearsoft-skillswitch-export.sql",
    sql: "INSERT OR REPLACE INTO demo VALUES ('a');",
    table_count: 4,
    row_count: 9,
    size_bytes: 512,
    redacted_columns: [{ table: "demo", column: "api_key" }],
  };
  state.sqlImportResult = {
    ok: true,
    dry_run: true,
    statement_count: 3,
    tables: ["providers", "demo"],
  };
  state.cloudConfig = JSON.parse(JSON.stringify(CLOUD_CONFIG));
  state.cloudForm = {
    provider: "webdav",
    enabled: true,
    encryption: true,
    auto_sync: true,
    url: "https://dav.example.com/root",
    username: "alice",
    password: "",
    endpoint: "http://127.0.0.1:9000",
    bucket: "bucket-1",
    prefix: "backups/switch",
    region: "ap-south-1",
    access_key_id: "",
    secret_access_key: "",
    has_password: true,
    has_access_key_id: true,
    has_secret_access_key: false,
    remote_file: "dearsoft-skillswitch-sync.json",
  };
  state.deepLinkUrl = "ccswitch://v1/import?resource=provider&app=claude&name=X";
  state.deepLinkResult = {
    resource: "provider",
    scheme: "ccswitch",
    risk_level: "high",
    requires_confirmation: true,
    risk_flags: [{ id: "usage_script", severity: "high", message: "Usage script requires review." }],
    preview: { app: "claude", name: "X", has_api_key: true, api_key_masked: "sk-…56" },
  };
  return state;
}

test("System page registers route and renders all tabs", () => {
  assert.ok(PAGES.some((page) => page.id === "system" && page.milestone === "M5"));
  const state = renderState();
  let html = systemPage.renderSystemPage(state);
  assert.ok(html.includes('data-page="system"'));
  assert.ok(html.includes('data-action="system-tab" data-tab="projects"'));
  assert.ok(html.includes('data-action="system-tab" data-tab="data"'));
  assert.ok(html.includes('data-action="system-tab" data-tab="cloud"'));
  assert.ok(html.includes('data-action="system-tab" data-tab="deeplink"'));
  assert.ok(html.includes('data-role="projects-tab"'));
  assert.ok(html.includes('data-project-id="proj-1"'));
  assert.ok(html.includes("Alpha"));
  assert.ok(html.includes("First project"));
  assert.ok(html.includes("MCP 2 · Prompts 1 · Skills 2"));
  assert.ok(html.includes("MCP 1 · Prompts 2 · Skills 0"));
  assert.ok(html.includes("Active"));
  state.projectConfirm = "switch:proj-2";
  html = systemPage.renderSystemPage(state);
  assert.ok(html.includes("Confirm switch"));
  state.projectEditor = { id: null, name: "New", path: "/p", description: "D", error: "Bad name" };
  html = systemPage.renderSystemPage(state);
  assert.ok(html.includes('data-modal="project-editor"'));
  assert.ok(html.includes('data-form="project-save"'));
  assert.ok(html.includes("Bad name"));

  state.tab = "data";
  state.backupConfirm = "restore:20261218-100000-before.sqlite3";
  state.backupRenameId = "20261218-110000-nightly.sqlite3";
  html = systemPage.renderSystemPage(state);
  assert.ok(html.includes('data-role="data-tab"'));
  assert.ok(html.includes('data-role="data-info"'));
  assert.ok(html.includes("/home/u/.local/share/dearsoft-skillswitch"));
  assert.ok(html.includes('data-role="sql-tools"'));
  assert.ok(html.includes('data-role="sql-export-result"'));
  assert.ok(html.includes("INSERT OR REPLACE INTO demo"));
  assert.ok(html.includes("1 redacted columns"));
  assert.ok(html.includes('data-role="sql-import-result"'));
  assert.ok(html.includes("Dry run"));
  assert.ok(html.includes('data-action="sql-import-apply"'));
  assert.ok(html.includes('data-role="backup-manager"'));
  assert.ok(html.includes("Confirm restore"));
  assert.ok(html.includes('data-form="backup-rename"'));
  assert.ok(html.includes("Save name"));
  assert.ok(html.includes("nightly"));

  state.tab = "cloud";
  state.cloudConfirm = "restore";
  html = systemPage.renderSystemPage(state);
  assert.ok(html.includes('data-role="cloud-tab"'));
  assert.ok(html.includes('data-form="cloud-config"'));
  assert.ok(html.includes('value="https://dav.example.com/root"'));
  assert.ok(html.includes("Stored – leave blank to keep"));
  assert.ok(html.includes('option value="webdav" selected'));
  assert.ok(html.includes('data-action="cloud-test"'));
  assert.ok(html.includes("Confirm restore from cloud"));
  assert.ok(html.includes("Confirm restore from cloud"));
  state.cloudResult = { ok: true, reachable: true, http_status: 200, message: "Connection reachable." };
  html = systemPage.renderSystemPage(state);
  assert.ok(html.includes('data-role="cloud-result"'));
  assert.ok(html.includes("Connection reachable."));

  state.tab = "deeplink";
  html = systemPage.renderSystemPage(state);
  assert.ok(html.includes('data-role="deeplink-tab"'));
  assert.ok(html.includes('data-form="deep-link-preview"'));
  assert.ok(html.includes("Usage script requires review."));
  assert.ok(html.includes("sk-…56"));
  assert.ok(html.includes("preview only"));
  assert.ok(html.includes("ccswitch://v1/import?resource=provider&amp;app=claude&amp;name=X"));
});

test("System controller manages projects: create, edit, capture, switch, delete", async () => {
  const calls = [];
  let projects = [];
  const clone = (value) => JSON.parse(JSON.stringify(value));
  const client = {
    listProjects: async () => {
      calls.push({ name: "listProjects" });
      return {
        ok: true,
        data: { projects: clone(projects), active_project_id: projects.find((p) => p.is_active)?.id || null },
      };
    },
    createProject: async (payload) => {
      calls.push({ name: "createProject", args: [payload] });
      const project = { id: "proj-new", ...payload, is_active: false, summary: { mcp_servers: 1 } };
      projects.push(project);
      return { ok: true, data: { ok: true, project } };
    },
    updateProject: async (id, payload) => {
      calls.push({ name: "updateProject", args: [id, payload] });
      const project = projects.find((item) => item.id === id);
      Object.assign(project, payload);
      return { ok: true, data: { ok: true, project } };
    },
    captureProject: async (id) => {
      calls.push({ name: "captureProject", args: [id] });
      return { ok: true, data: { ok: true, project: projects.find((p) => p.id === id) } };
    },
    switchProject: async (id) => {
      calls.push({ name: "switchProject", args: [id] });
      for (const item of projects) item.is_active = item.id === id;
      return { ok: true, data: { ok: true, active_project_id: id, restart_notice: "Switched. Restart app sessions." } };
    },
    deleteProject: async (id) => {
      calls.push({ name: "deleteProject", args: [id] });
      projects = projects.filter((item) => item.id !== id);
      return { ok: true, data: { ok: true, id } };
    },
  };
  const root = makeRoot();
  const page = systemPage.createSystemPage({ root, client });
  await page.show();
  await flush();
  assert.ok(root.innerHTML.includes("No projects yet"));

  clickAction(root, { action: "project-new" });
  assert.ok(root.innerHTML.includes('data-modal="project-editor"'));
  const beforeCreate = calls.filter((c) => c.name === "createProject").length;
  root.handlers.submit({
    target: formWith({ form: "project-save" }, { name: "", path: "", description: "" }),
    preventDefault() {},
  });
  await flush();
  assert.equal(calls.filter((c) => c.name === "createProject").length, beforeCreate);
  assert.ok(root.innerHTML.includes("Project name is required."));
  root.handlers.submit({
    target: formWith({ form: "project-save" }, { name: "Alpha", path: "/work/alpha", description: "First" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "createProject").pop().args, [
    { name: "Alpha", path: "/work/alpha", description: "First" },
  ]);
  assert.ok(root.innerHTML.includes("Project created."));
  assert.ok(root.innerHTML.includes('data-project-id="proj-new"'));
  assert.ok(!root.innerHTML.includes('data-modal="project-editor"'));

  clickAction(root, { action: "project-edit", projectId: "proj-new" });
  root.handlers.submit({
    target: formWith({ form: "project-save" }, { name: "Alpha 2", path: "/work/a2", description: "Edited" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "updateProject").pop().args, [
    "proj-new",
    { name: "Alpha 2", path: "/work/a2", description: "Edited" },
  ]);
  assert.ok(root.innerHTML.includes("Project updated."));
  assert.ok(root.innerHTML.includes("Alpha 2"));

  clickAction(root, { action: "project-capture", projectId: "proj-new" });
  assert.ok(root.innerHTML.includes("Confirm capture"));
  clickAction(root, { action: "project-capture", projectId: "proj-new" });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "captureProject").pop().args, ["proj-new"]);
  assert.ok(root.innerHTML.includes("Project snapshot updated."));

  clickAction(root, { action: "project-switch", projectId: "proj-new" });
  assert.ok(root.innerHTML.includes("Confirm switch"));
  clickAction(root, { action: "project-switch", projectId: "proj-new" });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "switchProject").pop().args, ["proj-new"]);
  assert.ok(root.innerHTML.includes("Switched. Restart app sessions."));
  assert.ok(root.innerHTML.includes("Active"));

  clickAction(root, { action: "project-delete", projectId: "proj-new" });
  assert.ok(root.innerHTML.includes("Confirm delete"));
  clickAction(root, { action: "project-delete", projectId: "proj-new" });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "deleteProject").pop().args, ["proj-new"]);
  assert.ok(root.innerHTML.includes("Project deleted."));
  assert.ok(!root.innerHTML.includes('data-project-id="proj-new"'));
});

test("System controller handles data, SQL and backups", async () => {
  const calls = [];
  let backups = JSON.parse(JSON.stringify(BACKUPS));
  const clone = (v) => JSON.parse(JSON.stringify(v));
  const client = {
    listProjects: async () => ({ ok: true, data: { projects: [], active_project_id: null } }),
    dataInfo: async () => {
      calls.push({ name: "dataInfo" });
      return {
        ok: true,
        data: { db_name: "skillswitch.db", db_size_bytes: 2048, data_dir: "/data", table_count: 12, backup_count: backups.length },
      };
    },
    listDbBackups: async () => {
      calls.push({ name: "listDbBackups" });
      return { ok: true, data: { backups: clone(backups), settings: { auto_interval_hours: 24, retention_count: 10 } } };
    },
    exportSql: async (includeUsage) => {
      calls.push({ name: "exportSql", args: [includeUsage] });
      return {
        ok: true,
        data: { filename: "dearsoft-skillswitch-export.sql", sql: "CREATE TABLE IF NOT EXISTS a (id TEXT);", table_count: 1, row_count: 2, size_bytes: 100, redacted_columns: [] },
      };
    },
    importSql: async (payload) => {
      calls.push({ name: "importSql", args: [payload] });
      return {
        ok: true,
        data: { ok: true, dry_run: Boolean(payload.dry_run), imported: !payload.dry_run, statement_count: 2, tables: ["providers"], safety_backup: payload.dry_run ? null : { id: "pre.sqlite3", label: "pre-sql-import" } },
      };
    },
    updateDbBackupSettings: async (payload) => {
      calls.push({ name: "updateDbBackupSettings", args: [payload] });
      return { ok: true, data: { ok: true, ...payload } };
    },
    createDbBackup: async (label) => {
      calls.push({ name: "createDbBackup", args: [label] });
      backups.unshift({ id: "20261218-120000-" + label + ".sqlite3", label, size_bytes: 1024, created_at: 1700004000 });
      return { ok: true, data: { ok: true, backup: backups[0] } };
    },
    renameDbBackup: async (id, label) => {
      calls.push({ name: "renameDbBackup", args: [id, label] });
      const item = backups.find((b) => b.id === id);
      item.label = label;
      item.id = "20261218-120000-" + label + ".sqlite3";
      return { ok: true, data: { ok: true, backup: clone(item) } };
    },
    restoreDbBackup: async (id) => {
      calls.push({ name: "restoreDbBackup", args: [id] });
      return { ok: true, data: { ok: true, restored: id, safety_backup: { id: "pre.sqlite3" } } };
    },
    deleteDbBackup: async (id) => {
      calls.push({ name: "deleteDbBackup", args: [id] });
      backups = backups.filter((b) => b.id !== id);
      return { ok: true, data: { ok: true, deleted: id } };
    },
  };
  const root = makeRoot();
  const page = systemPage.createSystemPage({ root, client });
  await page.show();
  await flush();
  clickAction(root, { action: "system-tab", tab: "data" });
  await flush();
  assert.ok(calls.some((c) => c.name === "dataInfo"));
  assert.ok(root.innerHTML.includes('data-role="data-tab"'));
  assert.ok(root.innerHTML.includes("nightly"));

  clickAction(root, { action: "data-export-sql" });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "exportSql").pop().args, [false]);
  assert.ok(root.innerHTML.includes('data-role="sql-export-result"'));
  assert.ok(root.innerHTML.includes("CREATE TABLE IF NOT EXISTS a"));

  page.handleInput({ target: { name: "sql", value: "INSERT INTO providers (id) VALUES ('x');" } });
  clickAction(root, { action: "sql-import-apply" });
  assert.equal(calls.filter((c) => c.name === "importSql").length, 0);
  assert.ok(root.innerHTML.includes("Confirm import"));
  clickAction(root, { action: "sql-import-apply" });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "importSql").pop().args, [
    { sql: "INSERT INTO providers (id) VALUES ('x');", dry_run: false },
  ]);
  assert.ok(root.innerHTML.includes("SQL import completed."));
  assert.ok(root.innerHTML.includes("safety backup: pre.sqlite3"));

  root.handlers.submit({
    target: formWith({ form: "sql-import" }, { sql: "INSERT INTO providers (id) VALUES ('y');" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "importSql").pop().args, [
    { sql: "INSERT INTO providers (id) VALUES ('y');", dry_run: true },
  ]);

  root.handlers.submit({
    target: formWith({ form: "backup-settings" }, { auto_interval_hours: "12", retention_count: "5" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "updateDbBackupSettings").pop().args, [
    { auto_interval_hours: 12, retention_count: 5 },
  ]);
  root.handlers.submit({
    target: formWith({ form: "backup-create" }, { label: "nightly" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "createDbBackup").pop().args, ["nightly"]);
  assert.ok(root.innerHTML.includes("Backup created."));
  assert.ok(root.innerHTML.includes("20261218-120000-nightly.sqlite3"));

  clickAction(root, { action: "backup-rename", backupId: "20261218-120000-nightly.sqlite3" });
  assert.ok(root.innerHTML.includes('data-form="backup-rename"'));
  root.handlers.submit({
    target: formWith({ form: "backup-rename", backupId: "20261218-120000-nightly.sqlite3" }, { label: "renamed" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "renameDbBackup").pop().args, [
    "20261218-120000-nightly.sqlite3",
    "renamed",
  ]);
  assert.ok(root.innerHTML.includes("Backup renamed."));

  const renamedId = "20261218-120000-renamed.sqlite3";
  clickAction(root, { action: "backup-restore", backupId: renamedId });
  assert.ok(root.innerHTML.includes("Confirm restore"));
  clickAction(root, { action: "backup-restore", backupId: renamedId });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "restoreDbBackup").pop().args, [renamedId]);
  assert.ok(root.innerHTML.includes("Backup restored."));

  clickAction(root, { action: "backup-delete", backupId: renamedId });
  assert.ok(root.innerHTML.includes("Confirm delete"));
  clickAction(root, { action: "backup-delete", backupId: renamedId });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "deleteDbBackup").pop().args, [renamedId]);
  assert.ok(root.innerHTML.includes("Backup deleted."));
});

test("System controller handles cloud config/actions and deep-link preview", async () => {
  const calls = [];
  let config = JSON.parse(JSON.stringify(CLOUD_CONFIG));
  const client = {
    listProjects: async () => ({ ok: true, data: { projects: [], active_project_id: null } }),
    getCloudSyncConfig: async () => {
      calls.push({ name: "getCloudSyncConfig" });
      return { ok: true, data: JSON.parse(JSON.stringify(config)) };
    },
    updateCloudSyncConfig: async (payload) => {
      calls.push({ name: "updateCloudSyncConfig", args: [payload] });
      config = { ...config, ...payload, has_password: Boolean(payload.password) || config.has_password };
      return { ok: true, data: { ok: true, ...JSON.parse(JSON.stringify(config)) } };
    },
    testCloudSync: async () => {
      calls.push({ name: "testCloudSync" });
      return { ok: true, data: { ok: true, reachable: true, http_status: 200, message: "Connection reachable." } };
    },
    uploadCloudSync: async () => {
      calls.push({ name: "uploadCloudSync" });
      return { ok: true, data: { ok: true, encrypted: true, bytes: 1234, remote_file: "dearsoft-skillswitch-sync.json" } };
    },
    downloadCloudSync: async () => {
      calls.push({ name: "downloadCloudSync" });
      return { ok: true, data: { ok: true, encrypted: true, sql: "CREATE TABLE IF NOT EXISTS x (id TEXT);", remote_file: "dearsoft-skillswitch-sync.json" } };
    },
    restoreCloudSync: async (payload) => {
      calls.push({ name: "restoreCloudSync", args: [payload] });
      return { ok: true, data: { ok: true, encrypted: true, import: { imported: true, safety_backup: { id: "pre.sqlite3" } } } };
    },
    previewDeepLink: async (url) => {
      calls.push({ name: "previewDeepLink", args: [url] });
      return {
        ok: true,
        data: {
          resource: "provider",
          scheme: "ccswitch",
          risk_level: "medium",
          requires_confirmation: true,
          risk_flags: [{ id: "secret_in_link", severity: "medium", message: "Link contains an API key." }],
          preview: { app: "claude", name: "Relay", has_api_key: true, api_key_masked: "sk-…56" },
        },
      };
    },
  };
  const root = makeRoot();
  const page = systemPage.createSystemPage({ root, client });
  await page.show();
  await flush();
  clickAction(root, { action: "system-tab", tab: "cloud" });
  await flush();
  assert.ok(calls.some((c) => c.name === "getCloudSyncConfig"));
  assert.ok(root.innerHTML.includes('data-form="cloud-config"'));
  assert.ok(root.innerHTML.includes("Stored – leave blank to keep"));

  root.handlers.submit({
    target: formWith(
      { form: "cloud-config" },
      {
        provider: "webdav",
        enabled: true,
        encryption: true,
        auto_sync: false,
        url: "https://dav.example.com/root",
        username: "alice",
        password: "pw-new-secret",
        endpoint: "",
        bucket: "",
        prefix: "backups/switch",
        region: "us-east-1",
        access_key_id: "",
        secret_access_key: "",
      }
    ),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "updateCloudSyncConfig").pop().args, [
    {
      provider: "webdav",
      enabled: true,
      encryption: true,
      auto_sync: false,
      url: "https://dav.example.com/root",
      username: "alice",
      endpoint: "",
      bucket: "",
      prefix: "backups/switch",
      region: "us-east-1",
      password: "pw-new-secret",
    },
  ]);
  assert.ok(root.innerHTML.includes("Cloud sync configuration saved."));
  assert.ok(!root.innerHTML.includes("pw-new-secret"));

  clickAction(root, { action: "cloud-test" });
  await flush();
  assert.equal(calls.filter((c) => c.name === "testCloudSync").length, 1);
  assert.ok(root.innerHTML.includes("Connection reachable."));

  clickAction(root, { action: "cloud-upload" });
  await flush();
  assert.equal(calls.filter((c) => c.name === "uploadCloudSync").length, 1);
  assert.ok(root.innerHTML.includes("Cloud sync uploaded."));

  clickAction(root, { action: "cloud-download" });
  await flush();
  assert.equal(calls.filter((c) => c.name === "downloadCloudSync").length, 1);
  assert.ok(root.innerHTML.includes("Cloud sync downloaded."));
  assert.ok(root.innerHTML.includes("CREATE TABLE IF NOT EXISTS x"));

  clickAction(root, { action: "cloud-restore" });
  assert.equal(calls.filter((c) => c.name === "restoreCloudSync").length, 0);
  assert.ok(root.innerHTML.includes("Confirm restore from cloud"));
  clickAction(root, { action: "cloud-restore" });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "restoreCloudSync").pop().args, [{ dry_run: false }]);
  assert.ok(root.innerHTML.includes("Cloud sync restored."));

  clickAction(root, { action: "system-tab", tab: "deeplink" });
  root.handlers.submit({
    target: formWith({ form: "deep-link-preview" }, { url: "" }),
    preventDefault() {},
  });
  assert.ok(root.innerHTML.includes("Enter a deep link to preview."));
  root.handlers.submit({
    target: formWith({ form: "deep-link-preview" }, { url: "ccswitch://v1/import?resource=provider&app=claude&name=Relay" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "previewDeepLink").pop().args, [
    "ccswitch://v1/import?resource=provider&app=claude&name=Relay",
  ]);
  assert.ok(root.innerHTML.includes('data-role="deeplink-result"'));
  assert.ok(root.innerHTML.includes("Link contains an API key."));
  assert.ok(root.innerHTML.includes("preview only"));
});

test("System page shows errors and syntax checks pass", async () => {
  const root = makeRoot();
  const client = {
    listProjects: async () => ({ ok: false, error: "missing_bearer" }),
  };
  const page = systemPage.createSystemPage({ root, client });
  await page.show();
  await flush();
  assert.ok(root.innerHTML.includes("banner-error"));
  assert.ok(root.innerHTML.includes("missing bearer"));

  const appSource = fs.readFileSync(path.join(SRC_DIR, "shell", "app.js"), "utf8");
  assert.ok(appSource.includes("createSystemPage"));
  assert.ok(appSource.includes("system: (pageOptions)"));
  for (const file of [
    path.join(SRC_DIR, "shell", "system_page.js"),
    path.join(SRC_DIR, "shell", "routes.js"),
    path.join(SRC_DIR, "shell", "app.js"),
  ]) {
    const result = spawnSync(process.execPath, ["--check", file], { encoding: "utf8" });
    assert.equal(result.status, 0, `${file}: ${result.stderr}`);
  }
});

(async () => {
  let passed = 0;
  for (const entry of tests) {
    try {
      await entry.fn();
      passed += 1;
    } catch (error) {
      console.error(`FAIL ${entry.name}`);
      console.error(error && error.stack ? error.stack : error);
      process.exitCode = 1;
    }
  }
  if (!process.exitCode) {
    console.log(`renderer system UI tests: ${passed} passed`);
  }
})();
