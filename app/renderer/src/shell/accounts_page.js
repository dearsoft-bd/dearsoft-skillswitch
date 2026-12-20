"use strict";

// Accounts page (M4f): opt-in OAuth account manager UI. Explicit risk consent
// + feature enablement, OAuth login start/poll (authorize URL + pasted code or
// redirect URL), account list with default/edit/refresh/remove, and per-card
// bindings. Tokens never appear in this UI; only non-secret metadata is shown.

const { escapeHtml } = require("./sidebar");
const { createDaemonClient } = require("./api");
const { friendlyError } = require("./app_page");

function makeAccountsState() {
  return {
    loaded: false,
    loading: false,
    error: "",
    notice: "",
    settings: {
      enabled: false,
      consent: false,
      risk_notice: "",
      types: [],
    },
    types: [],
    riskNotice: "",
    accounts: [],
    filterType: "",
    login: null,
    editor: null,
    bindingsOpenId: null,
    bindings: {},
    confirmDeleteId: null,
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

function extractOAuthCode(raw) {
  const text = String(raw == null ? "" : raw).trim();
  if (!text) return "";
  if (text.indexOf("code=") !== -1) {
    const match = text.match(/(?:^|[?&#])code=([^&#\s]+)/);
    if (match) {
      try {
        return decodeURIComponent(match[1]);
      } catch (error) {
        return match[1];
      }
    }
  }
  return text;
}

function formatTimestamp(value) {
  const number = Number(value);
  if (!number || !Number.isFinite(number)) return "—";
  try {
    const date = new Date(number * 1000);
    const pad = (part) => String(part).padStart(2, "0");
    return `${date.getUTCFullYear()}-${pad(date.getUTCMonth() + 1)}-${pad(date.getUTCDate())} ${pad(date.getUTCHours())}:${pad(date.getUTCMinutes())} UTC`;
  } catch (error) {
    return "—";
  }
}

function accountTypeLabel(state, typeId) {
  const types = Array.isArray(state.types) ? state.types : [];
  const found = types.find((item) => item.id === typeId);
  return found ? found.label || typeId : typeId || "";
}

function renderSettingsSection(state) {
  const settings = state.settings || {};
  const enabled = Boolean(settings.enabled);
  const consent = Boolean(settings.consent);
  const notice = state.riskNotice || settings.risk_notice || "";
  const enableDisabled = !consent || enabled ? " disabled" : "";
  const disableDisabled = enabled ? "" : " disabled";
  return [
    '<section class="settings-section account-settings" data-role="accounts-settings">',
    '  <div class="prefs-head"><h3>Opt-in OAuth accounts</h3><div class="provider-actions">',
    `    ${chip(consent ? "Consent given" : "Consent required", consent ? "chip-active" : "chip-muted")}`,
    `    ${chip(enabled ? "Enabled" : "Disabled", enabled ? "chip-active" : "chip-muted")}`,
    "  </div></div>",
    `  <p class="muted account-risk-notice">${escapeHtml(notice)}</p>`,
    '  <form data-form="accounts-consent" class="account-consent-form">',
    `    <label class="checkbox-row"><input type="checkbox" name="consent"${consent ? " checked" : ""} /> I have read the risk notice and consent to OAuth account proxying on this device.</label>`,
    '    <button type="submit" class="btn btn-small">Save consent</button>',
    "  </form>",
    '  <div class="provider-actions">',
    `    <button type="button" class="btn btn-primary btn-small" data-action="accounts-enable"${enableDisabled}>Enable accounts</button>`,
    `    <button type="button" class="btn btn-small" data-action="accounts-disable"${disableDisabled}>Disable accounts</button>`,
    "  </div>",
    !consent
      ? '  <p class="muted account-hint">Grant risk consent first, then enable accounts. Both steps are required before any login.</p>'
      : '  <p class="muted account-hint">Accounts stay disabled until you enable them. Token bundles are stored only in the local vault.</p>',
    "</section>",
  ].join("\n");
}

function renderLoginPanel(state) {
  const settings = state.settings || {};
  if (!settings.enabled || !settings.consent) return "";
  const types = Array.isArray(state.types) ? state.types : [];
  const login = state.login;
  const typeOptions = types
    .map(
      (item) =>
        `<option value="${escapeHtml(item.id)}"${item.id === (settings.defaultType || "") ? " selected" : ""}>${escapeHtml(item.label || item.id)}</option>`
    )
    .join("");
  const startForm = [
    '<form data-form="accounts-login-start" class="account-login-form">',
    `  <label>Account type<select name="type">${typeOptions}</select></label>`,
    '  <label>Label (optional)<input name="label" placeholder="e.g. Work Copilot" /></label>',
    `  <button type="submit" class="btn btn-primary btn-small">${login ? "Restart login" : "Start login"}</button>`,
    "</form>",
  ].join("\n");
  let loginPanel = "";
  if (login) {
    const label = accountTypeLabel(state, login.type);
    loginPanel = [
      '<div class="account-login-panel" data-role="login-panel">',
      `  <div class="account-login-head">${chip(label || login.type, "chip-active")}<span class="muted">Finish sign-in in your browser, then paste the authorization code or the full redirect URL.</span></div>`,
      login.authorizeUrl
        ? `  <div class="account-login-url"><a class="btn btn-small" href="${escapeHtml(login.authorizeUrl)}" target="_blank" rel="noopener noreferrer">Open authorize page</a><code>${escapeHtml(login.authorizeUrl)}</code></div>`
        : "",
      login.redirectUri
        ? `  <div class="muted account-login-redirect">Redirect URI: <code>${escapeHtml(login.redirectUri)}</code></div>`
        : "",
      login.error ? `  <div class="banner banner-error">${escapeHtml(login.error)}</div>` : "",
      '  <form data-form="accounts-login-poll" class="account-login-poll-form">',
      `    <label>Authorization code or redirect URL<input name="code" value="${escapeHtml(login.code || "")}" placeholder="code=... or full redirect URL" /></label>`,
      '    <div class="provider-actions">',
      '      <button type="submit" class="btn btn-primary btn-small">Complete login</button>',
      '      <button type="button" class="btn btn-small" data-action="accounts-login-cancel">Cancel</button>',
      "    </div>",
      "  </form>",
      "</div>",
    ]
      .filter(Boolean)
      .join("\n");
  }
  return [
    '<section class="settings-section account-login-section" data-role="accounts-login">',
    '  <div class="prefs-head"><h3>Connect an account</h3><span class="muted">OAuth authorization code + PKCE</span></div>',
    startForm,
    loginPanel,
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderAccountEditor(state, account) {
  const editor = state.editor;
  if (!editor || editor.id !== account.id) return "";
  return [
    `  <div class="account-editor" data-role="account-editor" data-account-id="${escapeHtml(account.id)}">`,
    editor.error ? `    <div class="banner banner-error">${escapeHtml(editor.error)}</div>` : "",
    '    <form data-form="accounts-edit" class="account-edit-form">',
    `      <label>Label<input name="label" value="${escapeHtml(editor.label || "")}" maxlength="120" /></label>`,
    `      <label class="checkbox-row"><input type="checkbox" name="auto_query"${editor.autoQuery ? " checked" : ""} /> Auto-query usage/quota for this account</label>`,
    '      <div class="provider-actions">',
    '        <button type="submit" class="btn btn-primary btn-small">Save account</button>',
    '        <button type="button" class="btn btn-small" data-action="accounts-edit-cancel">Cancel</button>',
    "      </div>",
    "    </form>",
    "  </div>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderBindingsPanel(state, account) {
  if (state.bindingsOpenId !== account.id) return "";
  const entry = state.bindings[account.id] || { cards: null, cardId: "", error: "" };
  let list;
  if (entry.error) {
    list = `    <div class="banner banner-error">${escapeHtml(entry.error)}</div>`;
  }
  if (entry.cards == null) {
    list = (list ? list + "\n" : "") + '    <div class="muted">Loading bindings…</div>';
  } else if (!entry.cards.length) {
    list = (list ? list + "\n" : "") + '    <div class="muted">Not bound to any provider card yet.</div>';
  } else {
    const rows = entry.cards
      .map(
        (cardId) =>
          `<div class="account-binding-row"><code>${escapeHtml(cardId)}</code><button type="button" class="btn btn-small" data-action="accounts-unbind" data-account-id="${escapeHtml(account.id)}" data-card-id="${escapeHtml(cardId)}">Unbind</button></div>`
      )
      .join("\n");
    list = (list ? list + "\n" : "") + rows;
  }
  return [
    `  <div class="account-bindings" data-role="account-bindings" data-account-id="${escapeHtml(account.id)}">`,
    `    <h4>Provider card bindings</h4>`,
    list,
    `    <form data-form="accounts-bind" data-account-id="${escapeHtml(account.id)}" class="account-bind-form">`,
    `      <label>Card ID<input name="card_id" value="${escapeHtml(entry.cardId || "")}" placeholder="provider card id" /></label>`,
    '      <button type="submit" class="btn btn-small">Bind card</button>',
    "    </form>",
    "  </div>",
  ].join("\n");
}

function renderAccountRow(state, account) {
  const label = account.label || accountTypeLabel(state, account.account_type);
  const metadata = account.metadata && typeof account.metadata === "object" ? account.metadata : {};
  const identity = metadata.email || metadata.login || metadata.username || metadata.name || "";
  const confirming = state.confirmDeleteId === account.id;
  const bindingsOpen = state.bindingsOpenId === account.id;
  const statusClass = account.status === "active" ? "chip-active" : "chip-warn";
  const actions = [
    !account.is_default
      ? `<button type="button" class="btn btn-small" data-action="accounts-default" data-account-id="${escapeHtml(account.id)}">Set default</button>`
      : "",
    `<button type="button" class="btn btn-small" data-action="accounts-edit" data-account-id="${escapeHtml(account.id)}">Edit</button>`,
    `<button type="button" class="btn btn-small" data-action="accounts-refresh" data-account-id="${escapeHtml(account.id)}">Refresh token</button>`,
    `<button type="button" class="btn btn-small" data-action="accounts-bindings-toggle" data-account-id="${escapeHtml(account.id)}">${bindingsOpen ? "Hide bindings" : "Bindings"}</button>`,
    `<button type="button" class="btn btn-small btn-danger" data-action="accounts-remove" data-account-id="${escapeHtml(account.id)}">${confirming ? "Confirm remove" : "Remove"}</button>`,
  ]
    .filter(Boolean)
    .join("");
  return [
    `<div class="account-row" data-account-id="${escapeHtml(account.id)}">`,
    '  <div class="account-main">',
    '    <div class="account-head">',
    `      <strong>${escapeHtml(label)}</strong>`,
    `      ${chip(accountTypeLabel(state, account.account_type))}`,
    `      ${account.is_default ? chip("Default", "chip-active") : ""}`,
    `      ${chip(account.status || "active", statusClass)}`,
    `      ${account.has_refresh_token ? chip("Refresh token", "chip-muted") : ""}`,
    "    </div>",
    `    <div class="muted account-meta"><code>${escapeHtml(account.id)}</code>${identity ? ` · ${escapeHtml(identity)}` : ""}${account.auto_query ? " · auto-query on" : " · auto-query off"}</div>`,
    `    <div class="muted account-meta">Expires: ${escapeHtml(formatTimestamp(account.expires_at))}</div>`,
    "  </div>",
    `  <div class="provider-actions account-actions">${actions}</div>`,
    renderAccountEditor(state, account),
    renderBindingsPanel(state, account),
    "</div>",
  ]
    .filter(Boolean)
    .join("\n");
}

function renderAccountsList(state) {
  const settings = state.settings || {};
  if (!settings.enabled) return "";
  const types = Array.isArray(state.types) ? state.types : [];
  const accounts = Array.isArray(state.accounts) ? state.accounts : [];
  const typeOptions = ['<option value="">All types</option>']
    .concat(
      types.map(
        (item) =>
          `<option value="${escapeHtml(item.id)}"${item.id === state.filterType ? " selected" : ""}>${escapeHtml(item.label || item.id)}</option>`
      )
    )
    .join("");
  const rows = accounts.length
    ? accounts.map((account) => renderAccountRow(state, account)).join("\n")
    : '<div class="page-empty"><p>No accounts connected yet. Start a login above to add one.</p></div>';
  return [
    '<section class="settings-section account-list-section" data-role="accounts-list">',
    `  <div class="prefs-head"><h3>Connected accounts</h3><span class="muted">${accounts.length} account(s)</span></div>`,
    '  <form data-form="accounts-filter" class="account-filter-form">',
    `    <label>Filter by type<select name="type">${typeOptions}</select></label>`,
    '    <button type="submit" class="btn btn-small">Apply</button>',
    "  </form>",
    `  <div class="account-list">${rows}</div>`,
    "</section>",
  ].join("\n");
}

function renderAccountsPage(state) {
  const s = state || makeAccountsState();
  const header = [
    '<header class="page-header">',
    "  <div>",
    '    <span class="page-eyebrow">Accounts</span>',
    "    <h2>OAuth Accounts</h2>",
    "    <p>Opt-in multi-account management: explicit risk consent, feature flag, vault-only token bundles, default switching, refresh and card bindings.</p>",
    "  </div>",
    '  <span class="page-badge">M4</span>',
    "</header>",
  ].join("\n");
  const banners = [
    s.error ? `<div class="banner banner-error">${escapeHtml(s.error)}</div>` : "",
    s.notice ? `<div class="banner banner-info">${escapeHtml(s.notice)}</div>` : "",
  ]
    .filter(Boolean)
    .join("\n");
  let body;
  if (!s.loaded && s.loading) {
    body = '<div class="page-empty"><p>Loading accounts…</p></div>';
  } else {
    body = [renderSettingsSection(s), renderLoginPanel(s), renderAccountsList(s)]
      .filter(Boolean)
      .join("\n");
  }
  return [
    '<section class="accounts-page" data-page="accounts">',
    header,
    banners,
    body,
    "</section>",
  ]
    .filter(Boolean)
    .join("\n");
}

function createAccountsPage(options = {}) {
  const root = options.root || null;
  const client =
    options.client ||
    createDaemonClient(options.bridge || (typeof window !== "undefined" ? window.skillSwitch : null));
  const state = makeAccountsState();
  let active = false;
  let mounted = false;

  function render() {
    if (!root) return;
    root.innerHTML = renderAccountsPage(state);
  }

  async function runAction(task) {
    try {
      await task();
    } catch (error) {
      state.error = friendlyError(error && error.message ? error.message : "unexpected_error");
      render();
    }
  }

  function applyAccountSettings(data) {
    const current = state.settings || {};
    const next = {
      enabled: data && data.enabled != null ? Boolean(data.enabled) : Boolean(current.enabled),
      consent: data && data.consent != null ? Boolean(data.consent) : Boolean(current.consent),
      risk_notice: (data && data.risk_notice) || state.riskNotice || current.risk_notice || "",
      types: (data && Array.isArray(data.types) && data.types.length ? data.types : current.types) || [],
    };
    state.settings = next;
    if (data && data.risk_notice) state.riskNotice = data.risk_notice;
    if (data && Array.isArray(data.types) && data.types.length) state.types = data.types;
  }

  async function loadAccounts() {
    const res = await client.listAccounts(state.filterType || undefined);
    if (!res || !res.ok) {
      state.error = friendlyError(res && res.error);
      render();
      return;
    }
    const data = res.data || {};
    state.accounts = Array.isArray(data.accounts) ? data.accounts : [];
    if (data.settings) applyAccountSettings(data.settings);
    render();
  }

  async function load() {
    state.loading = true;
    state.error = "";
    if (!state.loaded) render();
    const results = await Promise.all([client.getAccountSettings(), client.listAccountTypes()]);
    state.loading = false;
    for (const res of results) {
      if (!res || !res.ok) {
        state.error = friendlyError(res && res.error);
        state.loaded = false;
        render();
        return;
      }
    }
    const settingsData = results[0].data || {};
    const typesData = results[1].data || {};
    state.settings = {
      enabled: Boolean(settingsData.enabled),
      consent: Boolean(settingsData.consent),
      risk_notice: settingsData.risk_notice || "",
      types: Array.isArray(settingsData.types) ? settingsData.types : [],
    };
    state.types = Array.isArray(typesData.types) ? typesData.types : [];
    state.riskNotice = typesData.risk_notice || settingsData.risk_notice || "";
    if (state.settings.enabled) {
      const accountsRes = await client.listAccounts(state.filterType || undefined);
      if (!accountsRes || !accountsRes.ok) {
        state.error = friendlyError(accountsRes && accountsRes.error);
        state.loaded = false;
        render();
        return;
      }
      const data = accountsRes.data || {};
      state.accounts = Array.isArray(data.accounts) ? data.accounts : [];
      if (data.settings) applyAccountSettings(data.settings);
    } else {
      state.accounts = [];
    }
    state.loaded = true;
    render();
  }

  async function loadBindings(accountId) {
    const res = await client.accountBindings(accountId);
    const entry = state.bindings[accountId] || { cards: null, cardId: "", error: "" };
    if (!res || !res.ok) {
      entry.error = friendlyError(res && res.error);
      entry.cards = Array.isArray(entry.cards) ? entry.cards : [];
      state.bindings[accountId] = entry;
      render();
      return;
    }
    const data = res.data || {};
    entry.cards = Array.isArray(data.bindings) ? data.bindings : [];
    entry.error = "";
    state.bindings[accountId] = entry;
    render();
  }

  function accountById(accountId) {
    return (state.accounts || []).find((item) => item.id === accountId) || null;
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
    if (action !== "accounts-remove") state.confirmDeleteId = null;
    const accountId = datasetValue(btn, "accountId");
    switch (action) {
      case "accounts-enable":
        runAction(async () => {
          const res = await client.updateAccountSettings({ enabled: true });
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          applyAccountSettings(res.data || {});
          state.notice = "Accounts enabled.";
          await loadAccounts();
        });
        break;
      case "accounts-disable":
        runAction(async () => {
          const res = await client.updateAccountSettings({ enabled: false });
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          applyAccountSettings(res.data || {});
          state.accounts = [];
          state.login = null;
          state.editor = null;
          state.bindingsOpenId = null;
          state.notice = "Accounts disabled.";
          render();
        });
        break;
      case "accounts-login-cancel":
        state.login = null;
        state.notice = "";
        render();
        break;
      case "accounts-edit": {
        const account = accountById(accountId);
        if (!account) break;
        state.editor = {
          id: account.id,
          label: account.label || "",
          autoQuery: Boolean(account.auto_query),
          error: "",
        };
        state.bindingsOpenId = null;
        render();
        break;
      }
      case "accounts-edit-cancel":
        state.editor = null;
        render();
        break;
      case "accounts-default":
        runAction(async () => {
          const res = await client.setDefaultAccount(accountId);
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          state.notice = "Default account updated.";
          await loadAccounts();
        });
        break;
      case "accounts-refresh":
        runAction(async () => {
          const res = await client.refreshAccount(accountId);
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            await loadAccounts();
            return;
          }
          state.notice = "Token refreshed.";
          await loadAccounts();
        });
        break;
      case "accounts-bindings-toggle":
        if (state.bindingsOpenId === accountId) {
          state.bindingsOpenId = null;
          render();
          break;
        }
        state.bindingsOpenId = accountId;
        if (!state.bindings[accountId]) {
          state.bindings[accountId] = { cards: null, cardId: "", error: "" };
        }
        render();
        runAction(() => loadBindings(accountId));
        break;
      case "accounts-unbind": {
        const cardId = datasetValue(btn, "cardId");
        runAction(async () => {
          const res = await client.unbindAccountCard(accountId, cardId);
          const entry = state.bindings[accountId] || { cards: [], cardId: "", error: "" };
          if (!res || !res.ok) {
            entry.error = friendlyError(res && res.error);
            state.bindings[accountId] = entry;
            render();
            return;
          }
          state.notice = "Card unbound.";
          await loadBindings(accountId);
        });
        break;
      }
      case "accounts-remove": {
        if (state.confirmDeleteId !== accountId) {
          state.confirmDeleteId = accountId;
          state.notice = "Click Confirm remove to delete this account.";
          render();
          break;
        }
        state.confirmDeleteId = null;
        runAction(async () => {
          const res = await client.deleteAccount(accountId);
          if (!res || !res.ok) {
            state.error = friendlyError(res && res.error);
            render();
            return;
          }
          if (state.bindingsOpenId === accountId) state.bindingsOpenId = null;
          delete state.bindings[accountId];
          if (state.editor && state.editor.id === accountId) state.editor = null;
          state.notice = "Account removed.";
          await loadAccounts();
        });
        break;
      }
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

    if (formName === "accounts-consent") {
      const consent = readChecked(formEl, "consent");
      runAction(async () => {
        const res = await client.updateAccountSettings({ consent });
        if (!res || !res.ok) {
          state.error = friendlyError(res && res.error);
          render();
          return;
        }
        applyAccountSettings(res.data || {});
        if (consent) {
          state.notice = "Risk consent saved. Enable accounts to connect one.";
          if (state.settings.enabled) {
            await loadAccounts();
          } else {
            render();
          }
        } else {
          state.accounts = [];
          state.login = null;
          state.editor = null;
          state.bindingsOpenId = null;
          state.notice = "Risk consent revoked. Accounts feature disabled.";
          render();
        }
      });
      return;
    }

    if (formName === "accounts-login-start") {
      const type = readNamedValue(formEl, "type");
      const label = readNamedValue(formEl, "label").trim();
      if (!type) {
        state.error = "Choose an account type.";
        render();
        return;
      }
      state.error = "";
      runAction(async () => {
        const res = await client.startAccountLogin(type, label || undefined);
        if (!res || !res.ok) {
          state.error = friendlyError(res && res.error);
          render();
          return;
        }
        const data = res.data || {};
        state.login = {
          type: data.type || type,
          label,
          state: data.state || data.login_id || "",
          authorizeUrl: data.authorize_url || "",
          redirectUri: data.redirect_uri || "",
          expiresAt: data.expires_at || 0,
          riskNotice: data.risk_notice || "",
          code: "",
          error: "",
        };
        state.notice = "Login started. Open the authorize URL and paste the code or redirect URL below.";
        render();
      });
      return;
    }

    if (formName === "accounts-login-poll") {
      const login = state.login;
      if (!login) return;
      const raw = readNamedValue(formEl, "code");
      const code = extractOAuthCode(raw);
      if (!code) {
        login.code = raw;
        login.error = "Authorization code is required.";
        render();
        return;
      }
      login.code = raw;
      login.error = "";
      runAction(async () => {
        const res = await client.pollAccountLogin(login.type, { state: login.state, code });
        if (!res || !res.ok) {
          login.error = friendlyError(res && res.error);
          render();
          return;
        }
        const account = res.data && res.data.account;
        state.login = null;
        state.notice =
          account && account.label
            ? `Account connected: ${account.label}`
            : "Account connected.";
        await loadAccounts();
      });
      return;
    }

    if (formName === "accounts-filter") {
      state.filterType = readNamedValue(formEl, "type");
      if (!state.settings.enabled) return;
      runAction(() => loadAccounts());
      return;
    }

    if (formName === "accounts-edit") {
      const editor = state.editor;
      if (!editor) return;
      const payload = {
        label: readNamedValue(formEl, "label").trim(),
        auto_query: readChecked(formEl, "auto_query"),
      };
      editor.error = "";
      runAction(async () => {
        const res = await client.updateAccount(editor.id, payload);
        if (!res || !res.ok) {
          editor.error = friendlyError(res && res.error);
          render();
          return;
        }
        state.editor = null;
        state.notice = "Account updated.";
        await loadAccounts();
      });
      return;
    }

    if (formName === "accounts-bind") {
      const accountId = datasetValue(formEl, "accountId") || state.bindingsOpenId;
      if (!accountId) return;
      const cardId = readNamedValue(formEl, "card_id").trim();
      const entry = state.bindings[accountId] || { cards: [], cardId: "", error: "" };
      state.bindings[accountId] = entry;
      if (!cardId) {
        entry.error = "Card ID is required.";
        render();
        return;
      }
      entry.cardId = cardId;
      entry.error = "";
      runAction(async () => {
        const res = await client.bindAccountCard(accountId, cardId);
        if (!res || !res.ok) {
          entry.error = friendlyError(res && res.error);
          render();
          return;
        }
        entry.cardId = "";
        state.notice = "Card bound to account.";
        await loadBindings(accountId);
      });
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
  createAccountsPage,
  makeAccountsState,
  renderAccountsPage,
  extractOAuthCode,
};
