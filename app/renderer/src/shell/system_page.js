"use strict";

// System page (M5h): Projects, Data & Backups, Cloud Sync, Deep Links.
// Pure render + delegated controllers following the other shell pages.

const { escapeHtml } = require("./sidebar");
const { createDaemonClient } = require("./api");
const { friendlyError } = require("./app_page");

function makeSystemState() {
  return {
    error: "",
    notice: "",
    tab: "projects",
    projectsLoaded: false,
    dataLoaded: false,
    cloudLoaded: false,
    projects: [],
    activeProjectId: "",
    projectEditor: null,
    projectConfirm: null,
    dataInfo: null,
    backups: [],
    backupSettings: null,
    backupLabel: "",
    backupConfirm: null,
    backupRenameId: null,
    sqlExport: null,
    sqlImportText: "",
    sqlImportResult: null,
    sqlImportConfirm: false,
    cloudConfig: null,
    cloudForm: null,
    cloudResult: null,
    cloudError: "",
    cloudConfirm: null,
    deepLinkUrl: "",
    deepLinkResult: null,
    deepLinkError: "",
    busy: {},
  };
}

function readNamedValue(form, name) {
  if (!form) return "";
  try {
    if (form.elements && typeof form.elements.namedItem === "function") {
      const item = form.elements.namedItem(name);
      if (item && typeof item.value === "string") return item.value;
    }
  } catch (error) {
    return "";
  }
  return "";
}

function readChecked(form, name) {
  if (!form) return false;
  try {
    if (form.elements && typeof form.elements.namedItem === "function") {
      const item = form.elements.namedItem(name);
      return Boolean(item && item.checked);
    }
  } catch (error) {
    return false;
  }
  return false;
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

function chip(text, cls) {
  const suffix = cls ? ` ${cls}` : "";
  return `<span class="chip${suffix}">${escapeHtml(text)}</span>`;
}

function formatBytes(value) {
  const number = Number(value || 0);
  if (!Number.isFinite(number) || number <= 0) return "0 B";
  if (number < 1024) return `${number} B`;
  if (number < 1024 * 1024) return `${(number / 1024).toFixed(1)} KB`;
  return `${(number / (1024 * 1024)).toFixed(2)} MB`;
}

function formatTime(ts) {
  const number = Number(ts);
  if (!number || !Number.isFinite(number)) return "—";
  try {
    const date = new Date(number * 1000);
    const pad = (part) => String(part).padStart(2, "0");
    return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())} ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())} UTC`;
  } catch (error) {
    return "—";
  }
}

function cloudFormFromConfig(config) {
  const c = config || {};
  return {
    provider: c.provider || "webdav",
    enabled: Boolean(c.enabled),
    encryption: c.encryption !== false,
    auto_sync: Boolean(c.auto_sync),
    url: c.url || "",
    username: c.username || "",
    password: "",
    clear_password: false,
    endpoint: c.endpoint || "",
    bucket: c.bucket || "",
    prefix: c.prefix || "",
    region: c.region || "us-east-1",
    access_key_id: "",
    secret_access_key: "",
    clear_s3_keys: false,
    has_password: Boolean(c.has_password),
    has_access_key_id: Boolean(c.has_access_key_id),
    has_secret_access_key: Boolean(c.has_secret_access_key),
    remote_file: c.remote_file || "dearsoft-skillswitch-sync.json",
  };
}

function renderProjectsTab(state) {
  const editor = state.projectEditor;
  const editorHtml = editor
    ? [
        '<div class="modal-backdrop" data-modal="project-editor">',
        '  <div class="modal" role="dialog" aria-modal="true" aria-label="Project editor">',
        `    <div class="modal-head"><h3>${editor.id ? "Edit project" : "New project"}</h3><button type="button" class="btn btn-icon" data-action="project-editor-cancel" aria-label="Close">×</button></div>`,
        editor.error ? `    <div class="banner banner-error">${escapeHtml(editor.error)}</div>` : "",
        '    <form data-form="project-save" class="editor-form">',
        `      <label>Name<input name="name" value="${escapeHtml(editor.name || "")}" maxlength="120" /></label>`,
        `      <label>Path<input name="path" value="${escapeHtml(editor.path || "")}" placeholder="/path/to/project" /></label>`,
        `      <label>Description<textarea name="description" rows="2">${escapeHtml(editor.description || "")}</textarea></label>`,
        '      <div class="provider-actions"><button type="submit" class="btn btn-primary">Save project</button><button type="button" class="btn" data-action="project-editor-cancel">Cancel</button></div>',
        "    </form>",
        "  </div>",
        "</div>",
      ].join("\n")
    : "";
  const rows = state.projects.length
    ? state.projects
        .map((project) => {
          const summary = project.summary || {};
          const components = summary.components || null;
          const summaryText = components
            ? `MCP ${components.mcp || 0} · Prompts ${components.prompts || 0} · Skills ${components.skills || 0} · Providers ${components.providers || 0}`
            : `MCP ${summary.mcp_servers || 0} · Prompts ${summary.prompts || 0} · Skills ${summary.skills || 0}`;
          const confirming = (action) => state.projectConfirm === `${action}:${project.id}`;
          const disabled = project.is_active ? " disabled" : "";
          return [
            `<div class="project-row${project.is_active ? " active" : ""}" data-project-id="${escapeHtml(project.id)}">`,
            `  <div class="project-main"><div class="project-head"><strong>${escapeHtml(project.name)}</strong>${project.is_active ? chip("Active", "chip-active") : ""}</div>`,
            `    <div class="muted project-path">${escapeHtml(project.path || "No path set")} · ${escapeHtml(project.id)}</div>`,
            project.description ? `    <div class="muted project-desc">${escapeHtml(project.description)}</div>` : "",
            `    <div class="muted">${escapeHtml(summaryText)}</div></div>`,
            '  <div class="provider-actions project-actions">',
            `    <button type="button" class="btn btn-small" data-action="project-switch" data-project-id="${escapeHtml(project.id)}"${disabled}>${confirming("switch") ? "Confirm switch" : "Switch"}</button>`,
            `    <button type="button" class="btn btn-small" data-action="project-capture" data-project-id="${escapeHtml(project.id)}">${confirming("capture") ? "Confirm capture" : "Capture"}</button>`,
            `    <button type="button" class="btn btn-small" data-action="project-edit" data-project-id="${escapeHtml(project.id)}">Edit</button>`,
            `    <button type="button" class="btn btn-small btn-danger" data-action="project-delete" data-project-id="${escapeHtml(project.id)}">${confirming("delete") ? "Confirm delete" : "Delete"}</button>`,
            "  </div>",
            "</div>",
          ]
            .filter(Boolean)
            .join("\n");
        })
        .join("\n")
    : '<div class="page-empty"><p>No projects yet. Create one to snapshot the current MCP, prompts, skills and provider state.</p></div>';
  return [
    '<section class="system-tab" data-role="projects-tab">',
    '  <div class="provider-actions"><button type="button" class="btn btn-primary btn-small" data-action="project-new">New project</button></div>',
    `  <div class="project-list">${rows}</div>`,
    "  <p class=\"muted\">Switching restores the selected project snapshot into the daemon database after saving a safety snapshot first.</p>",
    editorHtml,
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderBackupRow(state, backup) {
  const confirming = (action) => state.backupConfirm === `${action}:${backup.id}`;
  if (state.backupRenameId === backup.id) {
    return [
      `<div class="backup-row" data-backup-id="${escapeHtml(backup.id)}">`,
      `  <form data-form="backup-rename" data-backup-id="${escapeHtml(backup.id)}" class="inline-form">`,
      `    <label>New label<input name="label" value="${escapeHtml(backup.label)}" maxlength="40" /></label>`,
      '    <button type="submit" class="btn btn-small btn-primary">Save name</button>',
      '    <button type="button" class="btn btn-small" data-action="backup-rename-cancel">Cancel</button>',
      "  </form>",
      "</div>",
    ].join("\n");
  }
  return [
    `<div class="backup-row" data-backup-id="${escapeHtml(backup.id)}">`,
    `  <div class="backup-info"><strong>${escapeHtml(backup.label)}</strong> <span class="muted">${escapeHtml(formatTime(backup.created_at))} · ${escapeHtml(formatBytes(backup.size_bytes))}</span><div class="muted"><code>${escapeHtml(backup.id)}</code></div></div>`,
    '  <div class="provider-actions backup-actions">',
    `    <button type="button" class="btn btn-small" data-action="backup-restore" data-backup-id="${escapeHtml(backup.id)}">${confirming("restore") ? "Confirm restore" : "Restore"}</button>`,
    `    <button type="button" class="btn btn-small" data-action="backup-rename" data-backup-id="${escapeHtml(backup.id)}">Rename</button>`,
    `    <button type="button" class="btn btn-small btn-danger" data-action="backup-delete" data-backup-id="${escapeHtml(backup.id)}">${confirming("delete") ? "Confirm delete" : "Delete"}</button>`,
    "  </div>",
    "</div>",
  ].join("\n");
}

function renderDataTab(state) {
  const info = state.dataInfo || {};
  const settings = state.backupSettings || { auto_interval_hours: 0, retention_count: 10 };
  const exported = state.sqlExport;
  const exportHtml = exported
    ? [
        '<div class="result-panel" data-role="sql-export-result">',
        `  <div class="result-head"><strong>SQL export</strong>${chip(`${exported.table_count} tables · ${exported.row_count} rows`, "chip-muted")}${exported.redacted_columns && exported.redacted_columns.length ? chip(`${exported.redacted_columns.length} redacted columns`, "chip-warn") : ""}</div>`,
        `  <div class="muted">${escapeHtml(exported.filename || "")} · ${escapeHtml(formatBytes(exported.size_bytes))} · secrets redacted to NULL</div>`,
        `  <textarea class="sql-preview" data-role="sql-export-text" readonly rows="8">${escapeHtml(exported.sql || "")}</textarea>`,
        "</div>",
      ].join("\n")
    : "";
  const importResult = state.sqlImportResult;
  const importHtml = importResult
    ? [
        `<div class="result-panel ${importResult.ok ? "result-ok" : "result-failed"}" data-role="sql-import-result">`,
        `  <div class="result-head"><strong>${importResult.dry_run ? "SQL validation" : "SQL import"}</strong>${chip(importResult.dry_run ? "Dry run" : "Imported", importResult.ok ? "chip-active" : "chip-warn")}</div>`,
        importResult.error
          ? `  <p class="result-error">${escapeHtml(importResult.error)}</p>`
          : `  <div class="muted">${escapeHtml(importResult.statement_count || 0)} statement(s) · tables: ${escapeHtml((importResult.tables || []).join(", ") || "—")}${importResult.safety_backup ? ` · safety backup: ${escapeHtml(importResult.safety_backup.id || importResult.safety_backup.label || "")}` : ""}</div>`,
        "</div>",
      ].join("\n")
    : "";
  const backups = state.backups.length
    ? state.backups.map((backup) => renderBackupRow(state, backup)).join("\n")
    : '<div class="page-empty"><p>No database backups yet.</p></div>';
  return [
    '<section class="system-tab" data-role="data-tab">',
    '  <section class="settings-section" data-role="data-info">',
    '    <div class="prefs-head"><h3>Data location</h3></div>',
    `    <div class="muted">Database: <code>${escapeHtml(info.db_name || "")}</code> · ${escapeHtml(formatBytes(info.db_size_bytes))} · ${escapeHtml(info.table_count != null ? info.table_count : 0)} tables · ${escapeHtml(info.backup_count != null ? info.backup_count : state.backups.length)} backups</div>`,
    `    <div class="muted">Data directory: <code>${escapeHtml(info.data_dir || "")}</code></div>`,
    "  </section>",
    '  <section class="settings-section" data-role="sql-tools">',
    '    <div class="prefs-head"><h3>SQL export / import</h3><span class="muted">Secrets are never exported; import allows only CREATE TABLE/INDEX and INSERT.</span></div>',
    '    <div class="provider-actions"><button type="button" class="btn btn-small" data-action="data-export-sql">Export SQL</button></div>',
    exportHtml,
    '    <form data-form="sql-import" class="editor-form">',
    `      <label>Import SQL<textarea name="sql" rows="5" placeholder="Paste DearSoft SQL export or INSERT statements">${escapeHtml(state.sqlImportText || "")}</textarea></label>`,
    '      <div class="provider-actions">',
    '        <button type="submit" class="btn btn-small">Validate SQL (dry run)</button>',
    `        <button type="button" class="btn btn-primary btn-small" data-action="sql-import-apply">${state.sqlImportConfirm ? "Confirm import" : "Import SQL"}</button>`,
    "      </div>",
    "    </form>",
    importHtml,
    "  </section>",
    '  <section class="settings-section" data-role="backup-manager">',
    '    <div class="prefs-head"><h3>Database backups</h3><span class="muted">SQLite snapshots in db-backups (0600)</span></div>',
    '    <form data-form="backup-settings" class="inline-form">',
    `      <label>Auto interval (hours, 0 = off)<input name="auto_interval_hours" value="${escapeHtml(settings.auto_interval_hours)}" /></label>`,
    `      <label>Retention count<input name="retention_count" value="${escapeHtml(settings.retention_count)}" /></label>`,
    '      <button type="submit" class="btn btn-small">Save backup settings</button>',
    "    </form>",
    '    <form data-form="backup-create" class="inline-form">',
    `      <label>Backup label<input name="label" value="${escapeHtml(state.backupLabel || "")}" maxlength="60" /></label>`,
    '      <button type="submit" class="btn btn-primary btn-small">Backup now</button>',
    "    </form>",
    `    <div class="backup-list">${backups}</div>`,
    "  </section>",
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderCloudResult(result) {
  if (!result) return "";
  const rows = [
    `encrypted: ${result.encrypted != null ? result.encrypted : "—"}`,
    result.remote_file ? `file: ${result.remote_file}` : "",
    result.bytes != null ? `bytes: ${result.bytes}` : "",
    result.http_status != null ? `HTTP ${result.http_status}` : "",
    result.message ? `message: ${result.message}` : "",
    result.created_at ? `created_at: ${result.created_at}` : "",
    result.safety_backup ? `safety backup: ${result.safety_backup.id || ""}` : "",
  ].filter(Boolean);
  const sql = typeof result.sql === "string" ? result.sql : "";
  return [
    '<div class="result-panel result-ok" data-role="cloud-result">',
    '  <div class="result-head"><strong>Cloud result</strong></div>',
    `  <div class="muted">${escapeHtml(rows.join(" · "))}</div>`,
    sql ? `<textarea class="sql-preview" readonly rows="5">${escapeHtml(sql)}</textarea>` : "",
    "</div>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderCloudTab(state) {
  const form = state.cloudForm || cloudFormFromConfig(state.cloudConfig || {});
  const provider = form.provider === "s3" ? "s3" : "webdav";
  return [
    '<section class="system-tab" data-role="cloud-tab">',
    state.cloudError ? `  <div class="banner banner-error">${escapeHtml(state.cloudError)}</div>` : "",
    '  <form data-form="cloud-config" class="editor-form">',
    '    <div class="form-grid">',
    `      <label>Provider<select name="provider"><option value="webdav"${provider === "webdav" ? " selected" : ""}>WebDAV</option><option value="s3"${provider === "s3" ? " selected" : ""}>S3-compatible</option></select></label>`,
    `      <label>Service URL / endpoint<input name="url" value="${escapeHtml(form.url || "")}" placeholder="https://dav.example.com/remote.php/dav/files/me" /></label>`,
    `      <label>Username<input name="username" value="${escapeHtml(form.username || "")}" /></label>`,
    `      <label>Password (vault only)<input name="password" type="password" autocomplete="off" placeholder="${form.has_password ? "Stored – leave blank to keep" : "Optional"}" /></label>`,
    `      <label>S3 endpoint override<input name="endpoint" value="${escapeHtml(form.endpoint || "")}" placeholder="http://127.0.0.1:9000" /></label>`,
    `      <label>Bucket<input name="bucket" value="${escapeHtml(form.bucket || "")}" /></label>`,
    `      <label>Prefix<input name="prefix" value="${escapeHtml(form.prefix || "")}" placeholder="backups/skillswitch" /></label>`,
    `      <label>Region<input name="region" value="${escapeHtml(form.region || "us-east-1")}" /></label>`,
    `      <label>S3 access key ID (vault only)<input name="access_key_id" type="password" autocomplete="off" placeholder="${form.has_access_key_id ? "Stored – leave blank to keep" : "Optional"}" /></label>`,
    `      <label>S3 secret access key (vault only)<input name="secret_access_key" type="password" autocomplete="off" placeholder="${form.has_secret_access_key ? "Stored – leave blank to keep" : "Optional"}" /></label>`,
    "    </div>",
    `    <label class="checkbox-row"><input type="checkbox" name="enabled"${form.enabled ? " checked" : ""} /> Enabled</label>`,
    `    <label class="checkbox-row"><input type="checkbox" name="encryption"${form.encryption ? " checked" : ""} /> Encrypt payload with on-device key</label>`,
    `    <label class="checkbox-row"><input type="checkbox" name="auto_sync"${form.auto_sync ? " checked" : ""} /> Auto sync when enabled</label>`,
    '    <div class="provider-actions">',
    '      <button type="submit" class="btn btn-primary btn-small">Save cloud config</button>',
    '      <button type="button" class="btn btn-small" data-action="cloud-test">Test connection</button>',
    '      <button type="button" class="btn btn-small" data-action="cloud-upload">Upload</button>',
    '      <button type="button" class="btn btn-small" data-action="cloud-download">Download</button>',
    `      <button type="button" class="btn btn-small btn-danger" data-action="cloud-restore">${state.cloudConfirm === "restore" ? "Confirm restore from cloud" : "Restore from cloud"}</button>`,
    "    </div>",
    "  </form>",
    `  <div class="muted cloud-meta">Remote file: <code>${escapeHtml(form.remote_file || "dearsoft-skillswitch-sync.json")}</code> · Last sync: ${escapeHtml(formatTime(state.cloudConfig && state.cloudConfig.last_sync_at))}</div>`,
    renderCloudResult(state.cloudResult),
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderDeepLinkTab(state) {
  const result = state.deepLinkResult;
  const resultHtml = result
    ? [
        '<div class="result-panel" data-role="deeplink-result">',
        `  <div class="result-head"><strong>${escapeHtml(result.resource || "link")}</strong>${chip(result.scheme || "")}${chip(`risk: ${result.risk_level || "none"}`, result.risk_level === "high" ? "chip-warn" : "chip-muted")}<span class="muted">${result.requires_confirmation ? "confirmation required" : ""} · preview only</span></div>`,
        result.risk_flags && result.risk_flags.length
          ? `  <ul class="risk-flag-list">${result.risk_flags.map((flag) => `<li>${chip(flag.severity || "medium", flag.severity === "high" ? "chip-warn" : "chip-muted")} ${escapeHtml(flag.message || "")}</li>`).join("")}</ul>`
          : '  <div class="muted">No risk flags detected.</div>',
        `  <pre class="reply">${escapeHtml(JSON.stringify(result.preview || {}, null, 2))}</pre>`,
        "</div>",
      ].join("\n")
    : "";
  return [
    '<section class="system-tab" data-role="deeplink-tab">',
    '  <form data-form="deep-link-preview" class="editor-form">',
    `    <label>Deep link (ccswitch:// or dearsoft-skillswitch://)<input name="url" value="${escapeHtml(state.deepLinkUrl || "")}" placeholder="ccswitch://v1/import?resource=provider&app=claude&name=..." /></label>`,
    '    <div class="provider-actions"><button type="submit" class="btn btn-primary btn-small">Preview link</button></div>',
    "  </form>",
    state.deepLinkError ? `  <div class="banner banner-error">${escapeHtml(state.deepLinkError)}</div>` : "",
    "  <p class=\"muted\">Deep links are previewed with risk flags first; credentials are masked and nothing is imported automatically.</p>",
    resultHtml,
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderSystemPage(state) {
  const s = state || makeSystemState();
  const header = [
    '<header class="page-header">',
    "  <div>",
    '    <span class="page-eyebrow">System</span>',
    "    <h2>System & Data</h2>",
    "    <p>Projects, SQL export/import, database backups, encrypted cloud sync and deep-link previews.</p>",
    "  </div>",
    '  <span class="page-badge">M5</span>',
    "</header>",
  ].join("\n");
  const banners = [
    s.error ? `<div class="banner banner-error">${escapeHtml(s.error)}</div>` : "",
    s.notice ? `<div class="banner banner-info">${escapeHtml(s.notice)}</div>` : "",
  ]
    .filter(Boolean)
    .join("\n");
  const tabButton = (id, label) =>
    `<button type="button" class="btn btn-small${s.tab === id ? " btn-primary" : ""}" data-action="system-tab" data-tab="${id}">${label}</button>`;
  let body;
  if (s.tab === "data") body = renderDataTab(s);
  else if (s.tab === "cloud") body = renderCloudTab(s);
  else if (s.tab === "deeplink") body = renderDeepLinkTab(s);
  else body = renderProjectsTab(s);
  return [
    '<section class="system-page" data-page="system">',
    header,
    banners,
    '<div class="provider-actions system-tabs">',
    `  ${tabButton("projects", "Projects")}${tabButton("data", "Data & Backups")}${tabButton("cloud", "Cloud Sync")}${tabButton("deeplink", "Deep Links")}`,
    "</div>",
    body,
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function createSystemPage(options = {}) {
  const root = options.root || null;
  const client =
    options.client ||
    createDaemonClient(options.bridge || (typeof window !== "undefined" ? window.skillSwitch : null));
  const state = makeSystemState();
  let active = false;
  let mounted = false;

  function render() {
    if (!root) return;
    root.innerHTML = renderSystemPage(state);
  }

  async function runSafely(task) {
    try {
      await task();
    } catch (error) {
      state.error = friendlyError(error && error.message ? error.message : "unexpected_error");
      render();
    }
  }

  function projectById(id) {
    return (state.projects || []).find((item) => item.id === id) || null;
  }

  async function loadProjects() {
    const res = await client.listProjects();
    if (!res || !res.ok) {
      state.error = friendlyError(res && res.error);
      render();
      return;
    }
    const data = res.data || {};
    state.projects = Array.isArray(data.projects) ? data.projects : [];
    state.activeProjectId = data.active_project_id || "";
    state.projectsLoaded = true;
    render();
  }

  async function loadData() {
    const [infoRes, backupsRes] = await Promise.all([client.dataInfo(), client.listDbBackups()]);
    if (!infoRes || !infoRes.ok) {
      state.error = friendlyError(infoRes && infoRes.error);
      render();
      return;
    }
    if (!backupsRes || !backupsRes.ok) {
      state.error = friendlyError(backupsRes && backupsRes.error);
      render();
      return;
    }
    state.dataInfo = infoRes.data || null;
    const data = backupsRes.data || {};
    state.backups = Array.isArray(data.backups) ? data.backups : [];
    state.backupSettings = data.settings || { auto_interval_hours: 0, retention_count: 10 };
    state.dataLoaded = true;
    render();
  }

  async function loadCloud() {
    const res = await client.getCloudSyncConfig();
    if (!res || !res.ok) {
      state.cloudError = friendlyError(res && res.error);
      render();
      return;
    }
    state.cloudConfig = res.data || {};
    state.cloudForm = cloudFormFromConfig(state.cloudConfig);
    state.cloudError = "";
    state.cloudLoaded = true;
    render();
  }

  function switchTab(tab) {
    state.tab = tab;
    state.error = "";
    state.notice = "";
    state.projectConfirm = null;
    state.backupConfirm = null;
    state.backupRenameId = null;
    state.cloudConfirm = null;
    if (tab === "projects" && !state.projectsLoaded) {
      runSafely(() => loadProjects());
      render();
      return;
    }
    if (tab === "data" && !state.dataLoaded) {
      runSafely(() => loadData());
      render();
      return;
    }
    if (tab === "cloud" && !state.cloudLoaded) {
      runSafely(() => loadCloud());
      render();
      return;
    }
    render();
  }

  function syncCloudFormFields(formEl) {
    if (!state.cloudForm) return;
    for (const field of [
      "provider", "url", "username", "endpoint", "bucket", "prefix", "region",
      "access_key_id", "secret_access_key", "password",
    ]) {
      state.cloudForm[field] = readNamedValue(formEl, field);
    }
    for (const checkbox of ["enabled", "encryption", "auto_sync"]) {
      state.cloudForm[checkbox] = readChecked(formEl, checkbox);
    }
  }

  function collectCloudPayload(formEl) {
    const payload = {
      provider: readNamedValue(formEl, "provider") || "webdav",
      enabled: readChecked(formEl, "enabled"),
      encryption: readChecked(formEl, "encryption"),
      auto_sync: readChecked(formEl, "auto_sync"),
      url: readNamedValue(formEl, "url").trim(),
      username: readNamedValue(formEl, "username").trim(),
      endpoint: readNamedValue(formEl, "endpoint").trim(),
      bucket: readNamedValue(formEl, "bucket").trim(),
      prefix: readNamedValue(formEl, "prefix").trim(),
      region: readNamedValue(formEl, "region").trim() || "us-east-1",
    };
    const password = readNamedValue(formEl, "password").trim();
    const accessKey = readNamedValue(formEl, "access_key_id").trim();
    const secretKey = readNamedValue(formEl, "secret_access_key").trim();
    if (password) payload.password = password;
    if (accessKey) payload.access_key_id = accessKey;
    if (secretKey) payload.secret_access_key = secretKey;
    return payload;
  }

  async function runProjectAction(action, id) {
    if (action === "delete") {
      const res = await client.deleteProject(id);
      if (!res || !res.ok) {
        state.error = friendlyError(res && res.error);
        render();
        return;
      }
      state.notice = "Project deleted.";
      await loadProjects();
      return;
    }
    if (action === "switch") {
      const res = await client.switchProject(id);
      if (!res || !res.ok) {
        state.error = friendlyError(res && res.error);
        render();
        return;
      }
      const data = res.data || {};
      state.notice = data.restart_notice || "Project switched.";
      await loadProjects();
      return;
    }
    if (action === "capture") {
      const res = await client.captureProject(id);
      if (!res || !res.ok) {
        state.error = friendlyError(res && res.error);
        render();
        return;
      }
      state.notice = "Project snapshot updated.";
      await loadProjects();
    }
  }

  async function runCloudAction(action) {
    let res;
    if (action === "test") res = await client.testCloudSync();
    else if (action === "upload") res = await client.uploadCloudSync();
    else if (action === "download") res = await client.downloadCloudSync();
    else res = await client.restoreCloudSync({ dry_run: false });
    if (!res || !res.ok) {
      state.cloudError = friendlyError(res && res.error);
      state.cloudResult = null;
      render();
      return;
    }
    state.cloudError = "";
    state.cloudResult = res.data || null;
    if (action === "upload") state.notice = "Cloud sync uploaded.";
    else if (action === "download") state.notice = "Cloud sync downloaded.";
    else if (action === "restore") state.notice = "Cloud sync restored.";
    else state.notice = res.data && res.data.ok ? "Cloud connection OK." : "Cloud connection not reachable.";
    if (action === "upload" || action === "restore") {
      const configRes = await client.getCloudSyncConfig();
      if (configRes && configRes.ok) state.cloudConfig = configRes.data || state.cloudConfig;
    }
    render();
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
    if (action !== "project-delete" && action !== "project-switch" && action !== "project-capture") {
      state.projectConfirm = null;
    }
    if (action !== "backup-delete" && action !== "backup-restore") state.backupConfirm = null;
    if (action !== "cloud-restore") state.cloudConfirm = null;
    if (action !== "sql-import-apply") state.sqlImportConfirm = false;

    if (action === "system-tab") {
      switchTab(datasetValue(btn, "tab") || "projects");
      return;
    }
    if (action === "project-new") {
      state.projectEditor = { id: null, name: "", path: "", description: "", error: "" };
      render();
      return;
    }
    if (action === "project-editor-cancel") {
      state.projectEditor = null;
      render();
      return;
    }
    if (action === "project-edit") {
      const project = projectById(datasetValue(btn, "projectId"));
      if (!project) return;
      state.projectEditor = {
        id: project.id,
        name: project.name || "",
        path: project.path || "",
        description: project.description || "",
        error: "",
      };
      render();
      return;
    }
    if (action === "project-switch" || action === "project-capture" || action === "project-delete") {
      const id = datasetValue(btn, "projectId");
      const key = `${action === "project-switch" ? "switch" : action === "project-capture" ? "capture" : "delete"}:${id}`;
      if (state.projectConfirm !== key) {
        state.projectConfirm = key;
        state.notice = `Click Confirm ${action.split("-")[1]} to continue.`;
        render();
        return;
      }
      state.projectConfirm = null;
      const verb = action === "project-switch" ? "switch" : action === "project-capture" ? "capture" : "delete";
      runSafely(() => runProjectAction(verb, id));
      return;
    }
    if (action === "data-export-sql") {
      runSafely(async () => {
        state.error = "";
        const res = await client.exportSql(false);
        if (!res || !res.ok) {
          state.error = friendlyError(res && res.error);
          render();
          return;
        }
        state.sqlExport = res.data || null;
        render();
      });
      return;
    }
    if (action === "sql-import-apply") {
      if (!state.sqlImportConfirm) {
        state.sqlImportConfirm = true;
        state.notice = "Click Confirm import to apply the SQL to the database.";
        render();
        return;
      }
      state.sqlImportConfirm = false;
      const text = state.sqlImportText || "";
      runSafely(async () => {
        state.error = "";
        const res = await client.importSql({ sql: text, dry_run: false });
        if (!res || !res.ok) {
          state.sqlImportResult = { ok: false, dry_run: false, error: friendlyError(res && res.error) };
          render();
          return;
        }
        state.sqlImportResult = Object.assign({ ok: true }, res.data || {});
        state.notice = "SQL import completed.";
        await loadData();
      });
      return;
    }
    if (action === "backup-restore" || action === "backup-delete") {
      const id = datasetValue(btn, "backupId");
      const verb = action === "backup-restore" ? "restore" : "delete";
      const key = `${verb}:${id}`;
      if (state.backupConfirm !== key) {
        state.backupConfirm = key;
        state.notice = `Click Confirm ${verb} to continue.`;
        render();
        return;
      }
      state.backupConfirm = null;
      runSafely(async () => {
        const res = verb === "restore" ? await client.restoreDbBackup(id) : await client.deleteDbBackup(id);
        if (!res || !res.ok) {
          state.error = friendlyError(res && res.error);
          render();
          return;
        }
        state.notice = verb === "restore" ? "Backup restored." : "Backup deleted.";
        await loadData();
      });
      return;
    }
    if (action === "backup-rename") {
      state.backupRenameId = datasetValue(btn, "backupId");
      render();
      return;
    }
    if (action === "backup-rename-cancel") {
      state.backupRenameId = null;
      render();
      return;
    }
    if (action === "cloud-test" || action === "cloud-upload" || action === "cloud-download" || action === "cloud-restore") {
      const verb = action.slice("cloud-".length);
      if (verb === "restore" && state.cloudConfirm !== "restore") {
        state.cloudConfirm = "restore";
        state.notice = "Click Confirm restore from cloud to apply the remote configuration.";
        render();
        return;
      }
      state.cloudConfirm = null;
      runSafely(() => runCloudAction(verb));
    }
  }

  function handleInput(event) {
    if (!active) return;
    const target = event && event.target;
    if (!target) return;
    if (target.name === "sql") {
      state.sqlImportText = target.value || "";
      return;
    }
    if (target.name === "url" && state.tab === "deeplink") {
      state.deepLinkUrl = target.value || "";
      return;
    }
    if (state.tab === "cloud" && state.cloudForm && target.name) {
      const map = { headers: "headers_text" };
      const key = map[target.name] || target.name;
      if (Object.prototype.hasOwnProperty.call(state.cloudForm, key)) {
        state.cloudForm[key] = target.type === "checkbox" ? Boolean(target.checked) : target.value || "";
      }
    }
  }

  function handleSubmit(event) {
    if (!active) return;
    const formEl = event && event.target;
    if (!formEl) return;
    const formName = datasetValue(formEl, "form");
    if (typeof event.preventDefault === "function") event.preventDefault();

    if (formName === "project-save") {
      const editor = state.projectEditor;
      if (!editor) return;
      const payload = {
        name: readNamedValue(formEl, "name").trim(),
        path: readNamedValue(formEl, "path").trim(),
        description: readNamedValue(formEl, "description"),
      };
      if (!payload.name) {
        editor.error = "Project name is required.";
        render();
        return;
      }
      editor.error = "";
      runSafely(async () => {
        const res = editor.id
          ? await client.updateProject(editor.id, payload)
          : await client.createProject(payload);
        if (!res || !res.ok) {
          editor.error = friendlyError(res && res.error);
          render();
          return;
        }
        state.projectEditor = null;
        state.notice = editor.id ? "Project updated." : "Project created.";
        await loadProjects();
      });
      return;
    }
    if (formName === "sql-import") {
      const sql = readNamedValue(formEl, "sql");
      state.sqlImportText = sql;
      runSafely(async () => {
        state.error = "";
        const res = await client.importSql({ sql, dry_run: true });
        if (!res || !res.ok) {
          state.sqlImportResult = { ok: false, dry_run: true, error: friendlyError(res && res.error) };
          render();
          return;
        }
        state.sqlImportResult = Object.assign({ ok: true }, res.data || {});
        render();
      });
      return;
    }
    if (formName === "backup-settings") {
      const payload = {
        auto_interval_hours: parseInt(readNamedValue(formEl, "auto_interval_hours"), 10),
        retention_count: parseInt(readNamedValue(formEl, "retention_count"), 10),
      };
      runSafely(async () => {
        const res = await client.updateDbBackupSettings(payload);
        if (!res || !res.ok) {
          state.error = friendlyError(res && res.error);
          render();
          return;
        }
        state.notice = "Backup settings saved.";
        await loadData();
      });
      return;
    }
    if (formName === "backup-create") {
      const label = readNamedValue(formEl, "label").trim() || "manual";
      runSafely(async () => {
        const res = await client.createDbBackup(label);
        if (!res || !res.ok) {
          state.error = friendlyError(res && res.error);
          render();
          return;
        }
        state.backupLabel = "";
        state.notice = "Backup created.";
        await loadData();
      });
      return;
    }
    if (formName === "backup-rename") {
      const id = datasetValue(formEl, "backupId");
      const label = readNamedValue(formEl, "label").trim();
      if (!label) {
        state.error = "Backup label is required.";
        render();
        return;
      }
      runSafely(async () => {
        const res = await client.renameDbBackup(id, label);
        if (!res || !res.ok) {
          state.error = friendlyError(res && res.error);
          render();
          return;
        }
        state.backupRenameId = null;
        state.notice = "Backup renamed.";
        await loadData();
      });
      return;
    }
    if (formName === "cloud-config") {
      syncCloudFormFields(formEl);
      const payload = collectCloudPayload(formEl);
      runSafely(async () => {
        const res = await client.updateCloudSyncConfig(payload);
        if (!res || !res.ok) {
          state.cloudError = friendlyError(res && res.error);
          render();
          return;
        }
        state.cloudConfig = res.data || {};
        state.cloudForm = cloudFormFromConfig(state.cloudConfig);
        state.cloudError = "";
        state.notice = "Cloud sync configuration saved.";
        render();
      });
      return;
    }
    if (formName === "deep-link-preview") {
      const url = readNamedValue(formEl, "url").trim();
      state.deepLinkUrl = url;
      state.deepLinkError = "";
      if (!url) {
        state.deepLinkError = "Enter a deep link to preview.";
        state.deepLinkResult = null;
        render();
        return;
      }
      runSafely(async () => {
        const res = await client.previewDeepLink(url);
        if (!res || !res.ok) {
          state.deepLinkError = friendlyError(res && res.error);
          state.deepLinkResult = null;
          render();
          return;
        }
        state.deepLinkResult = res.data || null;
        state.deepLinkError = "";
        render();
      });
    }
  }

  function show() {
    active = true;
    if (!mounted && root && typeof root.addEventListener === "function") {
      root.addEventListener("click", handleClick);
      root.addEventListener("input", handleInput);
      root.addEventListener("change", handleInput);
      root.addEventListener("submit", handleSubmit);
      mounted = true;
    }
    if (!state.projectsLoaded && state.tab === "projects") {
      return loadProjects();
    }
    render();
    return null;
  }

  function hide() {
    active = false;
  }

  return { show, hide, handleClick, handleInput, handleSubmit };
}

module.exports = {
  createSystemPage,
  makeSystemState,
  renderSystemPage,
};
