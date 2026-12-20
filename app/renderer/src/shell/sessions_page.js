"use strict";

// Sessions page: browse, search, read, export, resume and delete CLI session
// history across supported apps. The daemon owns scanning/indexing; this page
// renders lists/groups/details and wires user actions.

const { escapeHtml } = require("./sidebar");
const { createDaemonClient } = require("./api");
const { friendlyError } = require("./app_page");

function makeSessionsState() {
  return {
    loaded: false,
    loading: false,
    error: "",
    notice: "",
    appFilter: "",
    query: "",
    group: "time",
    archive: "all",
    sessions: [],
    groups: [],
    counts: {},
    apps: [],
    locations: [],
    index: { enabled: true, ready: false },
    textSearch: null,
    textSearchLoading: false,
    detail: null,
    detailLoading: false,
    detailError: "",
    view: "all",
    find: "",
    highlight: null,
    exportData: null,
    selecting: false,
    selected: {},
    confirmDeleteId: null,
    confirmBatch: false,
    showLocations: false,
    resumeResult: null,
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
    if (typeof form.querySelector === "function") {
      const item = form.querySelector(`[name="${name}"]`);
      if (item && typeof item.value === "string") return item.value;
    }
  } catch (error) {
    return "";
  }
  return "";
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

function formatTime(ts) {
  const value = Number(ts);
  if (!value || !Number.isFinite(value)) return "";
  try {
    const date = new Date(value * 1000);
    if (Number.isNaN(date.getTime())) return "";
    const pad = (part) => String(part).padStart(2, "0");
    return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())} ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())}`;
  } catch (error) {
    return "";
  }
}

function appLabel(state, appId) {
  const app = (state.apps || []).find((item) => item.id === appId);
  if (app) return app.label || appId;
  const session = (state.sessions || []).find((item) => item.app_id === appId);
  return (session && session.label) || appId || "";
}

function truncate(text, max) {
  const value = String(text || "").replace(/\s+/g, " ").trim();
  if (value.length <= max) return value;
  return value.slice(0, max - 1) + "…";
}

function selectedCount(state) {
  return Object.keys(state.selected || {}).filter((key) => state.selected[key]).length;
}

async function copyText(text) {
  try {
    if (
      typeof navigator !== "undefined" &&
      navigator.clipboard &&
      typeof navigator.clipboard.writeText === "function"
    ) {
      await navigator.clipboard.writeText(String(text || ""));
      return true;
    }
  } catch (error) {
    return false;
  }
  return false;
}

function triggerDownload(filename, content) {
  try {
    if (typeof document === "undefined" || typeof Blob === "undefined") return false;
    const blob = new Blob([content], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename || "session.md";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    return true;
  } catch (error) {
    return false;
  }
}

function renderResumeResult(state) {
  const result = state.resumeResult;
  if (!result || !result.command) return "";
  return [
    '<section class="settings-section session-resume" data-role="session-resume">',
    `  <div class="prefs-head"><h3>Resume command</h3><button type="button" class="btn btn-small" data-action="session-copy-command">Copy command</button></div>`,
    `  <div class="muted">${escapeHtml(result.cwd || "")}</div>`,
    `  <pre class="config-preview">${escapeHtml(result.command)}</pre>`,
    "</section>",
  ].join("\n");
}

function renderLocationsPanel(state) {
  if (!state.showLocations) return "";
  const rows = (state.locations || [])
    .map(
      (location) => [
        "<tr>",
        `  <td><strong>${escapeHtml(location.label || location.app_id)}</strong></td>`,
        `  <td>${(location.roots || [])
          .map((root) => `<code>${escapeHtml(root)}</code>`)
          .join("<br />")}</td>`,
        `<td>${location.resume_supported ? chip("resume", "chip-active") : chip("no resume", "chip-muted")}</td>`,
        "</tr>",
      ].join("\n")
    )
    .join("\n");
  return [
    '<section class="settings-section session-locations" data-role="session-locations">',
    '  <div class="prefs-head"><h3>Where sessions are stored</h3><button type="button" class="btn btn-small" data-action="session-locations-toggle">Close</button></div>',
    '  <div class="session-table-wrap"><table class="session-locations-table"><thead><tr><th>App</th><th>Paths</th><th>Resume</th></tr></thead>',
    `  <tbody>${rows}</tbody></table></div>`,
    "</section>",
  ].join("\n");
}

function renderTextSearch(state) {
  if (state.textSearchLoading) {
    return '<div class="muted session-search-status" data-role="session-text-loading">Searching message text…</div>';
  }
  const search = state.textSearch;
  if (!search) return "";
  if (search.enabled === false) {
    return '<div class="muted session-search-status" data-role="session-text-results">Message text search is turned off.</div>';
  }
  const results = Array.isArray(search.results) ? search.results : [];
  if (!search.query) return "";
  if (!results.length) {
    return `<div class="muted session-search-status" data-role="session-text-results">No message text matches for “${escapeHtml(search.query)}”.</div>`;
  }
  const hits = results
    .map((hit) => {
      const extra = (hit.matches || [])
        .slice(1, 3)
        .map(
          (match) =>
            `      <div class="muted session-text-match">${escapeHtml(match.excerpt || "")}</div>`
        )
        .join("\n");
      return [
        `<div class="session-text-hit" data-action="session-open" data-session-id="${escapeHtml(hit.session_id)}">`,
        `  <div><strong>${escapeHtml(hit.title || hit.session_id)}</strong> ${chip(appLabel(state, hit.app_id))} ${hit.match_count > 1 ? chip(`${hit.match_count} matches`, "chip-muted") : ""}</div>`,
        `  <div class="session-text-excerpt">Text: ${escapeHtml(hit.excerpt || "")}</div>`,
        extra,
        "</div>",
      ]
        .filter(Boolean)
        .join("\n");
    })
    .join("\n");
  return [
    `<section class="session-text-results" data-role="session-text-results">`,
    `  <div class="muted">Message text matches · ${results.length}</div>`,
    hits,
    "</section>",
  ].join("\n");
}

function renderSessionRow(state, session) {
  const id = session.id;
  const selected = Boolean(state.selected && state.selected[id]);
  const confirming = state.confirmDeleteId === id;
  const archived = session.archived ? " " + chip("archived", "chip-muted") : "";
  const checkbox = state.selecting
    ? `<input type="checkbox" data-action="session-check" data-session-id="${escapeHtml(id)}"${selected ? " checked" : ""} aria-label="Select session" />`
    : "";
  const resumeButtons = [
    `<button type="button" class="btn btn-small" data-action="session-resume" data-session-id="${escapeHtml(id)}"${session.can_resume ? "" : " disabled"}>Resume</button>`,
    `<button type="button" class="btn btn-small" data-action="session-copy-resume" data-session-id="${escapeHtml(id)}"${session.can_resume ? "" : " disabled"}>Copy resume command</button>`,
  ].join("");
  const deleteButton = session.can_delete
    ? `<button type="button" class="btn btn-small btn-danger" data-action="session-delete" data-session-id="${escapeHtml(id)}">${confirming ? "Confirm delete" : "Delete"}</button>`
    : "";
  return [
    `<div class="session-row${selected ? " selected" : ""}" data-session-id="${escapeHtml(id)}" data-session-app="${escapeHtml(session.app_id)}">`,
    checkbox ? `  <div class="session-check">${checkbox}</div>` : "",
    `  <div class="session-info" data-action="session-open" data-session-id="${escapeHtml(id)}">`,
    `    <div class="session-head"><strong>${escapeHtml(session.title || id)}</strong> ${chip(appLabel(state, session.app_id))}${archived}</div>`,
    `    <div class="muted session-meta">Updated ${escapeHtml(formatTime(session.updated_at))} · Created ${escapeHtml(formatTime(session.created_at))} · ${escapeHtml(session.message_count || 0)} messages</div>`,
    session.preview ? `    <div class="muted session-preview">${escapeHtml(session.preview)}</div>` : "",
    session.project_dir ? `    <div class="muted session-project">${escapeHtml(session.project_dir)}</div>` : "",
    "  </div>",
    `  <div class="provider-actions session-row-actions">${resumeButtons}${deleteButton}</div>`,
    "</div>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderSessionList(state) {
  const groups = Array.isArray(state.groups) ? state.groups : [];
  if (!groups.length) {
    return '<div class="page-empty"><p>No sessions found for this filter.</p></div>';
  }
  return groups
    .map(
      (group) => [
        `<section class="session-group" data-group-key="${escapeHtml(group.key)}">`,
        `  <h3 class="session-group-head">${escapeHtml(group.label)} <span class="muted">${(group.sessions || []).length}</span></h3>`,
        `  <div class="session-list">${(group.sessions || [])
          .map((session) => renderSessionRow(state, session))
          .join("\n")}</div>`,
        "</section>",
      ].join("\n")
    )
    .join("\n");
}

function renderToolSteps(entries, state) {
  if (!entries.length) return "";
  const items = entries
    .map(({ index, msg }) => {
      const hl = state.highlight === index ? " session-highlight" : "";
      if (msg.kind === "call") {
        return [
          `<div class="session-step${hl}" data-message-index="${index}">`,
          `  <div class="session-step-head"><strong>Tool call — ${escapeHtml(msg.name || "tool")}</strong></div>`,
          `  <pre class="config-preview">${escapeHtml(msg.input || "")}</pre>`,
          "</div>",
        ].join("\n");
      }
      return [
        `<div class="session-step${hl}" data-message-index="${index}">`,
        '  <div class="session-step-head"><strong>Tool result</strong></div>',
        `  <pre class="config-preview">${escapeHtml(msg.output || "")}</pre>`,
        "</div>",
      ].join("\n");
    })
    .join("\n");
  return `<details class="session-steps" open><summary>Steps · ${entries.length}</summary>${items}</details>`;
}

function renderDetailMessage(entry, state) {
  if (entry.type === "steps") {
    return renderToolSteps(entry.items, state);
  }
  const { index, msg } = entry;
  const hl = state.highlight === index ? " session-highlight" : "";
  if (msg.kind === "thinking") {
    return [
      `<div class="session-msg session-msg-thinking${hl}" data-message-index="${index}">`,
      '  <div class="session-role">Thinking</div>',
      `  <div class="session-text">${escapeHtml(msg.text || "")}</div>`,
      "</div>",
    ].join("\n");
  }
  const roleLabel = msg.role === "user" ? "User" : msg.role === "assistant" ? "Assistant" : "System";
  return [
    `<div class="session-msg session-msg-${escapeHtml(msg.role || "system")}${hl}" data-message-index="${index}">`,
    `  <div class="session-role">${roleLabel}</div>`,
    `  <div class="session-text">${escapeHtml(msg.text || "")}</div>`,
    "</div>",
  ].join("\n");
}

function messageSearchText(msg) {
  if (!msg) return "";
  if (msg.kind === "call") return `${msg.name || ""} ${msg.input || ""}`;
  if (msg.kind === "result") return msg.output || "";
  return msg.text || "";
}

function filteredEntries(detail, state) {
  const messages = Array.isArray(detail.messages) ? detail.messages : [];
  const view = state.view || "all";
  const find = String(state.find || "").trim().toLowerCase();
  const selected = [];
  messages.forEach((msg, index) => {
    if (view === "chat" && (msg.role === "tool" || msg.kind)) return;
    if (view === "changes" && msg.role !== "tool") return;
    if (find && !messageSearchText(msg).toLowerCase().includes(find)) return;
    selected.push({ index, msg });
  });
  const entries = [];
  let toolEntries = [];
  const flush = () => {
    if (toolEntries.length) {
      entries.push({ type: "steps", items: toolEntries });
      toolEntries = [];
    }
  };
  for (const item of selected) {
    if (item.msg.role === "tool") {
      toolEntries.push(item);
    } else {
      flush();
      entries.push({ type: "msg", index: item.index, msg: item.msg });
    }
  }
  flush();
  return entries;
}

function renderSessionDetail(state) {
  if (state.detailError) {
    return [
      '<div class="banner banner-error">' + escapeHtml(state.detailError) + "</div>",
      '<div class="provider-actions"><button type="button" class="btn" data-action="session-back">Back to sessions</button></div>',
    ].join("\n");
  }
  const detail = state.detail;
  if (!detail) return "";
  const messages = Array.isArray(detail.messages) ? detail.messages : [];
  const outline = messages
    .map((msg, index) => ({ msg, index }))
    .filter(({ msg }) => msg.role === "user" && !msg.kind && String(msg.text || "").trim());
  const navIndex = (state.sessions || []).findIndex((item) => item.id === detail.id);
  const navTotal = (state.sessions || []).length;
  const prevDisabled = navIndex <= 0 ? " disabled" : "";
  const nextDisabled = navIndex < 0 || navIndex >= navTotal - 1 ? " disabled" : "";
  const archiveChip = detail.archived ? " " + chip("archived", "chip-muted") : "";
  const viewButton = (view, label) =>
    `<button type="button" class="btn btn-small${state.view === view ? " btn-primary" : ""}" data-action="session-view" data-view="${view}">${label}</button>`;
  const outlineHtml = outline.length
    ? [
        '<nav class="session-outline" data-role="session-outline">',
        '  <h4>Conversation outline</h4>',
        "  <ol>",
        outline
          .map(
            ({ msg, index }) =>
              `    <li><button type="button" class="provider-link session-outline-link" data-action="session-jump" data-message-index="${index}">${escapeHtml(truncate(msg.text, 90))}</button></li>`
          )
          .join("\n"),
        "  </ol>",
        "</nav>",
      ].join("\n")
    : "";
  const entries = filteredEntries(detail, state);
  const body = entries.length
    ? entries.map((entry) => renderDetailMessage(entry, state)).join("\n")
    : '<div class="muted">No messages match the current view or find text.</div>';
  const exportPanel = state.exportData
    ? [
        '<section class="settings-section session-export" data-role="session-export">',
        `  <div class="prefs-head"><h3>Markdown export — ${escapeHtml(state.exportData.filename || "session.md")}</h3><button type="button" class="btn btn-small" data-action="session-export-close">Close</button></div>`,
        `  <div class="provider-actions"><button type="button" class="btn btn-small" data-action="session-download-markdown">Download .md</button><button type="button" class="btn btn-small" data-action="session-copy-markdown-text">Copy Markdown</button></div>`,
        `  <pre class="config-preview session-export-preview">${escapeHtml(state.exportData.markdown || "")}</pre>`,
        "</section>",
      ].join("\n")
    : "";
  return [
    `<section class="session-detail" data-role="session-detail" data-session-id="${escapeHtml(detail.id)}">`,
    '  <div class="provider-actions session-detail-toolbar">',
    '    <button type="button" class="btn" data-action="session-back">← Back to sessions</button>',
    `    <button type="button" class="btn btn-small" data-action="session-prev"${prevDisabled}>Previous</button>`,
    `    <button type="button" class="btn btn-small" data-action="session-next"${nextDisabled}>Next</button>`,
    `    <button type="button" class="btn btn-small" data-action="session-resume" data-session-id="${escapeHtml(detail.id)}"${detail.can_resume ? "" : " disabled"}>Resume</button>`,
    `    <button type="button" class="btn btn-small" data-action="session-copy-resume" data-session-id="${escapeHtml(detail.id)}"${detail.can_resume ? "" : " disabled"}>Copy resume command</button>`,
    `    <button type="button" class="btn btn-small" data-action="session-copy-markdown" data-session-id="${escapeHtml(detail.id)}">Copy Markdown</button>`,
    `    <button type="button" class="btn btn-small" data-action="session-export" data-session-id="${escapeHtml(detail.id)}">Export .md</button>`,
    detail.can_delete
      ? `    <button type="button" class="btn btn-small btn-danger" data-action="session-delete" data-session-id="${escapeHtml(detail.id)}">${state.confirmDeleteId === detail.id ? "Confirm delete" : "Delete"}</button>`
      : "",
    "  </div>",
    `  <div class="session-detail-head"><h2>${escapeHtml(detail.title || detail.id)}</h2> ${chip(appLabel(state, detail.app_id))}${archiveChip}</div>`,
    `  <div class="muted session-detail-meta">Session ${escapeHtml(detail.native_id || detail.id)} · Updated ${escapeHtml(formatTime(detail.updated_at))} · Created ${escapeHtml(formatTime(detail.created_at))} · ${messages.length} messages</div>`,
    detail.project_dir
      ? `  <div class="session-detail-path"><button type="button" class="provider-link" data-action="session-copy-path" data-path="${escapeHtml(detail.project_dir)}">${escapeHtml(detail.project_dir)}</button></div>`
      : "",
    `  <div class="provider-actions session-view-switch">${viewButton("all", "All")}${viewButton("chat", "Chat")}${viewButton("changes", "Changes")}</div>`,
    '  <form data-form="session-find" class="session-find-form">',
    `    <label>Find in session <input name="find" value="${escapeHtml(state.find || "")}" placeholder="Search messages" /></label>`,
    '    <button type="submit" class="btn btn-small">Find</button>',
    state.find ? '    <button type="button" class="btn btn-small" data-action="session-find-clear">Clear</button>' : "",
    "  </form>",
    outlineHtml,
    exportPanel,
    `  <div class="session-messages" data-role="session-messages">${body}</div>`,
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderSessionsPage(state) {
  const s = state || makeSessionsState();
  const appOptions = ['<option value="">All apps</option>']
    .concat(
      (s.apps || []).map(
        (app) =>
          `<option value="${escapeHtml(app.id)}"${app.id === s.appFilter ? " selected" : ""}>${escapeHtml(app.label || app.id)} (${app.count || 0})</option>`
      )
    )
    .join("");
  const archiveOptions = [
    ["all", "All statuses"],
    ["archived", "Archived"],
    ["unarchived", "Unarchived"],
  ]
    .map(
      ([value, label]) =>
        `<option value="${value}"${(s.archive || "all") === value ? " selected" : ""}>${label}</option>`
    )
    .join("");
  const header = [
    '<header class="page-header">',
    "  <div>",
    '    <span class="page-eyebrow">Extension</span>',
    "    <h2>Sessions</h2>",
    "    <p>Browse, search and resume conversation sessions from supported CLI tools.</p>",
    "  </div>",
    '  <span class="page-badge">M3</span>',
    "</header>",
    '<div class="provider-actions sessions-toolbar">',
    '  <button type="button" class="btn" data-action="session-refresh">Refresh list</button>',
    `  <button type="button" class="btn${s.selecting ? " btn-primary" : ""}" data-action="session-select-toggle">${s.selecting ? "Done selecting" : "Select multiple…"}</button>`,
    '  <button type="button" class="btn" data-action="session-locations-toggle">Where sessions are stored…</button>',
    `  <button type="button" class="btn" data-action="session-index-toggle">Text index: ${s.index && s.index.enabled === false ? "off" : "on"}</button>`,
    "</div>",
    '<form data-form="sessions-filter" class="sessions-filter">',
    `  <label>App<select name="app">${appOptions}</select></label>`,
    s.appFilter === "codex"
      ? `  <label>Archive status<select name="archive">${archiveOptions}</select></label>`
      : "",
    `  <label>Search<input name="query" value="${escapeHtml(s.query || "")}" placeholder="title, id, project, path" /></label>`,
    '  <button type="submit" class="btn">Apply</button>',
    "</form>",
    '<div class="sessions-group-switch provider-actions">',
    `  <button type="button" class="btn btn-small${s.group === "time" ? " btn-primary" : ""}" data-action="session-group" data-group="time">By time</button>`,
    `  <button type="button" class="btn btn-small${s.group === "project" ? " btn-primary" : ""}" data-action="session-group" data-group="project">By project</button>`,
    "</div>",
  ]
    .filter(Boolean)
    .join("\n");
  const banners = [
    s.error ? `<div class="banner banner-error">${escapeHtml(s.error)}</div>` : "",
    s.notice ? `<div class="banner banner-info">${escapeHtml(s.notice)}</div>` : "",
  ]
    .filter(Boolean)
    .join("\n");
  const selectingBar = s.selecting
    ? [
        '<div class="session-select-bar">',
        `  <span>${selectedCount(s)} selected</span>`,
        '  <button type="button" class="btn btn-small" data-action="session-select-all">Select all matches</button>',
        '  <button type="button" class="btn btn-small" data-action="session-select-clear">Clear</button>',
        `  <button type="button" class="btn btn-small btn-danger" data-action="session-batch-delete"${selectedCount(s) ? "" : " disabled"}>${s.confirmBatch ? `Confirm delete ${selectedCount(s)} sessions` : `Delete ${selectedCount(s)} sessions`}</button>`,
        "</div>",
      ].join("\n")
    : "";
  let content;
  if (s.detail || s.detailLoading || s.detailError) {
    content = s.detailLoading
      ? '<div class="page-empty"><p>Loading session…</p></div>'
      : renderSessionDetail(s);
  } else if (!s.loaded && s.loading) {
    content = '<div class="page-empty"><p>Loading sessions…</p></div>';
  } else {
    content = renderSessionList(s);
  }
  return [
    '<section class="sessions-page" data-page="sessions">',
    header,
    banners,
    renderResumeResult(s),
    renderLocationsPanel(s),
    selectingBar,
    renderTextSearch(s),
    content,
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function createSessionsPage(options = {}) {
  const root = options.root || null;
  const client =
    options.client ||
    createDaemonClient(options.bridge || (typeof window !== "undefined" ? window.skillSwitch : null));
  const state = makeSessionsState();
  let active = false;
  let mounted = false;

  function render() {
    if (!root) return;
    root.innerHTML = renderSessionsPage(state);
  }

  async function load() {
    state.loading = true;
    state.error = "";
    if (!state.loaded) render();
    const res = await client.listSessions({
      app: state.appFilter || null,
      query: state.query || "",
      group: state.group || "time",
      archive: state.archive || "all",
    });
    state.loading = false;
    if (!res || !res.ok) {
      state.error = friendlyError(res && res.error);
      state.loaded = false;
      render();
      return;
    }
    const data = res.data || {};
    state.sessions = Array.isArray(data.sessions) ? data.sessions : [];
    state.groups = Array.isArray(data.groups) ? data.groups : [];
    state.counts = data.counts || {};
    state.apps = Array.isArray(data.apps) ? data.apps : [];
    state.locations = Array.isArray(data.locations) ? data.locations : [];
    state.index = data.index || state.index;
    state.loaded = true;
    if (state.selecting) {
      const validIds = {};
      for (const session of state.sessions) {
        if (state.selected[session.id]) validIds[session.id] = true;
      }
      state.selected = validIds;
    }
    render();
    const query = String(state.query || "").trim();
    if (query.length >= 2) {
      state.textSearchLoading = true;
      state.textSearch = null;
      render();
      const searchRes = await client.searchSessionText(query, state.appFilter || null);
      state.textSearchLoading = false;
      if (searchRes && searchRes.ok) {
        state.textSearch = searchRes.data || { enabled: true, query, results: [] };
      } else {
        state.textSearch = {
          enabled: true,
          query,
          results: [],
          error: friendlyError(searchRes && searchRes.error),
        };
      }
      render();
    } else {
      state.textSearch = null;
      state.textSearchLoading = false;
      render();
    }
  }

  async function runAction(task) {
    try {
      await task();
    } catch (error) {
      state.error = friendlyError(error && error.message ? error.message : "unexpected_error");
      render();
    }
  }

  async function openDetail(sessionId) {
    state.detailLoading = true;
    state.detailError = "";
    state.error = "";
    state.exportData = null;
    state.find = "";
    state.highlight = null;
    state.view = "all";
    render();
    const res = await client.getSession(sessionId);
    state.detailLoading = false;
    if (!res || !res.ok) {
      state.detail = null;
      state.detailError = friendlyError(res && res.error);
      render();
      return;
    }
    state.detail = res.data || null;
    render();
  }

  async function fetchExport() {
    if (!state.detail) return null;
    const res = await client.exportSession(state.detail.id);
    if (!res || !res.ok) {
      state.error = friendlyError(res && res.error);
      render();
      return null;
    }
    state.exportData = res.data || null;
    return state.exportData;
  }

  function goRelative(delta) {
    if (!state.detail) return;
    const index = (state.sessions || []).findIndex((item) => item.id === state.detail.id);
    const next = (state.sessions || [])[index + delta];
    if (next) runAction(() => openDetail(next.id));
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
    const sessionId = datasetValue(btn, "sessionId");
    if (action !== "session-delete") state.confirmDeleteId = null;
    if (action !== "session-batch-delete") state.confirmBatch = false;
    switch (action) {
      case "session-refresh":
        runAction(async () => {
          state.notice = "";
          const res = await client.rescanSessions();
          if (res && res.ok) {
            const count = res.data && res.data.sessions != null ? res.data.sessions : 0;
            state.notice = `Rescanned session folders · ${count} sessions.`;
          }
          await load();
        });
        break;
      case "session-group":
        state.group = datasetValue(btn, "group") || "time";
        state.selecting = false;
        state.selected = {};
        runAction(() => load());
        break;
      case "session-locations-toggle":
        state.showLocations = !state.showLocations;
        render();
        break;
      case "session-index-toggle":
        runAction(async () => {
          const enable = !(state.index && state.index.enabled !== false);
          const res = await client.setSessionIndexEnabled(enable);
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          state.index = res.data || { enabled: enable };
          state.notice = enable ? "Message text index enabled." : "Message text index disabled.";
          if (!enable) state.textSearch = null;
          render();
        });
        break;
      case "session-select-toggle":
        state.selecting = !state.selecting;
        state.selected = {};
        state.confirmBatch = false;
        render();
        break;
      case "session-select-all":
        for (const session of state.sessions || []) state.selected[session.id] = true;
        render();
        break;
      case "session-select-clear":
        state.selected = {};
        state.confirmBatch = false;
        render();
        break;
      case "session-check": {
        if (state.selected[sessionId]) delete state.selected[sessionId];
        else state.selected[sessionId] = true;
        state.confirmBatch = false;
        render();
        break;
      }
      case "session-batch-delete": {
        const ids = Object.keys(state.selected || {}).filter((key) => state.selected[key]);
        if (!ids.length) {
          state.notice = "Select at least one session first.";
          render();
          break;
        }
        if (!state.confirmBatch) {
          state.confirmBatch = true;
          state.notice = `Click Confirm delete ${ids.length} sessions to permanently delete them from disk.`;
          render();
          break;
        }
        runAction(async () => {
          state.confirmBatch = false;
          const res = await client.batchDeleteSessions(ids);
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          const data = res.data || {};
          state.notice = `Deleted ${data.deleted || 0} session(s)${data.failed ? `, ${data.failed} failed` : ""}.`;
          state.selecting = false;
          state.selected = {};
          if (state.detail && ids.includes(state.detail.id)) {
            state.detail = null;
            state.exportData = null;
          }
          await load();
        });
        break;
      }
      case "session-open":
        if (state.selecting) {
          if (state.selected[sessionId]) delete state.selected[sessionId];
          else state.selected[sessionId] = true;
          render();
        } else {
          runAction(() => openDetail(sessionId));
        }
        break;
      case "session-back":
        state.detail = null;
        state.detailError = "";
        state.exportData = null;
        state.find = "";
        state.highlight = null;
        render();
        break;
      case "session-prev":
        goRelative(-1);
        break;
      case "session-next":
        goRelative(1);
        break;
      case "session-view":
        state.view = datasetValue(btn, "view") || "all";
        render();
        break;
      case "session-jump":
        state.highlight = Number(datasetValue(btn, "messageIndex"));
        render();
        break;
      case "session-find-clear":
        state.find = "";
        render();
        break;
      case "session-resume":
      case "session-copy-resume":
        runAction(async () => {
          const res = await client.resumeSession(sessionId);
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          state.resumeResult = res.data || null;
          const command = (res.data && res.data.command) || "";
          const copied = await copyText(command);
          state.notice = copied
            ? `Resume command copied: ${command}`
            : `Resume command ready: ${command}`;
          render();
        });
        break;
      case "session-copy-command":
        runAction(async () => {
          const command = state.resumeResult && state.resumeResult.command;
          if (!command) return;
          const copied = await copyText(command);
          state.notice = copied ? `Copied: ${command}` : `Command: ${command}`;
          render();
        });
        break;
      case "session-copy-path": {
        const path = datasetValue(btn, "path");
        runAction(async () => {
          const copied = await copyText(path);
          state.notice = copied ? `Copied project path: ${path}` : `Project path: ${path}`;
          render();
        });
        break;
      }
      case "session-delete": {
        const confirming = state.confirmDeleteId === sessionId;
        if (!confirming) {
          state.confirmDeleteId = sessionId;
          state.notice = "Click Confirm delete to permanently remove this session file.";
          render();
          break;
        }
        state.confirmDeleteId = null;
        runAction(async () => {
          const res = await client.deleteSession(sessionId);
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          state.notice = "Session deleted.";
          if (state.detail && state.detail.id === sessionId) {
            state.detail = null;
            state.exportData = null;
          }
          await load();
        });
        break;
      }
      case "session-export":
        runAction(async () => {
          const data = await fetchExport();
          if (!data) return;
          triggerDownload(data.filename, data.markdown);
          state.notice = `Session exported as ${data.filename || "Markdown"}.`;
          render();
        });
        break;
      case "session-copy-markdown":
        runAction(async () => {
          const data = await fetchExport();
          if (!data) return;
          const copied = await copyText(data.markdown || "");
          state.notice = copied
            ? "Session Markdown copied."
            : "Session Markdown is ready below.";
          render();
        });
        break;
      case "session-export-close":
        state.exportData = null;
        render();
        break;
      case "session-download-markdown":
        if (state.exportData) {
          triggerDownload(state.exportData.filename, state.exportData.markdown);
          state.notice = `Session exported as ${state.exportData.filename || "Markdown"}.`;
          render();
        }
        break;
      case "session-copy-markdown-text":
        runAction(async () => {
          if (!state.exportData) return;
          const copied = await copyText(state.exportData.markdown || "");
          state.notice = copied ? "Session Markdown copied." : "Copy from the preview below.";
          render();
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
    if (formName === "sessions-filter") {
      state.appFilter = readNamedValue(formEl, "app");
      state.query = readNamedValue(formEl, "query").trim();
      state.archive = state.appFilter === "codex" ? readNamedValue(formEl, "archive") || "all" : "all";
      state.detail = null;
      state.detailError = "";
      state.confirmDeleteId = null;
      runAction(() => load());
      return;
    }
    if (formName === "session-find") {
      state.find = readNamedValue(formEl, "find");
      render();
      return;
    }
  }

  function show() {
    active = true;
    if (!mounted && root && typeof root.addEventListener === "function") {
      root.addEventListener("click", handleClick);
      root.addEventListener("submit", handleSubmit);
      mounted = true;
    }
    if (!state.loaded) return load();
    render();
    return null;
  }

  function hide() {
    active = false;
  }

  return { show, hide, handleClick, handleSubmit };
}

module.exports = {
  createSessionsPage,
  makeSessionsState,
  renderSessionsPage,
  formatTime,
};
