"use strict";

// Workspace page: OpenClaw workspace files + daily memory notes and the
// Hermes MEMORY.md / USER.md editor with limits and enable toggles.

const { escapeHtml } = require("./sidebar");
const { createDaemonClient } = require("./api");
const { friendlyError } = require("./app_page");

function makeWorkspaceState() {
  return {
    loaded: false,
    loading: false,
    loadingHermes: false,
    error: "",
    notice: "",
    tab: "openclaw",
    workspace: null,
    workspaceFile: null,
    dailyList: null,
    dailyFile: null,
    dailySearchQuery: "",
    dailySearch: null,
    dailyConfirmDelete: null,
    hermes: null,
    hermesEditing: null,
  };
}

function readNamedValue(form, name) {
  if (!form) return "";
  try {
    if (form.elements && typeof form.elements.namedItem === "function") {
      const item = form.elements.namedItem(name);
      if (item && typeof item.value === "string") return item.value;
    }
    if (typeof form.querySelector === "function") {
      const item = form.querySelector(`[name="${name}"]`);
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
    let item = null;
    if (form.elements && typeof form.elements.namedItem === "function") {
      item = form.elements.namedItem(name);
    }
    if (!item && typeof form.querySelector === "function") {
      item = form.querySelector(`[name="${name}"]`);
    }
    return Boolean(item && item.checked);
  } catch (error) {
    return false;
  }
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
  const size = Number(value || 0);
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / (1024 * 1024)).toFixed(1)} MB`;
}

function todayLocal() {
  try {
    const now = new Date();
    const pad = (part) => String(part).padStart(2, "0");
    return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
  } catch (error) {
    return "1970-01-01";
  }
}

function renderWorkspaceEditor(state) {
  const file = state.workspaceFile;
  if (!file) return "";
  return [
    `<section class="settings-section workspace-editor" data-role="workspace-editor" data-filename="${escapeHtml(file.filename)}">`,
    `  <div class="prefs-head"><h3>${escapeHtml(file.filename)}</h3>${file.exists ? chip("exists", "chip-active") : chip("will be created", "chip-muted")}<button type="button" class="btn btn-small" data-action="workspace-file-close">Close</button></div>`,
    `  <div class="muted config-path">${escapeHtml(file.path || "")}</div>`,
    '  <form data-form="workspace-file-save" class="editor-form">',
    `    <label>Content (Markdown)<textarea name="content" rows="14">${escapeHtml(file.content || "")}</textarea></label>`,
    '    <div class="provider-actions">',
    '      <button type="submit" class="btn btn-primary">Save</button>',
    '      <button type="button" class="btn" data-action="workspace-file-close">Cancel</button>',
    "    </div>",
    "  </form>",
    "</section>",
  ].join("\n");
}

function renderDailyEditor(state) {
  const file = state.dailyFile;
  if (!file) return "";
  const isNew = Boolean(file.isNew) || !file.exists;
  return [
    `<section class="settings-section memory-editor" data-role="memory-editor" data-filename="${escapeHtml(file.filename)}">`,
    `  <div class="prefs-head"><h3>${escapeHtml(file.filename)}</h3>${isNew ? chip("new note", "chip-muted") : chip("exists", "chip-active")}<button type="button" class="btn btn-small" data-action="workspace-memory-close">Close</button></div>`,
    `  <div class="muted">${isNew ? "This note will be created on save." : "Edit today's or an older daily memory note."}</div>`,
    '  <form data-form="workspace-memory-save" class="editor-form">',
    `    <label>Content<textarea name="content" rows="12">${escapeHtml(file.content || "")}</textarea></label>`,
    '    <div class="provider-actions">',
    '      <button type="submit" class="btn btn-primary">Save</button>',
    '      <button type="button" class="btn" data-action="workspace-memory-close">Cancel</button>',
    "    </div>",
    "  </form>",
    "</section>",
  ].join("\n");
}

function renderOpenClawPanel(state) {
  const workspace = state.workspace;
  const daily = state.dailyList;
  const files = workspace && Array.isArray(workspace.files) ? workspace.files : [];
  const cards = files
    .map(
      (file) => [
        `<button type="button" class="workspace-file-card" data-action="workspace-file-open" data-filename="${escapeHtml(file.filename)}">`,
        `  <div class="workspace-file-head"><strong>${escapeHtml(file.filename)}</strong>${file.exists ? chip("exists", "chip-active") : chip("missing", "chip-muted")}</div>`,
        `  <div class="muted workspace-file-desc">${escapeHtml(file.description || "")}</div>`,
        `  <div class="muted workspace-file-meta">${file.exists ? escapeHtml(formatBytes(file.size_bytes)) : "created on first save"}</div>`,
        "</button>",
      ].join("\n")
    )
    .join("\n");

  const memoryFiles = daily && Array.isArray(daily.files) ? daily.files : [];
  const memoryRows = memoryFiles.length
    ? memoryFiles
        .map((item) => {
          const confirming = state.dailyConfirmDelete === item.filename;
          return [
            `<div class="workspace-memory-row" data-filename="${escapeHtml(item.filename)}">`,
            `  <div class="workspace-memory-info">`,
            `    <div class="workspace-memory-head"><strong>${escapeHtml(item.date || item.filename)}</strong>${chip(formatBytes(item.size_bytes), "chip-muted")}</div>`,
            `    <div class="muted workspace-memory-preview">${escapeHtml(String(item.preview || "").replace(/\s+/g, " "))}</div>`,
            "  </div>",
            '  <div class="provider-actions">',
            `    <button type="button" class="btn btn-small" data-action="workspace-memory-open" data-filename="${escapeHtml(item.filename)}">Edit</button>`,
            `    <button type="button" class="btn btn-small btn-danger" data-action="workspace-memory-delete" data-filename="${escapeHtml(item.filename)}">${confirming ? "Confirm delete" : "Delete"}</button>`,
            "  </div>",
            "</div>",
          ].join("\n");
        })
        .join("\n")
    : '<div class="muted">No daily memory files yet. Click Add Memory to create today\'s note.</div>';

  const search = state.dailySearch;
  let searchHtml = "";
  if (search) {
    const results = Array.isArray(search.results) ? search.results : [];
    searchHtml = results.length
      ? [
          '<div class="memory-search-results" data-role="memory-search-results">',
          `  <div class="muted">Search results for “${escapeHtml(search.query || "")}” · ${results.length}</div>`,
          results
            .map(
              (hit) => [
                `<div class="memory-search-hit" data-filename="${escapeHtml(hit.filename)}">`,
                `  <div><strong>${escapeHtml(hit.date || hit.filename)}</strong> ${chip(`${hit.match_count || 0} match(es)`, "chip-muted")} ${chip(formatBytes(hit.size_bytes), "chip-muted")}</div>`,
                `  <div class="muted memory-search-snippet">${escapeHtml(hit.snippet || "")}</div>`,
                "</div>",
              ].join("\n")
            )
            .join("\n"),
          "</div>",
        ].join("\n")
      : `<div class="muted memory-search-results" data-role="memory-search-results">No daily memory matches for “${escapeHtml(search.query || "")}”.</div>`;
  }

  return [
    '<section class="workspace-panel" data-role="workspace-openclaw">',
    '  <div class="workspace-dir-bar">',
    `    <span class="muted">Workspace</span> <code>${escapeHtml((workspace && workspace.workspace_dir) || "")}</code>`,
    '    <button type="button" class="btn btn-small" data-action="workspace-refresh">Refresh</button>',
    "  </div>",
    '  <section class="settings-section workspace-files-section">',
    '    <div class="prefs-head"><h3>Workspace files</h3><span class="muted">9 OpenClaw workspace Markdown files</span></div>',
    `    <div class="workspace-files-grid">${cards}</div>`,
    "  </section>",
    renderWorkspaceEditor(state),
    '  <section class="settings-section workspace-memory-section">',
    '    <div class="prefs-head"><h3>Daily Memory Files</h3>',
    `      <span class="muted">${escapeHtml((daily && daily.directory) || "")}</span>`,
    '      <button type="button" class="btn btn-small btn-primary" data-action="workspace-memory-new">Add Memory</button></div>',
    '    <form data-form="workspace-memory-search" class="memory-search-form">',
    `      <label>Search daily memories <input name="q" value="${escapeHtml(state.dailySearchQuery || "")}" placeholder="Search all daily memory files" /></label>`,
    '      <button type="submit" class="btn btn-small">Search</button>',
    "    </form>",
    searchHtml,
    `    <div class="workspace-memory-list">${memoryRows}</div>`,
    "  </section>",
    renderDailyEditor(state),
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderHermesCard(state, kind, entry) {
  if (!entry) return "";
  const formState = state.hermesEditing;
  const editing = Boolean(formState && formState.kind === kind);
  const overLimit = Boolean(entry.over_limit);
  const ratio =
    entry.char_limit > 0 ? Math.min(100, Math.round((entry.chars / entry.char_limit) * 100)) : 0;
  const label = kind === "memory" ? "Agent memory" : "User profile";
  const editForm = editing
    ? [
        `    <form data-form="hermes-save" data-kind="${escapeHtml(kind)}" class="editor-form">`,
        formState.error ? `      <div class="banner banner-error">${escapeHtml(formState.error)}</div>` : "",
        `      <label>Content (Markdown — entries separated by §)<textarea name="content" rows="10">${escapeHtml(formState.content || "")}</textarea></label>`,
        '      <div class="form-grid">',
        `        <label>Character limit<input type="number" name="limit" min="1" max="200000" value="${escapeHtml(formState.limit)}" /></label>`,
        `        <label class="pref-row"><input type="checkbox" name="enabled"${formState.enabled ? " checked" : ""} /><span><strong>Memory enabled</strong></span></label>`,
        "      </div>",
        '      <div class="provider-actions">',
        `        <button type="submit" class="btn btn-primary" data-kind="${escapeHtml(kind)}">Save memory</button>`,
        '        <button type="button" class="btn" data-action="hermes-cancel-edit">Cancel</button>',
        "      </div>",
        "    </form>",
      ]
        .filter(Boolean)
        .join("\n")
    : [
        `    <pre class="config-preview hermes-memory-preview">${escapeHtml(entry.content || "(empty)")}</pre>`,
        '    <div class="provider-actions">',
        `      <button type="button" class="btn btn-small" data-action="hermes-edit" data-kind="${escapeHtml(kind)}">Edit</button>`,
        `      <button type="button" class="btn btn-small" data-action="hermes-toggle" data-kind="${escapeHtml(kind)}" data-enabled="${entry.enabled ? "true" : "false"}">${entry.enabled ? "Disable" : "Enable"}</button>`,
        "    </div>",
      ]
        .filter(Boolean)
        .join("\n");
  return [
    `<section class="settings-section hermes-memory-card" data-role="hermes-memory" data-kind="${escapeHtml(kind)}">`,
    `  <div class="prefs-head"><h3>${escapeHtml(entry.filename)} <span class="muted">— ${escapeHtml(label)}</span></h3>${entry.exists ? chip("exists", "chip-active") : chip("not created", "chip-muted")}${entry.enabled ? chip("enabled", "chip-active") : chip("disabled", "chip-muted")}${overLimit ? " " + chip("over limit", "chip-error") : ""}</div>`,
    `  <div class="muted config-path">${escapeHtml(entry.path || "")}</div>`,
    `  <div class="hermes-meter" data-role="hermes-meter"><div class="hermes-meter-fill${overLimit ? " over" : ""}" style="width:${ratio}%"></div></div>`,
    `  <div class="muted">${escapeHtml(entry.chars)} / ${escapeHtml(entry.char_limit)} chars</div>`,
    editForm,
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderHermesPanel(state) {
  if (state.loadingHermes && !state.hermes) {
    return '<div class="page-empty"><p>Loading Hermes memory…</p></div>';
  }
  const hermes = state.hermes;
  if (!hermes) {
    return '<div class="page-empty"><p>No Hermes memory data loaded.</p></div>';
  }
  const files = hermes.files || {};
  return [
    '<section class="workspace-panel" data-role="workspace-hermes">',
    '  <div class="workspace-dir-bar">',
    `    <span class="muted">Hermes config</span> <code>${escapeHtml(hermes.config_dir || "")}</code>`,
    '    <button type="button" class="btn btn-small" data-action="workspace-refresh">Refresh</button>',
    "  </div>",
    renderHermesCard(state, "memory", files.memory),
    renderHermesCard(state, "user", files.user),
    "</section>",
  ].join("\n");
}

function renderWorkspacePage(state) {
  const s = state || makeWorkspaceState();
  const tab = s.tab === "hermes" ? "hermes" : "openclaw";
  const header = [
    '<header class="page-header">',
    "  <div>",
    '    <span class="page-eyebrow">Extension</span>',
    "    <h2>Workspace</h2>",
    "    <p>OpenClaw workspace files, daily memory notes and Hermes memory editor.</p>",
    "  </div>",
    '  <span class="page-badge">M3</span>',
    "</header>",
    '<div class="provider-actions workspace-tabs">',
    `  <button type="button" class="btn${tab === "openclaw" ? " btn-primary" : ""}" data-action="workspace-tab" data-tab="openclaw">OpenClaw Workspace</button>`,
    `  <button type="button" class="btn${tab === "hermes" ? " btn-primary" : ""}" data-action="workspace-tab" data-tab="hermes">Hermes Memory</button>`,
    "</div>",
  ].join("\n");
  const banners = [
    s.error ? `<div class="banner banner-error">${escapeHtml(s.error)}</div>` : "",
    s.notice ? `<div class="banner banner-info">${escapeHtml(s.notice)}</div>` : "",
  ]
    .filter(Boolean)
    .join("\n");
  let body;
  if (!s.loaded && s.loading) {
    body = '<div class="page-empty"><p>Loading workspace…</p></div>';
  } else if (tab === "hermes") {
    body = renderHermesPanel(s);
  } else {
    body = renderOpenClawPanel(s);
  }
  return [
    '<section class="workspace-page" data-page="workspace">',
    header,
    banners,
    body,
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function createWorkspacePage(options = {}) {
  const root = options.root || null;
  const client =
    options.client ||
    createDaemonClient(options.bridge || (typeof window !== "undefined" ? window.skillSwitch : null));
  const state = makeWorkspaceState();
  let active = false;
  let mounted = false;

  function render() {
    if (!root) return;
    root.innerHTML = renderWorkspacePage(state);
  }

  async function runAction(task) {
    try {
      await task();
    } catch (error) {
      state.error = friendlyError(error && error.message ? error.message : "unexpected_error");
      render();
    }
  }

  async function loadWorkspace() {
    state.loading = true;
    state.error = "";
    if (!state.loaded) render();
    const [wsRes, dailyRes] = await Promise.all([
      client.getWorkspace(),
      client.listDailyMemory(),
    ]);
    state.loading = false;
    if (!wsRes || !wsRes.ok) {
      state.error = friendlyError(wsRes && wsRes.error);
      state.loaded = false;
      render();
      return;
    }
    state.workspace = wsRes.data || null;
    if (dailyRes && dailyRes.ok) state.dailyList = dailyRes.data || null;
    else state.dailyList = { files: [], today: todayLocal() };
    state.loaded = true;
    if (state.tab === "hermes" && !state.hermes) await loadHermes();
    else render();
  }

  async function reloadWorkspaceList() {
    const res = await client.getWorkspace();
    if (res && res.ok) state.workspace = res.data || state.workspace;
  }

  async function reloadDailyList() {
    const res = await client.listDailyMemory();
    if (res && res.ok) state.dailyList = res.data || state.dailyList;
  }

  async function loadHermes() {
    state.loadingHermes = true;
    state.error = "";
    render();
    const res = await client.getHermesMemory();
    state.loadingHermes = false;
    if (!res || !res.ok) {
      state.error = friendlyError(res && res.error);
      render();
      return;
    }
    state.hermes = res.data || null;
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
    const filename = datasetValue(btn, "filename");
    const kind = datasetValue(btn, "kind");
    if (action !== "workspace-memory-delete") state.dailyConfirmDelete = null;
    switch (action) {
      case "workspace-tab": {
        state.tab = datasetValue(btn, "tab") === "hermes" ? "hermes" : "openclaw";
        state.hermesEditing = null;
        if (state.tab === "hermes" && !state.hermes) runAction(() => loadHermes());
        else render();
        break;
      }
      case "workspace-refresh":
        state.notice = "";
        if (state.tab === "hermes") runAction(() => loadHermes());
        else runAction(() => loadWorkspace());
        break;
      case "workspace-file-open":
        runAction(async () => {
          const res = await client.getWorkspaceFile(filename);
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          state.workspaceFile = res.data || null;
          render();
        });
        break;
      case "workspace-file-close":
        state.workspaceFile = null;
        render();
        break;
      case "workspace-memory-new": {
        const today = (state.dailyList && state.dailyList.today) || todayLocal();
        state.dailyFile = {
          filename: `${today}.md`,
          date: today,
          content: "",
          exists: false,
          isNew: true,
        };
        render();
        break;
      }
      case "workspace-memory-open":
        runAction(async () => {
          const res = await client.getDailyMemory(filename);
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          state.dailyFile = res.data || null;
          render();
        });
        break;
      case "workspace-memory-close":
        state.dailyFile = null;
        render();
        break;
      case "workspace-memory-delete": {
        if (state.dailyConfirmDelete !== filename) {
          state.dailyConfirmDelete = filename;
          state.notice = "Click Confirm delete to permanently remove this daily memory file.";
          render();
          break;
        }
        state.dailyConfirmDelete = null;
        runAction(async () => {
          const res = await client.deleteDailyMemory(filename);
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          state.notice = `Deleted daily memory ${filename}.`;
          if (state.dailyFile && state.dailyFile.filename === filename) {
            state.dailyFile = null;
          }
          await reloadDailyList();
          render();
        });
        break;
      }
      case "hermes-edit": {
        const entry = state.hermes && state.hermes.files ? state.hermes.files[kind] : null;
        if (!entry) break;
        state.hermesEditing = {
          kind,
          content: entry.content || "",
          limit: entry.char_limit,
          enabled: Boolean(entry.enabled),
          error: "",
        };
        render();
        break;
      }
      case "hermes-cancel-edit":
        state.hermesEditing = null;
        render();
        break;
      case "hermes-toggle":
        runAction(async () => {
          const enabled = datasetValue(btn, "enabled") === "true";
          const res = await client.updateHermesMemory(kind, { enabled: !enabled });
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          state.notice = `${kind === "memory" ? "Agent memory" : "User profile"} ${enabled ? "disabled" : "enabled"}.`;
          await loadHermes();
        });
        break;
      default:
        break;
    }
  }

  function handleSubmit(event) {
    if (!active) return;
    const formEl = event && event.target;
    if (!formEl) return;
    const formName = datasetValue(formEl, "form");
    if (typeof event.preventDefault === "function") event.preventDefault();
    if (formName === "workspace-file-save") {
      if (!state.workspaceFile) return;
      const filename = state.workspaceFile.filename;
      const content = readNamedValue(formEl, "content");
      runAction(async () => {
        const res = await client.saveWorkspaceFile(filename, content);
        if (!res || !res.ok) {
          state.error = friendlyError(res && res.error);
          render();
          return;
        }
        state.workspaceFile = {
          ...state.workspaceFile,
          content,
          exists: true,
        };
        state.notice = `Saved ${filename}.`;
        await reloadWorkspaceList();
        render();
      });
      return;
    }
    if (formName === "workspace-memory-save") {
      if (!state.dailyFile) return;
      const filename = state.dailyFile.filename;
      const content = readNamedValue(formEl, "content");
      runAction(async () => {
        const res = await client.saveDailyMemory(filename, content);
        if (!res || !res.ok) {
          state.error = friendlyError(res && res.error);
          render();
          return;
        }
        state.notice = `Saved daily memory ${filename}.`;
        state.dailyFile = null;
        await reloadDailyList();
        render();
      });
      return;
    }
    if (formName === "workspace-memory-search") {
      state.dailySearchQuery = readNamedValue(formEl, "q").trim();
      if (!state.dailySearchQuery) {
        state.dailySearch = null;
        render();
        return;
      }
      runAction(async () => {
        const res = await client.searchDailyMemory(state.dailySearchQuery);
        if (!res || !res.ok) {
          state.error = friendlyError(res && res.error);
          render();
          return;
        }
        state.dailySearch = res.data || { query: state.dailySearchQuery, results: [] };
        render();
      });
      return;
    }
    if (formName === "hermes-save") {
      const editing = state.hermesEditing;
      if (!editing) return;
      const kind = datasetValue(formEl, "kind") || editing.kind;
      const content = readNamedValue(formEl, "content");
      const limitRaw = readNamedValue(formEl, "limit");
      const limit = Number(limitRaw);
      const enabled = readChecked(formEl, "enabled");
      if (!Number.isInteger(limit) || limit <= 0 || limit > 200000) {
        editing.error = "Character limit must be an integer between 1 and 200000.";
        render();
        return;
      }
      editing.content = content;
      editing.limit = limit;
      editing.enabled = enabled;
      editing.error = "";
      runAction(async () => {
        const res = await client.updateHermesMemory(kind, {
          content,
          limit,
          enabled,
        });
        if (!res || !res.ok) {
          editing.error = friendlyError(res && res.error);
          render();
          return;
        }
        state.hermesEditing = null;
        state.notice = `Saved ${kind === "memory" ? "agent memory" : "user profile"}.`;
        await loadHermes();
      });
    }
  }

  function show() {
    active = true;
    if (!mounted && root && typeof root.addEventListener === "function") {
      root.addEventListener("click", handleClick);
      root.addEventListener("submit", handleSubmit);
      mounted = true;
    }
    if (!state.loaded) return loadWorkspace();
    render();
    return null;
  }

  function hide() {
    active = false;
  }

  return { show, hide, handleClick, handleSubmit };
}

module.exports = {
  createWorkspacePage,
  makeWorkspaceState,
  renderWorkspacePage,
};
