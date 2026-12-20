"use strict";

// Prompts library page: per-app prompt list, markdown editor, one-enabled
// toggle, copy across apps, current-file status and import.

const { escapeHtml } = require("./sidebar");
const { createDaemonClient } = require("./api");
const { friendlyError, isSessionError } = require("./app_page");

function makePromptsState() {
  return {
    loaded: false,
    loading: false,
    error: "",
    notice: "",
    appFilter: "claude",
    query: "",
    prompts: [],
    targets: [],
    apps: [],
    current: null,
    currentError: "",
    editor: null,
    copyFor: null,
    copyError: "",
    copySelection: {},
    confirmDeleteId: null,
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

function readChecked(form, name) {
  if (!form) return false;
  try {
    if (form.elements && typeof form.elements.namedItem === "function") {
      const item = form.elements.namedItem(name);
      return Boolean(item && item.checked);
    }
    if (typeof form.querySelector === "function") {
      const item = form.querySelector(`[name="${name}"]`);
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

function appLabel(state, appId) {
  const target = (state.targets || []).find((item) => item.app_id === appId);
  if (target) return target.label || appId;
  const app = (state.apps || []).find((item) => item.id === appId);
  return app ? app.label || appId : appId;
}

function promptPreview(content) {
  const text = String(content || "").replace(/\s+/g, " ").trim();
  if (text.length <= 160) return text;
  return text.slice(0, 157) + "…";
}

function renderCurrentPanel(state) {
  const appId = state.appFilter;
  if (!appId) return "";
  const target = (state.targets || []).find((item) => item.app_id === appId);
  const current = state.current;
  const exists = current && current.exists;
  const managed = current && current.managed_prompt_id;
  const matches = current && current.matches_managed;
  const content = current && typeof current.content === "string" ? current.content : "";
  return [
    '<section class="settings-section prompt-current" data-role="prompt-current">',
    `  <div class="prefs-head"><h3>Current instruction file — ${escapeHtml(appLabel(state, appId))}</h3><span class="muted">${escapeHtml((target && target.filename) || (current && current.filename) || "")}</span><button type="button" class="btn btn-small" data-action="prompt-import-current">Import current file</button></div>`,
    state.currentError ? `  <div class="banner banner-error">${escapeHtml(state.currentError)}</div>` : "",
    `  <div class="muted config-path">${escapeHtml((target && target.path) || (current && current.path) || "")}</div>`,
    `  <div class="provider-actions">${exists ? chip("file exists", "chip-active") : chip("no file", "chip-muted")}${managed ? chip(matches ? "managed prompt active" : "managed file modified", "chip-muted") : ""}</div>`,
    content
      ? `  <details class="app-options"><summary>Preview current content (${content.length} chars)</summary><pre class="config-preview">${escapeHtml(content)}</pre></details>`
      : "",
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderPromptList(state) {
  const prompts = Array.isArray(state.prompts) ? state.prompts : [];
  if (!prompts.length) {
    return '<div class="page-empty"><p>No prompts yet for this filter. Create one or import the current instruction file.</p></div>';
  }
  const rows = prompts
    .map((prompt) => {
      const confirmDelete = state.confirmDeleteId === prompt.id;
      const busy = (key) => (state.busy[`prompt:${prompt.id}:${key}`] ? " disabled" : "");
      return [
        `<div class="prompt-row" data-prompt-id="${escapeHtml(prompt.id)}" data-prompt-app="${escapeHtml(prompt.app_id)}">`,
        `  <div class="prompt-info">`,
        `    <div class="prompt-head"><strong>${escapeHtml(prompt.name)}</strong> ${chip(appLabel(state, prompt.app_id))}${prompt.enabled ? " " + chip("enabled", "chip-active") : " " + chip("disabled", "chip-muted")}${prompt.source && prompt.source !== "user" ? " " + chip(prompt.source, "chip-muted") : ""}</div>`,
        prompt.description ? `    <div class="muted">${escapeHtml(prompt.description)}</div>` : "",
        `    <div class="muted prompt-preview">${escapeHtml(promptPreview(prompt.content))}</div>`,
        "  </div>",
        `  <div class="provider-actions">`,
        `    <button type="button" class="btn btn-small" data-action="prompt-edit" data-prompt-id="${escapeHtml(prompt.id)}">Edit</button>`,
        `    <button type="button" class="btn btn-small" data-action="prompt-toggle" data-prompt-id="${escapeHtml(prompt.id)}"${busy("toggle")}>${prompt.enabled ? "Disable" : "Enable"}</button>`,
        `    <button type="button" class="btn btn-small" data-action="prompt-copy" data-prompt-id="${escapeHtml(prompt.id)}">Copy</button>`,
        `    <button type="button" class="btn btn-small btn-danger" data-action="prompt-delete" data-prompt-id="${escapeHtml(prompt.id)}"${busy("delete")}>${confirmDelete ? "Confirm delete" : "Delete"}</button>`,
        "  </div>",
        "</div>",
      ]
        .filter(Boolean)
        .join("\n");
    })
    .join("\n");
  return `<div class="prompt-list">${rows}</div>`;
}

function renderEditorModal(state) {
  const editor = state.editor;
  if (!editor) return "";
  const isEdit = editor.mode === "edit";
  const appOptions = (state.apps || [])
    .map(
      (app) =>
        `<option value="${escapeHtml(app.id)}"${app.id === editor.app_id ? " selected" : ""}>${escapeHtml(app.label || app.id)}</option>`
    )
    .join("");
  return [
    '<div class="modal-backdrop" data-modal="prompt">',
    '  <div class="modal modal-wide" role="dialog" aria-modal="true" aria-label="Prompt editor">',
    `    <div class="modal-head"><h3>${isEdit ? "Edit prompt" : "New prompt"}</h3><button type="button" class="btn btn-icon" data-action="prompt-cancel-edit" aria-label="Close">×</button></div>`,
    editor.error ? `    <div class="banner banner-error">${escapeHtml(editor.error)}</div>` : "",
    '    <form data-form="prompt-editor" class="editor-form">',
    '      <div class="form-grid">',
    isEdit
      ? `      <input type="hidden" name="app_id" value="${escapeHtml(editor.app_id || "")}" />`
      : `      <label>App<select name="app_id">${appOptions}</select></label>`,
    `      <label>Name<input name="name" value="${escapeHtml(editor.name || "")}" maxlength="120" required /></label>`,
    "      </div>",
    `      <label>Description<input name="description" value="${escapeHtml(editor.description || "")}" maxlength="1000" /></label>`,
    `      <label>Prompt content (Markdown)<textarea name="content" rows="12">${escapeHtml(editor.content || "")}</textarea></label>`,
    `      <label class="pref-row"><input type="checkbox" name="enabled"${editor.enabled ? " checked" : ""} /><span><strong>Enable after saving</strong> (writes the app instruction file)</span></label>`,
    '      <div class="provider-actions">',
    `        <button type="submit" class="btn btn-primary"${state.busy["prompt:save"] ? " disabled" : ""}>Save prompt</button>`,
    '        <button type="button" class="btn" data-action="prompt-cancel-edit">Cancel</button>',
    "      </div>",
    "    </form>",
    "  </div>",
    "</div>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderCopyModal(state) {
  if (!state.copyFor) return "";
  const prompt = (state.prompts || []).find((item) => item.id === state.copyFor);
  const apps = (state.apps || []).filter(
    (app) => !prompt || app.id !== prompt.app_id
  );
  const rows = apps
    .map(
      (app) =>
        `<label class="pref-row"><input type="checkbox" name="target_${escapeHtml(app.id)}"${state.copySelection && state.copySelection[app.id] ? " checked" : ""} /><span><strong>${escapeHtml(app.label || app.id)}</strong></span></label>`
    )
    .join("");
  return [
    '<div class="modal-backdrop" data-modal="prompt-copy">',
    '  <div class="modal modal-wide" role="dialog" aria-modal="true" aria-label="Copy prompt">',
    `    <div class="modal-head"><h3>Copy prompt${prompt ? ` — ${escapeHtml(prompt.name)}` : ""}</h3><button type="button" class="btn btn-icon" data-action="prompt-copy-cancel" aria-label="Close">×</button></div>`,
    state.copyError ? `    <div class="banner banner-error">${escapeHtml(state.copyError)}</div>` : "",
    '    <form data-form="prompt-copy" class="editor-form">',
    '      <fieldset class="editor-fieldset"><legend>Target apps</legend><div class="prefs-grid">',
    rows,
    "      </div></fieldset>",
    '      <div class="provider-actions">',
    '        <button type="submit" class="btn btn-primary">Copy prompt</button>',
    '        <button type="button" class="btn" data-action="prompt-copy-cancel">Cancel</button>',
    "      </div>",
    "    </form>",
    "  </div>",
    "</div>",
  ].join("\n");
}

function renderPromptsPage(state) {
  const s = state || makePromptsState();
  const appOptions = ['<option value="">All apps</option>']
    .concat(
      (s.apps || []).map(
        (app) =>
          `<option value="${escapeHtml(app.id)}"${app.id === s.appFilter ? " selected" : ""}>${escapeHtml(app.label || app.id)}</option>`
      )
    )
    .join("");
  const header = [
    '<header class="page-header">',
    "  <div>",
    '    <span class="page-eyebrow">Extension</span>',
    "    <h2>Prompts</h2>",
    "    <p>Prompt library written to each app's instruction file. One prompt is enabled per app.</p>",
    "  </div>",
    '  <span class="page-badge">M3</span>',
    "</header>",
    '<div class="provider-actions prompt-toolbar">',
    '  <button type="button" class="btn" data-action="prompt-refresh">Refresh</button>',
    '  <button type="button" class="btn btn-primary" data-action="prompt-new">New prompt</button>',
    "</div>",
    '<form data-form="prompt-filter" class="prompt-filter">',
    `  <label>App<select name="app">${appOptions}</select></label>`,
    `  <label>Search<input name="query" value="${escapeHtml(s.query || "")}" placeholder="name, description, content" /></label>`,
    '  <button type="submit" class="btn">Apply</button>',
    "</form>",
  ].join("\n");
  const banners = [
    s.error ? `<div class="banner banner-error">${escapeHtml(s.error)}</div>` : "",
    s.notice ? `<div class="banner banner-info">${escapeHtml(s.notice)}</div>` : "",
  ]
    .filter(Boolean)
    .join("\n");
  let body;
  if (!s.loaded && s.loading) {
    body = '<div class="page-empty"><p>Loading prompts…</p></div>';
  } else {
    body = renderPromptList(s);
  }
  return [
    '<section class="prompts-page" data-page="prompts">',
    header,
    banners,
    renderCurrentPanel(s),
    body,
    renderEditorModal(s),
    renderCopyModal(s),
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function createPromptsPage(options = {}) {
  const root = options.root || null;
  const client =
    options.client ||
    createDaemonClient(options.bridge || (typeof window !== "undefined" ? window.skillSwitch : null));
  const state = makePromptsState();
  let active = false;
  let mounted = false;

  function render() {
    if (!root) return;
    root.innerHTML = renderPromptsPage(state);
  }

  function isSession(error) {
    return isSessionError(error);
  }

  async function load() {
    state.loading = true;
    state.error = "";
    if (!state.loaded) render();
    const appId = state.appFilter;
    const results = await Promise.all([
      client.listPrompts(appId || null, state.query || ""),
      appId ? client.promptCurrent(appId) : Promise.resolve(null),
    ]);
    state.loading = false;
    const listRes = results[0];
    const currentRes = results[1];
    if (!listRes || !listRes.ok) {
      if (isSession(listRes && listRes.error)) {
        state.error = friendlyError(listRes.error);
      } else {
        state.error = friendlyError(listRes && listRes.error);
      }
      state.loaded = false;
      render();
      return;
    }
    const data = listRes.data || {};
    state.prompts = Array.isArray(data.prompts) ? data.prompts : [];
    state.targets = Array.isArray(data.targets) ? data.targets : [];
    state.apps = Array.isArray(data.apps) ? data.apps : [];
    if (!appId) {
      state.current = null;
      state.currentError = "";
    } else if (currentRes && currentRes.ok) {
      state.current = currentRes.data || null;
      state.currentError = "";
    } else {
      state.current = null;
      state.currentError = friendlyError(currentRes && currentRes.error);
    }
    state.loaded = true;
    render();
  }

  function openEditor(mode, prompt) {
    const source = prompt || {};
    const defaultApp =
      state.appFilter ||
      (state.apps[0] && state.apps[0].id) ||
      "claude";
    state.editor = {
      mode,
      id: source.id || null,
      app_id: source.app_id || defaultApp,
      name: source.name || "",
      description: source.description || "",
      content: source.content || "",
      enabled: Boolean(source.enabled),
      error: "",
    };
    render();
  }

  async function saveEditor(formEl) {
    if (!state.editor) return;
    const payload = {
      name: readNamedValue(formEl, "name").trim(),
      description: readNamedValue(formEl, "description").trim(),
      content: readNamedValue(formEl, "content"),
      enabled: readChecked(formEl, "enabled"),
    };
    if (state.editor.mode === "create") {
      payload.app_id = readNamedValue(formEl, "app_id") || state.editor.app_id;
    }
    if (!payload.name) {
      state.editor.error = "Name is required.";
      render();
      return;
    }
    state.busy["prompt:save"] = true;
    state.editor.error = "";
    render();
    const isEdit = state.editor.mode === "edit" && state.editor.id;
    const res = isEdit
      ? await client.updatePrompt(state.editor.id, payload)
      : await client.createPrompt(payload);
    delete state.busy["prompt:save"];
    if (!res || !res.ok) {
      state.editor.error = friendlyError(res && res.error);
      render();
      return;
    }
    state.editor = null;
    state.notice = isEdit ? "Prompt updated." : "Prompt created.";
    await load();
  }

  async function runAction(task) {
    try {
      await task();
    } catch (error) {
      state.error = friendlyError(error && error.message ? error.message : "unexpected_error");
      render();
    }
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
    const promptId = datasetValue(btn, "promptId");
    if (action !== "prompt-delete") state.confirmDeleteId = null;
    switch (action) {
      case "prompt-refresh":
        runAction(() => load());
        break;
      case "prompt-new":
        openEditor("create", null);
        break;
      case "prompt-edit": {
        const prompt = state.prompts.find((item) => item.id === promptId);
        if (prompt) openEditor("edit", prompt);
        break;
      }
      case "prompt-cancel-edit":
        state.editor = null;
        render();
        break;
      case "prompt-toggle":
        runAction(async () => {
          const prompt = state.prompts.find((item) => item.id === promptId);
          if (!prompt) return;
          const key = `prompt:${promptId}:toggle`;
          state.busy[key] = true;
          render();
          const res = prompt.enabled
            ? await client.disablePrompt(promptId)
            : await client.enablePrompt(promptId);
          delete state.busy[key];
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          if (prompt.enabled) {
            const modified = res.data && res.data.file_modified;
            state.notice = modified
              ? "Prompt disabled; the instruction file was modified externally and kept."
              : "Prompt disabled.";
          } else {
            state.notice = "Prompt enabled and written to the app instruction file.";
          }
          await load();
        });
        break;
      case "prompt-copy":
        state.copyFor = promptId;
        state.copyError = "";
        state.copySelection = {};
        render();
        break;
      case "prompt-copy-cancel":
        state.copyFor = null;
        state.copyError = "";
        render();
        break;
      case "prompt-delete":
        if (state.confirmDeleteId === promptId) {
          state.confirmDeleteId = null;
          runAction(async () => {
            const key = `prompt:${promptId}:delete`;
            state.busy[key] = true;
            render();
            const res = await client.deletePrompt(promptId);
            delete state.busy[key];
            if (!res || !res.ok) {
              state.error = friendlyError(res && res.error);
              render();
              return;
            }
            state.notice = "Prompt deleted.";
            await load();
          });
        } else {
          state.confirmDeleteId = promptId;
          state.notice = "Click Confirm delete to remove this prompt.";
          render();
        }
        break;
      case "prompt-import-current":
        if (!state.appFilter) {
          state.notice = "Select an app first to import its instruction file.";
          render();
          break;
        }
        runAction(async () => {
          const res = await client.importCurrentPrompt(state.appFilter);
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          state.notice = "Imported the current instruction file as a prompt.";
          await load();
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
    if (formName === "prompt-editor") {
      runAction(() => saveEditor(formEl));
      return;
    }
    if (formName === "prompt-filter") {
      state.appFilter = readNamedValue(formEl, "app");
      state.query = readNamedValue(formEl, "query").trim();
      runAction(() => load());
      return;
    }
    if (formName === "prompt-copy") {
      const prompt = state.prompts.find((item) => item.id === state.copyFor);
      if (!prompt) return;
      const selected = [];
      for (const app of state.apps || []) {
        if (app.id === prompt.app_id) continue;
        if (readChecked(formEl, `target_${app.id}`)) selected.push(app.id);
      }
      if (!selected.length) {
        state.copyError = "Choose at least one target app.";
        render();
        return;
      }
      runAction(async () => {
        const res = await client.copyPrompt(prompt.id, selected);
        if (!res || !res.ok) {
          state.copyError = friendlyError(res && res.error);
          render();
          return;
        }
        const created = res.data && Array.isArray(res.data.created) ? res.data.created : [];
        state.copyFor = null;
        state.copyError = "";
        state.notice = `Copied prompt to ${created.length} app(s).`;
        await load();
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
  createPromptsPage,
  makePromptsState,
  renderPromptsPage,
};
