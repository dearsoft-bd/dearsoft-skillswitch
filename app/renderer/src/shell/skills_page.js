"use strict";

// Skills page: shared skills matrix with per-app switches, sync settings,
// repo discovery, skills.sh search, ZIP install, update checks and backups.

const { escapeHtml } = require("./sidebar");
const { createDaemonClient } = require("./api");
const { friendlyError, isSessionError } = require("./app_page");

function makeSkillsState() {
  return {
    loaded: false,
    loading: false,
    error: "",
    notice: "",
    appFilter: "",
    query: "",
    skills: [],
    apps: [],
    settings: {
      master_location: "center",
      sync_method: "auto",
      master_root: "",
    },
    backups: [],
    repos: [],
    repoDiscovery: null,
    repoForm: null,
    repoError: "",
    confirmRepoDeleteId: null,
    localDiscovery: null,
    localError: "",
    registryQuery: "",
    registryResults: [],
    registryError: "",
    updates: {},
    updateCount: 0,
    zipOpen: false,
    zipBase64: "",
    zipFileName: "",
    zipError: "",
    confirmUninstallId: null,
    confirmBackupRestoreId: null,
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
  const app = (state.apps || []).find((item) => item.app_id === appId || item.id === appId);
  return app ? app.label || appId : appId;
}

function renderSettings(state) {
  const settings = state.settings || {};
  const option = (value, current, label) =>
    `<option value="${escapeHtml(value)}"${value === current ? " selected" : ""}>${escapeHtml(label)}</option>`;
  return [
    '<section class="settings-section" data-role="skills-settings">',
    '  <div class="prefs-head"><h3>Storage & sync settings</h3><span class="muted">Master library and how skills are linked into app directories.</span></div>',
    `  <div class="muted config-path">Master root: ${escapeHtml(settings.master_root || "")}</div>`,
    '  <form data-form="skills-settings" class="prompt-filter">',
    `    <label>Master location<select name="master_location">${option("center", settings.master_location || "center", "Skill Switch center (~/.dearsoft-skills-center/skills)")}${option("agents", settings.master_location || "center", "Shared agents dir (~/.agents/skills)")}</select></label>`,
    `    <label>Sync method<select name="sync_method">${option("auto", settings.sync_method || "auto", "Auto (symlink)")}${option("symlink", settings.sync_method || "auto", "Symlink")}${option("copy", settings.sync_method || "auto", "Copy")}</select></label>`,
    '    <button type="submit" class="btn btn-primary">Save settings</button>',
    '    <button type="button" class="btn" data-action="skills-resync">Resync all</button>',
    "  </form>",
    "</section>",
  ].join("\n");
}

function renderMatrix(state) {
  const apps = Array.isArray(state.apps) ? state.apps : [];
  const skills = Array.isArray(state.skills) ? state.skills : [];
  if (!skills.length) {
    return '<div class="page-empty"><p>No skills yet. Scan local app skills, install from a repository, or upload a ZIP.</p></div>';
  }
  const headers = apps
    .map((app) => `<th title="${escapeHtml(app.label || app.app_id)}">${escapeHtml(app.label || app.app_id)}</th>`)
    .join("");
  const rows = skills
    .map((skill) => {
      const bindings = skill.bindings || {};
      const cells = apps
        .map((app) => {
          const appId = app.app_id || app.id;
          const binding = bindings[appId] || {};
          const key = `skill:binding:${skill.id}:${appId}`;
          const busy = state.busy[key] ? " disabled" : "";
          const title = binding.last_sync_error
            ? ` title="${escapeHtml(binding.last_sync_error)}"`
            : "";
          return `<td class="mcp-cell"><input type="checkbox" data-action="skill-toggle-binding" data-skill-id="${escapeHtml(skill.id)}" data-app-id="${escapeHtml(appId)}"${binding.enabled ? " checked" : ""} data-app="${escapeHtml(appId)}"${busy}${title} aria-label="Enable ${escapeHtml(skill.name)} for ${escapeHtml(app.label || appId)}" />${binding.last_sync_error ? ' <span class="chip chip-muted" title="' + escapeHtml(binding.last_sync_error) + '">!</span>' : ""}</td>`;
        })
        .join("");
      const update = state.updates && state.updates[skill.id];
      const confirmUninstall = state.confirmUninstallId === skill.id;
      const busy = (key) => (state.busy[`skill:${skill.id}:${key}`] ? " disabled" : "");
      return [
        `<tr data-skill-id="${escapeHtml(skill.id)}" data-skill-dir="${escapeHtml(skill.dir_name)}">`,
        `  <td><strong>${escapeHtml(skill.name)}</strong> ${chip(skill.dir_name, "chip-muted")}${update && update.update_available ? " " + chip("update", "chip-active") : ""}${skill.source_repo ? " " + chip(skill.source_repo, "chip-muted") : ""}${skill.description ? `<div class="muted">${escapeHtml(skill.description)}</div>` : ""}</td>`,
        `  ${cells}`,
        `  <td class="provider-actions"><button type="button" class="btn btn-small" data-action="skill-sync" data-skill-id="${escapeHtml(skill.id)}"${busy("sync")}>Sync</button><button type="button" class="btn btn-small" data-action="skill-update" data-skill-id="${escapeHtml(skill.id)}"${busy("update")}>Update</button><button type="button" class="btn btn-small btn-danger" data-action="skill-uninstall" data-skill-id="${escapeHtml(skill.id)}"${busy("uninstall")}>${confirmUninstall ? "Confirm uninstall" : "Uninstall"}</button></td>`,
        "</tr>",
      ].join("\n");
    })
    .join("\n");
  return [
    '<div class="mcp-matrix-wrap">',
    '<table class="mcp-matrix skills-matrix" data-role="skills-matrix">',
    `  <thead><tr><th>Skill</th>${headers}<th>Actions</th></tr></thead>`,
    `  <tbody>${rows}</tbody>`,
    "</table>",
    "</div>",
  ].join("\n");
}

function renderDiscovery(state) {
  const repos = Array.isArray(state.repos) ? state.repos : [];
  const repoRows = repos.length
    ? repos
        .map((repo) => {
          const confirmDelete = state.confirmRepoDeleteId === repo.id;
          const busy = (key) => (state.busy[`repo:${repo.id}:${key}`] ? " disabled" : "");
          return [
            `<div class="backup-row" data-repo-id="${escapeHtml(repo.id)}" data-repo-name="${escapeHtml(repo.repo)}">`,
            `  <div class="backup-info"><strong>${escapeHtml(repo.repo)}</strong> ${chip("@" + (repo.branch || "main"), "chip-muted")}${repo.subpath ? " " + chip(repo.subpath, "chip-muted") : ""}${repo.is_builtin ? " " + chip("builtin", "chip-muted") : ""}${repo.enabled === false ? " " + chip("disabled", "chip-muted") : ""}</div>`,
            `  <div class="provider-actions"><button type="button" class="btn btn-small" data-action="skill-repo-discover" data-repo-id="${escapeHtml(repo.id)}"${busy("discover")}>Discover</button><button type="button" class="btn btn-small" data-action="skill-repo-install-all" data-repo-id="${escapeHtml(repo.id)}"${busy("install-all")}>Install all</button><button type="button" class="btn btn-small" data-action="skill-repo-edit" data-repo-id="${escapeHtml(repo.id)}">Edit</button>${repo.is_builtin ? "" : `<button type="button" class="btn btn-small btn-danger" data-action="skill-repo-delete" data-repo-id="${escapeHtml(repo.id)}"${busy("delete")}>${confirmDelete ? "Confirm delete" : "Delete"}</button>`}</div>`,
            "</div>",
          ].join("\n");
        })
        .join("\n")
    : '<p class="muted">No skill repositories yet.</p>';
  const discovered = state.repoDiscovery;
  const discoveredHtml = discovered && Array.isArray(discovered.skills)
    ? [
        '<div class="prompt-list">',
        discovered.skills.length
          ? discovered.skills
              .map(
                (item) =>
                  `<div class="backup-row" data-discovered-skill="${escapeHtml(item.name)}"><div class="backup-info"><strong>${escapeHtml(item.name)}</strong> <span class="muted">${escapeHtml(item.path || "")}</span></div><div class="provider-actions"><button type="button" class="btn btn-small btn-primary" data-action="skill-repo-install" data-repo-id="${escapeHtml(discovered.repo_id)}" data-path="${escapeHtml(item.path || "")}">Install</button></div></div>`
              )
              .join("\n")
          : '<p class="muted">No skills found in this repository.</p>',
        "</div>",
      ].join("\n")
    : "";
  const registryRows = (state.registryResults || [])
    .map(
      (item) =>
        `<div class="backup-row"><div class="backup-info"><strong>${escapeHtml(item.name || "")}</strong>${item.repo ? " " + chip(item.repo, "chip-muted") : ""}<div class="muted">${escapeHtml(item.description || "")}</div>${item.url ? `<div class="muted config-path">${escapeHtml(item.url)}</div>` : ""}</div></div>`
    )
    .join("\n");
  let localHtml = "";
  if (state.localDiscovery) {
    const appsMap = state.localDiscovery.apps || state.localDiscovery;
    const rows = Object.keys(appsMap || {})
      .map((appId) => {
        const info = appsMap[appId] || {};
        const entries = Array.isArray(info.skills) ? info.skills : [];
        return entries
          .map(
            (item) =>
              `<div class="backup-row" data-local-skill="${escapeHtml(item.dir_name)}" data-local-app="${escapeHtml(appId)}"><div class="backup-info"><strong>${escapeHtml(item.name || item.dir_name)}</strong> ${item.registered ? chip("registered", "chip-muted") : ""}<span class="muted">${escapeHtml(appLabel(state, appId))} · ${escapeHtml(item.path || "")}</span></div><div class="provider-actions">${item.registered ? "" : `<button type="button" class="btn btn-small" data-action="skill-local-import" data-app-id="${escapeHtml(appId)}" data-dir-name="${escapeHtml(item.dir_name)}">Import</button>`}</div></div>`
          )
          .join("\n");
      })
      .join("\n");
    localHtml = [
      '<div class="prompt-list">',
      rows || '<p class="muted">No unregistered local skills found.</p>',
      "</div>",
    ].join("\n");
  }
  return [
    '<section class="settings-section" data-role="skills-discovery">',
    '  <div class="prefs-head"><h3>Discovery</h3><span class="muted">GitHub repositories, skills.sh registry, local app skills and ZIP uploads.</span><button type="button" class="btn btn-small btn-primary" data-action="skill-repo-new">Add repository</button></div>',
    state.repoError ? `  <div class="banner banner-error">${escapeHtml(state.repoError)}</div>` : "",
    `  <div class="backup-list">${repoRows}</div>`,
    discoveredHtml,
    '  <form data-form="skill-registry-search" class="prompt-filter">',
    `    <label>Search skills.sh<input name="query" value="${escapeHtml(state.registryQuery || "")}" placeholder="e.g. react, testing" /></label>`,
    '    <button type="submit" class="btn">Search registry</button>',
    '    <button type="button" class="btn" data-action="skill-local-scan">Scan local skills</button>',
    '    <button type="button" class="btn" data-action="skill-zip-open">Install ZIP</button>',
    "  </form>",
    state.registryError ? `  <div class="banner banner-error">${escapeHtml(state.registryError)}</div>` : "",
    registryRows ? `<div class="backup-list">${registryRows}</div>` : "",
    state.localError ? `  <div class="banner banner-error">${escapeHtml(state.localError)}</div>` : "",
    localHtml,
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderBackups(state) {
  const backups = Array.isArray(state.backups) ? state.backups : [];
  const rows = backups.length
    ? backups
        .map((backup) => {
          const confirm = state.confirmBackupRestoreId === backup.id;
          const busy = state.busy[`backup:${backup.id}`] ? " disabled" : "";
          return [
            `<div class="backup-row" data-backup-id="${escapeHtml(backup.id)}">`,
            `  <div class="backup-info"><strong>${escapeHtml(backup.skill_name || backup.id)}</strong> ${chip(backup.app_id || "", "chip-muted")}${backup.exists === false ? " " + chip("missing", "chip-muted") : ""}<span class="muted">${escapeHtml(backup.path || "")}</span></div>`,
            `  <div class="provider-actions"><button type="button" class="btn btn-small" data-action="skill-backup-restore" data-backup-id="${escapeHtml(backup.id)}"${busy}>${confirm ? "Confirm restore" : "Restore"}</button></div>`,
            "</div>",
          ].join("\n");
        })
        .join("\n")
    : '<p class="muted">No skill backups yet.</p>';
  return [
    '<section class="settings-section" data-role="skills-backups">',
    '  <div class="prefs-head"><h3>Skill backups</h3><span class="muted">Backups created before replacing or uninstalling skill folders.</span></div>',
    `  <div class="backup-list">${rows}</div>`,
    "</section>",
  ].join("\n");
}

function renderRepoModal(state) {
  const form = state.repoForm;
  if (!form) return "";
  const isEdit = form.mode === "edit";
  return [
    '<div class="modal-backdrop" data-modal="skill-repo">',
    '  <div class="modal" role="dialog" aria-modal="true" aria-label="Skill repository editor">',
    `    <div class="modal-head"><h3>${isEdit ? "Edit repository" : "Add repository"}</h3><button type="button" class="btn btn-icon" data-action="skill-repo-cancel" aria-label="Close">×</button></div>`,
    form.error ? `    <div class="banner banner-error">${escapeHtml(form.error)}</div>` : "",
    '    <form data-form="skill-repo-editor" class="editor-form">',
    `      <label>Repository (owner/name or GitHub URL)<input name="repo" value="${escapeHtml(form.repo || "")}" placeholder="owner/repo" required /></label>`,
    '      <div class="form-grid">',
    `      <label>Branch<input name="branch" value="${escapeHtml(form.branch || "main")}" /></label>`,
    `      <label>Subpath (optional)<input name="subpath" value="${escapeHtml(form.subpath || "")}" placeholder="skills" /></label>`,
    "      </div>",
    `      <label class="pref-row"><input type="checkbox" name="enabled"${form.enabled !== false ? " checked" : ""} /><span><strong>Enabled</strong></span></label>`,
    '      <div class="provider-actions"><button type="submit" class="btn btn-primary">Save repository</button><button type="button" class="btn" data-action="skill-repo-cancel">Cancel</button></div>',
    "    </form>",
    "  </div>",
    "</div>",
  ].join("\n");
}

function renderZipModal(state) {
  if (!state.zipOpen) return "";
  return [
    '<div class="modal-backdrop" data-modal="skill-zip">',
    '  <div class="modal" role="dialog" aria-modal="true" aria-label="Install skill ZIP">',
    '    <div class="modal-head"><h3>Install skill ZIP</h3><button type="button" class="btn btn-icon" data-action="skill-zip-close" aria-label="Close">×</button></div>',
    state.zipError ? `    <div class="banner banner-error">${escapeHtml(state.zipError)}</div>` : "",
    '    <form data-form="skill-zip-install" class="editor-form">',
    `      <label>Filename<input name="filename" value="${escapeHtml(state.zipFileName || "")}" placeholder="skill.zip" /></label>`,
    '      <label>ZIP file<input type="file" name="zip_file" data-field="zip_file" accept=".zip,application/zip" /></label>',
    `      <label>ZIP base64<textarea name="zip_base64" rows="6" placeholder="Choose a file above or paste base64">${escapeHtml(state.zipBase64 || "")}</textarea></label>`,
    '      <div class="provider-actions"><button type="submit" class="btn btn-primary">Install ZIP</button><button type="button" class="btn" data-action="skill-zip-close">Cancel</button></div>',
    "    </form>",
    "  </div>",
    "</div>",
  ].join("\n");
}

function renderSkillsPage(state) {
  const s = state || makeSkillsState();
  const appOptions = ['<option value="">All apps</option>']
    .concat(
      (s.apps || []).map((app) => {
        const id = app.app_id || app.id;
        return `<option value="${escapeHtml(id)}"${id === s.appFilter ? " selected" : ""}>${escapeHtml(app.label || id)}</option>`;
      })
    )
    .join("");
  const header = [
    '<header class="page-header">',
    "  <div>",
    '    <span class="page-eyebrow">Extension</span>',
    "    <h2>Skills</h2>",
    "    <p>Unified skills library synced across apps, with repository and registry discovery.</p>",
    "  </div>",
    '  <span class="page-badge">M3</span>',
    "</header>",
    '<div class="provider-actions mcp-toolbar">',
    '  <button type="button" class="btn" data-action="skills-refresh">Refresh</button>',
    '  <button type="button" class="btn" data-action="skills-resync">Resync all</button>',
    '  <button type="button" class="btn" data-action="skills-check-updates">Check updates</button>',
    `  <button type="button" class="btn" data-action="skills-update-all">Update all${s.updateCount ? ` (${s.updateCount})` : ""}</button>`,
    "</div>",
    '<form data-form="skills-filter" class="prompt-filter">',
    `  <label>App filter<select name="app">${appOptions}</select></label>`,
    `  <label>Search<input name="query" value="${escapeHtml(s.query || "")}" placeholder="name or description" /></label>`,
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
    body = '<div class="page-empty"><p>Loading skills…</p></div>';
  } else {
    body = renderMatrix(s);
  }
  return [
    '<section class="skills-page" data-page="skills">',
    header,
    banners,
    renderSettings(s),
    body,
    renderDiscovery(s),
    renderBackups(s),
    renderRepoModal(s),
    renderZipModal(s),
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function arrayBufferToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunk = 0x8000;
  for (let index = 0; index < bytes.length; index += chunk) {
    binary += String.fromCharCode.apply(null, bytes.subarray(index, index + chunk));
  }
  return btoa(binary);
}

function createSkillsPage(options = {}) {
  const root = options.root || null;
  const client =
    options.client ||
    createDaemonClient(options.bridge || (typeof window !== "undefined" ? window.skillSwitch : null));
  const state = makeSkillsState();
  let active = false;
  let mounted = false;

  function render() {
    if (!root) return;
    root.innerHTML = renderSkillsPage(state);
  }

  async function load() {
    state.loading = true;
    state.error = "";
    if (!state.loaded) render();
    const [skillsRes, reposRes] = await Promise.all([
      client.listSkills(state.appFilter || null, state.query || ""),
      client.listSkillRepos(),
    ]);
    state.loading = false;
    if (!skillsRes || !skillsRes.ok) {
      state.error = friendlyError(skillsRes && skillsRes.error);
      state.loaded = false;
      render();
      return;
    }
    const data = skillsRes.data || {};
    state.skills = Array.isArray(data.skills) ? data.skills : [];
    state.apps = Array.isArray(data.apps) ? data.apps : [];
    state.settings = data.settings || state.settings;
    state.backups = Array.isArray(data.backups) ? data.backups : [];
    if (reposRes && reposRes.ok && reposRes.data) {
      state.repos = Array.isArray(reposRes.data.repos) ? reposRes.data.repos : [];
    }
    state.loaded = true;
    render();
  }

  async function updateBindings(skillId, appId, enabled) {
    if (isSessionError && false) return;
    const key = `skill:binding:${skillId}:${appId}`;
    state.busy[key] = true;
    render();
    const res = await client.updateSkillBinding(skillId, { [appId]: enabled });
    delete state.busy[key];
    if (!res || !res.ok) {
      state.error = friendlyError(res && res.error);
      render();
      return;
    }
    const sync = res.data && res.data.sync;
    state.notice = sync && sync.ok === false
      ? "Binding saved; some app syncs failed."
      : "Skill binding updated.";
    await load();
  }

  function openRepoEditor(repo) {
    const source = repo || {};
    state.repoForm = {
      mode: repo ? "edit" : "create",
      id: source.id || null,
      repo: source.repo || "",
      branch: source.branch || "main",
      subpath: source.subpath || "",
      enabled: source.enabled !== false,
      error: "",
    };
    render();
  }

  async function saveRepo(formEl) {
    if (!state.repoForm) return;
    const payload = {
      repo: readNamedValue(formEl, "repo").trim(),
      branch: readNamedValue(formEl, "branch").trim() || "main",
      subpath: readNamedValue(formEl, "subpath").trim(),
      enabled: readChecked(formEl, "enabled"),
    };
    if (!payload.repo) {
      state.repoForm.error = "Repository is required.";
      render();
      return;
    }
    const isEdit = state.repoForm.mode === "edit" && state.repoForm.id;
    const res = isEdit
      ? await client.updateSkillRepo(state.repoForm.id, payload)
      : await client.createSkillRepo(payload);
    if (!res || !res.ok) {
      state.repoForm.error = friendlyError(res && res.error);
      render();
      return;
    }
    state.repoForm = null;
    state.notice = isEdit ? "Repository updated." : "Repository added.";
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
    if (!action || action === "skill-toggle-binding") return;
    const skillId = datasetValue(btn, "skillId");
    const repoId = datasetValue(btn, "repoId");
    if (action !== "skill-uninstall") state.confirmUninstallId = null;
    if (action !== "skill-repo-delete") state.confirmRepoDeleteId = null;
    if (action !== "skill-backup-restore") state.confirmBackupRestoreId = null;
    switch (action) {
      case "skills-refresh":
        runAction(() => load());
        break;
      case "skills-resync":
        runAction(async () => {
          const res = await client.resyncSkills();
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          state.notice = res.data && res.data.ok ? "All app skill dirs resynced." : "Resync finished with errors.";
          await load();
        });
        break;
      case "skills-check-updates":
        runAction(async () => {
          const res = await client.checkSkillUpdates();
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          const updates = {};
          const list = res.data && Array.isArray(res.data.updates) ? res.data.updates : [];
          for (const item of list) updates[item.id] = item;
          state.updates = updates;
          state.updateCount = res.data && res.data.update_count ? res.data.update_count : 0;
          state.notice = state.updateCount
            ? `${state.updateCount} skill update(s) available.`
            : "All skills are up to date.";
          render();
        });
        break;
      case "skills-update-all":
        runAction(async () => {
          const res = await client.updateAllSkills();
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          const updated = res.data && Array.isArray(res.data.updated) ? res.data.updated.length : 0;
          state.notice = `Updated ${updated} skill(s).`;
          state.updateCount = 0;
          state.updates = {};
          await load();
        });
        break;
      case "skill-sync":
        runAction(async () => {
          const key = `skill:${skillId}:sync`;
          state.busy[key] = true;
          render();
          const res = await client.syncSkill(skillId);
          delete state.busy[key];
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          state.notice = res.data && res.data.ok ? "Skill synced." : "Skill sync finished with errors.";
          await load();
        });
        break;
      case "skill-update":
        runAction(async () => {
          const key = `skill:${skillId}:update`;
          state.busy[key] = true;
          render();
          const res = await client.updateSkill(skillId);
          delete state.busy[key];
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          state.notice = res.data && res.data.updated ? "Skill updated." : "Skill already up to date.";
          delete state.updates[skillId];
          await load();
        });
        break;
      case "skill-uninstall":
        if (state.confirmUninstallId === skillId) {
          state.confirmUninstallId = null;
          runAction(async () => {
            const key = `skill:${skillId}:uninstall`;
            state.busy[key] = true;
            render();
            const res = await client.uninstallSkill(skillId);
            delete state.busy[key];
            if (!res || !res.ok) {
              state.error = friendlyError(res && res.error);
              render();
              return;
            }
            state.notice = "Skill uninstalled (backup saved).";
            await load();
          });
        } else {
          state.confirmUninstallId = skillId;
          state.notice = "Click Confirm uninstall to remove this skill from all apps (a backup is kept).";
          render();
        }
        break;
      case "skill-repo-new":
        openRepoEditor(null);
        break;
      case "skill-repo-edit": {
        const repo = state.repos.find((item) => item.id === repoId);
        if (repo) openRepoEditor(repo);
        break;
      }
      case "skill-repo-cancel":
        state.repoForm = null;
        render();
        break;
      case "skill-repo-delete":
        if (state.confirmRepoDeleteId === repoId) {
          state.confirmRepoDeleteId = null;
          runAction(async () => {
            const res = await client.deleteSkillRepo(repoId);
            if (!res || !res.ok) {
              state.repoError = friendlyError(res && res.error);
              render();
              return;
            }
            state.notice = "Repository deleted.";
            await load();
          });
        } else {
          state.confirmRepoDeleteId = repoId;
          render();
        }
        break;
      case "skill-repo-discover":
        runAction(async () => {
          state.busy[`repo:${repoId}:discover`] = true;
          render();
          const res = await client.discoverSkillRepo(repoId);
          delete state.busy[`repo:${repoId}:discover`];
          if (!res || !res.ok) {
            state.repoError = friendlyError(res && res.error);
            render();
            return;
          }
          state.repoDiscovery = res.data;
          state.repoError = "";
          render();
        });
        break;
      case "skill-repo-install": {
        const path = datasetValue(btn, "path");
        runAction(async () => {
          const res = await client.installSkillRepoSkill(repoId, path || "");
          if (!res || !res.ok) {
            state.repoError = friendlyError(res && res.error);
            render();
            return;
          }
          state.notice = "Skill installed from repository.";
          await load();
        });
        break;
      }
      case "skill-repo-install-all":
        runAction(async () => {
          state.busy[`repo:${repoId}:install-all`] = true;
          render();
          const res = await client.installSkillRepoSkill(repoId);
          delete state.busy[`repo:${repoId}:install-all`];
          if (!res || !res.ok) {
            state.repoError = friendlyError(res && res.error);
            render();
            return;
          }
          const count = res.data && Array.isArray(res.data.created) ? res.data.created.length : 0;
          state.notice = `Installed ${count} skill(s) from repository.`;
          await load();
        });
        break;
      case "skill-local-scan":
        runAction(async () => {
          state.localError = "";
          const res = await client.scanLocalSkills();
          if (!res || !res.ok) {
            state.localError = friendlyError(res && res.error);
            render();
            return;
          }
          state.localDiscovery = res.data;
          render();
        });
        break;
      case "skill-local-import": {
        const appId = datasetValue(btn, "appId") || datasetValue(btn, "app");
        const dirName = datasetValue(btn, "dirName");
        if (!appId) break;
        runAction(async () => {
          const res = await client.importLocalSkills(appId, dirName ? [dirName] : undefined);
          if (!res || !res.ok) {
            state.localError = friendlyError(res && res.error);
            render();
            return;
          }
          const created = res.data && Array.isArray(res.data.created) ? res.data.created.length : 0;
          state.notice = `Imported ${created} local skill(s).`;
          const scanRes = await client.scanLocalSkills();
          if (scanRes && scanRes.ok) state.localDiscovery = scanRes.data;
          await load();
        });
        break;
      }
      case "skill-zip-open":
        state.zipOpen = true;
        state.zipError = "";
        render();
        break;
      case "skill-zip-close":
        state.zipOpen = false;
        state.zipError = "";
        render();
        break;
      case "skill-backup-restore":
        if (state.confirmBackupRestoreId === datasetValue(btn, "backupId")) {
          const backupId = datasetValue(btn, "backupId");
          state.confirmBackupRestoreId = null;
          runAction(async () => {
            const key = `backup:${backupId}`;
            state.busy[key] = true;
            render();
            const res = await client.restoreSkillBackup(backupId);
            delete state.busy[key];
            if (!res || !res.ok) {
              state.error = friendlyError(res && res.error);
              render();
              return;
            }
            state.notice = "Skill backup restored.";
            await load();
          });
        } else {
          state.confirmBackupRestoreId = datasetValue(btn, "backupId");
          render();
        }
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
    if (formName === "skills-settings") {
      runAction(async () => {
        const payload = {
          master_location: readNamedValue(formEl, "master_location"),
          sync_method: readNamedValue(formEl, "sync_method"),
        };
        const res = await client.updateSkillSyncSettings(payload);
        if (!res || !res.ok) {
          state.error = friendlyError(res && res.error);
          render();
          return;
        }
        state.notice = "Skill sync settings saved. Run Resync all to move existing links.";
        await load();
      });
      return;
    }
    if (formName === "skills-filter") {
      state.appFilter = readNamedValue(formEl, "app");
      state.query = readNamedValue(formEl, "query").trim();
      runAction(() => load());
      return;
    }
    if (formName === "skill-repo-editor") {
      runAction(() => saveRepo(formEl));
      return;
    }
    if (formName === "skill-zip-install") {
      const base64 = readNamedValue(formEl, "zip_base64").trim();
      const filename = readNamedValue(formEl, "filename").trim();
      if (!base64) {
        state.zipError = "Choose a ZIP file or paste base64 data.";
        render();
        return;
      }
      runAction(async () => {
        state.zipError = "";
        const res = await client.installSkill({ zip_base64: base64, filename: filename || undefined });
        if (!res || !res.ok) {
          state.zipError = friendlyError(res && res.error);
          render();
          return;
        }
        const count = res.data && res.data.count ? res.data.count : 0;
        state.zipOpen = false;
        state.zipBase64 = "";
        state.zipFileName = "";
        state.notice = `Installed ${count} skill(s) from ZIP.`;
        await load();
      });
      return;
    }
    if (formName === "skill-registry-search") {
      state.registryQuery = readNamedValue(formEl, "query").trim();
      runAction(async () => {
        state.registryError = "";
        const res = await client.searchSkillsRegistry(state.registryQuery);
        if (!res || !res.ok) {
          state.registryResults = [];
          state.registryError = friendlyError(res && res.error);
          render();
          return;
        }
        state.registryResults = res.data && Array.isArray(res.data.results) ? res.data.results : [];
        render();
      });
    }
  }

  function handleChange(event) {
    if (!active) return;
    const target = event && event.target;
    if (!target) return;
    const action = datasetValue(target, "action");
    if (action === "skill-toggle-binding") {
      const skillId = datasetValue(target, "skillId");
      const appId = datasetValue(target, "appId") || datasetValue(target, "app");
      const enabled = typeof target.checked === "boolean" ? target.checked : false;
      if (!skillId || !appId) return;
      runAction(() => updateBindings(skillId, appId, enabled));
      return;
    }
    if (datasetValue(target, "field") === "zip_file") {
      const files = target.files;
      const file = files && files[0];
      if (!file) return;
      runAction(async () => {
        if (file.name) state.zipFileName = file.name;
        if (typeof file.arrayBuffer === "function") {
          const buffer = await file.arrayBuffer();
          state.zipBase64 = arrayBufferToBase64(buffer);
        }
        render();
      });
    }
  }

  function show() {
    active = true;
    if (!mounted && root && typeof root.addEventListener === "function") {
      root.addEventListener("click", handleClick);
      root.addEventListener("submit", handleSubmit);
      root.addEventListener("change", handleChange);
      mounted = true;
    }
    if (!state.loaded) return load();
    render();
    return null;
  }

  function hide() {
    active = false;
  }

  return { show, hide, handleClick, handleSubmit, handleChange };
}

module.exports = {
  createSkillsPage,
  makeSkillsState,
  renderSkillsPage,
};
