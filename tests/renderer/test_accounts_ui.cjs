"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const RENDERER_DIR = path.join(APP_DIR, "renderer");
const SRC_DIR = path.join(RENDERER_DIR, "src");

const { validateDaemonRequest } = require(path.join(APP_DIR, "engine", "daemon-bridge.cjs"));
const { createDaemonClient } = require(path.join(SRC_DIR, "shell", "api.js"));
const accountsPage = require(path.join(SRC_DIR, "shell", "accounts_page.js"));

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

const TYPES = [
  { id: "copilot", label: "GitHub Copilot" },
  { id: "codex", label: "ChatGPT / Codex" },
];

const ACCOUNTS = [
  {
    id: "acc-1",
    account_type: "copilot",
    label: "Work Copilot",
    is_default: true,
    status: "active",
    metadata: { login: "octo" },
    expires_at: 1700003600,
    has_refresh_token: true,
    auto_query: true,
  },
  {
    id: "acc-2",
    account_type: "codex",
    label: "Personal <b>",
    is_default: false,
    status: "expired",
    metadata: { email: "x@example.com" },
    expires_at: null,
    has_refresh_token: false,
    auto_query: false,
  },
];

test("daemon bridge allows accounts routes and slow OAuth timeouts", () => {
  const cases = [
    ["GET", "/api/accounts/settings", 10000],
    ["PUT", "/api/accounts/settings", 10000],
    ["GET", "/api/accounts/types", 10000],
    ["GET", "/api/accounts?type=copilot", 10000],
    ["PUT", "/api/accounts/acc-1", 10000],
    ["DELETE", "/api/accounts/acc-1", 10000],
    ["POST", "/api/accounts/copilot/login/start", 10000],
    ["POST", "/api/accounts/copilot/login/poll", 30000],
    ["POST", "/api/accounts/acc-1/default", 10000],
    ["POST", "/api/accounts/acc-1/refresh", 30000],
    ["POST", "/api/accounts/acc-1/remove", 10000],
    ["GET", "/api/accounts/acc-1/bindings", 10000],
    ["POST", "/api/accounts/acc-1/bind/card-1", 10000],
    ["DELETE", "/api/accounts/acc-1/bind/card-1", 10000],
  ];
  for (const [method, route, timeoutMs] of cases) {
    const res = validateDaemonRequest(method, route, method === "GET" || method === "DELETE" ? undefined : {});
    assert.equal(res.ok, true, `${method} ${route}: ${res.error}`);
    assert.equal(res.timeoutMs, timeoutMs, `${method} ${route}`);
  }
  assert.equal(validateDaemonRequest("GET", "/api/accountsevil").ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/accounts/../../etc").ok, false);
});

test("daemon client maps account methods to expected routes", async () => {
  const calls = [];
  const bridge = {
    daemonRequest: async (method, route, body) => {
      calls.push({ method, route, body });
      return { ok: true, data: {} };
    },
  };
  const client = createDaemonClient(bridge);
  await client.getAccountSettings();
  assert.deepEqual(calls.pop(), { method: "GET", route: "/api/accounts/settings", body: undefined });
  await client.updateAccountSettings({ consent: true });
  assert.deepEqual(calls.pop(), { method: "PUT", route: "/api/accounts/settings", body: { consent: true } });
  await client.listAccountTypes();
  assert.deepEqual(calls.pop(), { method: "GET", route: "/api/accounts/types", body: undefined });
  await client.listAccounts();
  assert.deepEqual(calls.pop(), { method: "GET", route: "/api/accounts", body: undefined });
  await client.listAccounts("copilot");
  assert.deepEqual(calls.pop(), { method: "GET", route: "/api/accounts?type=copilot", body: undefined });
  await client.getAccount("acc-1");
  assert.deepEqual(calls.pop(), { method: "GET", route: "/api/accounts/acc-1", body: undefined });
  await client.updateAccount("acc-1", { label: "New" });
  assert.deepEqual(calls.pop(), { method: "PUT", route: "/api/accounts/acc-1", body: { label: "New" } });
  await client.deleteAccount("acc-1");
  assert.deepEqual(calls.pop(), { method: "DELETE", route: "/api/accounts/acc-1", body: undefined });
  await client.startAccountLogin("copilot", "Work");
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/accounts/copilot/login/start", body: { label: "Work" } });
  await client.startAccountLogin("copilot");
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/accounts/copilot/login/start", body: {} });
  await client.pollAccountLogin("copilot", { state: "s", code: "c" });
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/accounts/copilot/login/poll", body: { state: "s", code: "c" } });
  await client.setDefaultAccount("acc-1");
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/accounts/acc-1/default", body: {} });
  await client.refreshAccount("acc-1");
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/accounts/acc-1/refresh", body: {} });
  await client.removeAccount("acc-1");
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/accounts/acc-1/remove", body: {} });
  await client.accountBindings("acc-1");
  assert.deepEqual(calls.pop(), { method: "GET", route: "/api/accounts/acc-1/bindings", body: undefined });
  await client.bindAccountCard("acc-1", "card:a");
  assert.deepEqual(calls.pop(), { method: "POST", route: "/api/accounts/acc-1/bind/card%3Aa", body: {} });
  await client.unbindAccountCard("acc-1", "card:a");
  assert.deepEqual(calls.pop(), { method: "DELETE", route: "/api/accounts/acc-1/bind/card%3Aa", body: undefined });
});

test("Accounts page renders settings, login panel, rows, editor and bindings", () => {
  const state = accountsPage.makeAccountsState();
  state.loaded = true;
  state.types = JSON.parse(JSON.stringify(TYPES));
  state.riskNotice = "Risk notice text";
  state.settings = { enabled: true, consent: true, risk_notice: "Risk notice text", types: TYPES };
  state.accounts = JSON.parse(JSON.stringify(ACCOUNTS));
  state.login = {
    type: "copilot",
    state: "st-1",
    authorizeUrl: "https://github.com/login/oauth/authorize?x=1&y=2",
    redirectUri: "http://127.0.0.1:8765/oauth/callback",
    code: "",
    error: "bad state",
  };
  state.editor = { id: "acc-1", label: "Work Copilot", autoQuery: true, error: "Label invalid" };
  state.bindingsOpenId = "acc-1";
  state.bindings = {
    "acc-1": { cards: ["card-a", "card-b"], cardId: "card-c", error: "" },
  };
  state.confirmDeleteId = "acc-2";

  const html = accountsPage.renderAccountsPage(state);
  assert.ok(html.includes('data-page="accounts"'));
  assert.ok(html.includes('data-role="accounts-settings"'));
  assert.ok(html.includes("Opt-in OAuth accounts"));
  assert.ok(html.includes("Consent given"));
  assert.ok(html.includes("Enabled"));
  assert.ok(html.includes("Risk notice text"));
  assert.ok(html.includes('data-form="accounts-consent"'));
  assert.ok(html.includes('name="consent" checked'));
  assert.ok(html.includes('data-action="accounts-enable" disabled'));
  assert.ok(html.includes('data-action="accounts-disable">Disable accounts'));
  assert.ok(html.includes('data-role="accounts-login"'));
  assert.ok(html.includes('data-form="accounts-login-start"'));
  assert.ok(html.includes('<option value="codex">ChatGPT / Codex</option>'));
  assert.ok(html.includes('data-role="login-panel"'));
  assert.ok(html.includes("Open authorize page"));
  assert.ok(html.includes("https://github.com/login/oauth/authorize?x=1&amp;y=2"));
  assert.ok(html.includes("http://127.0.0.1:8765/oauth/callback"));
  assert.ok(html.includes("bad state"));
  assert.ok(html.includes('data-form="accounts-login-poll"'));
  assert.ok(html.includes('data-action="accounts-login-cancel"'));
  assert.ok(html.includes('data-role="accounts-list"'));
  assert.ok(html.includes('data-form="accounts-filter"'));
  assert.ok(html.includes('data-account-id="acc-1"'));
  assert.ok(html.includes('data-account-id="acc-2"'));
  assert.ok(html.includes("Work Copilot"));
  assert.ok(html.includes("GitHub Copilot"));
  assert.ok(html.includes("octo"));
  assert.ok(html.includes("Default"));
  assert.ok(html.includes("Refresh token"));
  assert.ok(html.includes("2023-11-14"));
  assert.ok(html.includes("Personal &lt;b&gt;"));
  assert.ok(html.includes("x@example.com"));
  assert.ok(html.includes("auto-query off"));
  assert.ok(html.includes("expired"));
  assert.ok(html.includes('data-action="accounts-default" data-account-id="acc-2"'));
  assert.ok(html.includes('data-action="accounts-edit" data-account-id="acc-1"'));
  assert.ok(html.includes('data-action="accounts-refresh" data-account-id="acc-1"'));
  assert.ok(html.includes('data-action="accounts-bindings-toggle" data-account-id="acc-1"'));
  assert.ok(html.includes("Hide bindings"));
  assert.ok(html.includes("Confirm remove"));
  assert.ok(html.includes('data-role="account-editor" data-account-id="acc-1"'));
  assert.ok(html.includes('data-form="accounts-edit"'));
  assert.ok(html.includes("Label invalid"));
  assert.ok(html.includes('data-role="account-bindings" data-account-id="acc-1"'));
  assert.ok(html.includes("card-a"));
  assert.ok(html.includes("card-b"));
  assert.ok(html.includes('data-action="accounts-unbind" data-account-id="acc-1" data-card-id="card-a"'));
  assert.ok(html.includes('data-form="accounts-bind" data-account-id="acc-1"'));
  assert.ok(html.includes('value="card-c"'));

  const disabled = accountsPage.makeAccountsState();
  disabled.loaded = true;
  disabled.types = JSON.parse(JSON.stringify(TYPES));
  disabled.riskNotice = "Risk notice text";
  disabled.settings = { enabled: false, consent: false, risk_notice: "Risk notice text", types: TYPES };
  const disabledHtml = accountsPage.renderAccountsPage(disabled);
  assert.ok(disabledHtml.includes("Consent required"));
  assert.ok(disabledHtml.includes('data-action="accounts-enable" disabled'));
  assert.ok(disabledHtml.includes('data-action="accounts-disable" disabled'));
  assert.ok(disabledHtml.includes("Grant risk consent first"));
  assert.ok(!disabledHtml.includes('data-role="accounts-login"'));
  assert.ok(!disabledHtml.includes('data-role="accounts-list"'));
  assert.ok(!disabledHtml.includes('name="consent" checked'));
});

test("Accounts controller handles consent, login, accounts, bindings and removal", async () => {
  const calls = [];
  const stateSettings = { enabled: false, consent: false, risk_notice: "Risk notice", types: TYPES };
  let accounts = [];
  const bindingStore = {};
  let refreshFail = false;
  const clone = (value) => JSON.parse(JSON.stringify(value));
  const client = {
    getAccountSettings: async () => {
      calls.push({ name: "getAccountSettings", args: [] });
      return { ok: true, data: clone({ ...stateSettings, types: TYPES }) };
    },
    listAccountTypes: async () => {
      calls.push({ name: "listAccountTypes", args: [] });
      return { ok: true, data: { types: clone(TYPES), risk_notice: "Risk notice" } };
    },
    listAccounts: async (type) => {
      calls.push({ name: "listAccounts", args: [type] });
      const list = type ? accounts.filter((item) => item.account_type === type) : accounts;
      return { ok: true, data: { accounts: clone(list), settings: clone(stateSettings) } };
    },
    updateAccountSettings: async (payload) => {
      calls.push({ name: "updateAccountSettings", args: [payload] });
      if (payload.enabled === true && !stateSettings.consent) {
        return { ok: false, error: "consent_required" };
      }
      if (payload.consent != null) stateSettings.consent = Boolean(payload.consent);
      if (payload.enabled != null) stateSettings.enabled = Boolean(payload.enabled);
      if (!stateSettings.consent) stateSettings.enabled = false;
      return { ok: true, data: { ok: true, ...clone(stateSettings), types: TYPES } };
    },
    startAccountLogin: async (type, label) => {
      calls.push({ name: "startAccountLogin", args: [type, label] });
      if (!stateSettings.enabled) return { ok: false, error: "accounts_disabled" };
      return {
        ok: true,
        data: {
          ok: true,
          type,
          login_id: "state-1",
          state: "state-1",
          authorize_url: "https://github.com/login/oauth/authorize?state=state-1",
          redirect_uri: "http://127.0.0.1:8765/oauth/callback",
          expires_at: 1700000600,
          risk_notice: "Risk notice",
        },
      };
    },
    pollAccountLogin: async (type, payload) => {
      calls.push({ name: "pollAccountLogin", args: [type, payload] });
      if (payload.code !== "auth-code-123") return { ok: false, error: "token_exchange_failed" };
      const account = {
        id: "acc-9",
        account_type: type,
        label: "Work Copilot",
        is_default: true,
        status: "active",
        metadata: { login: "octo" },
        expires_at: 1700000900,
        has_refresh_token: true,
        auto_query: true,
      };
      accounts.push(account);
      return { ok: true, data: { ok: true, account: clone(account) } };
    },
    updateAccount: async (id, payload) => {
      calls.push({ name: "updateAccount", args: [id, payload] });
      const account = accounts.find((item) => item.id === id);
      Object.assign(account, payload);
      return { ok: true, data: { ok: true, account: clone(account) } };
    },
    setDefaultAccount: async (id) => {
      calls.push({ name: "setDefaultAccount", args: [id] });
      const target = accounts.find((item) => item.id === id);
      for (const item of accounts) {
        if (item.account_type === target.account_type) item.is_default = item.id === id;
      }
      return { ok: true, data: { ok: true, account: clone(target) } };
    },
    refreshAccount: async (id) => {
      calls.push({ name: "refreshAccount", args: [id] });
      if (refreshFail) return { ok: false, error: "no_refresh_token" };
      const account = accounts.find((item) => item.id === id);
      account.status = "active";
      return { ok: true, data: { ok: true, refreshed: true, account: clone(account) } };
    },
    deleteAccount: async (id) => {
      calls.push({ name: "deleteAccount", args: [id] });
      accounts = accounts.filter((item) => item.id !== id);
      return { ok: true, data: { ok: true, id } };
    },
    accountBindings: async (id) => {
      calls.push({ name: "accountBindings", args: [id] });
      return { ok: true, data: { account_id: id, bindings: clone(bindingStore[id] || []) } };
    },
    bindAccountCard: async (id, cardId) => {
      calls.push({ name: "bindAccountCard", args: [id, cardId] });
      const list = bindingStore[id] || (bindingStore[id] = []);
      if (!list.includes(cardId)) list.push(cardId);
      return { ok: true, data: { ok: true, account_id: id, card_id: cardId, bindings: [id] } };
    },
    unbindAccountCard: async (id, cardId) => {
      calls.push({ name: "unbindAccountCard", args: [id, cardId] });
      bindingStore[id] = (bindingStore[id] || []).filter((item) => item !== cardId);
      return { ok: true, data: { ok: true, account_id: id, card_id: cardId, bindings: [] } };
    },
  };
  const root = makeRoot();
  const page = accountsPage.createAccountsPage({ root, client });
  await page.show();
  await flush();
  assert.deepEqual(calls.map((call) => call.name), ["getAccountSettings", "listAccountTypes"]);
  assert.ok(root.innerHTML.includes("Grant risk consent first"));
  assert.ok(root.innerHTML.includes("Consent required"));

  root.handlers.submit({
    target: formWith({ form: "accounts-consent" }, { consent: true }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "updateAccountSettings").pop().args, [{ consent: true }]);
  assert.ok(root.innerHTML.includes("Risk consent saved. Enable accounts to connect one."));
  assert.ok(root.innerHTML.includes("Consent given"));

  clickAction(root, { action: "accounts-enable" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "updateAccountSettings").pop().args, [{ enabled: true }]);
  assert.deepEqual(calls.filter((call) => call.name === "listAccounts").pop().args, [undefined]);
  assert.ok(root.innerHTML.includes("Accounts enabled."));
  assert.ok(root.innerHTML.includes("No accounts connected yet"));
  assert.ok(root.innerHTML.includes('data-role="accounts-login"'));

  root.handlers.submit({
    target: formWith({ form: "accounts-login-start" }, { type: "copilot", label: "Work Copilot" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "startAccountLogin").pop().args, ["copilot", "Work Copilot"]);
  assert.ok(root.innerHTML.includes('data-role="login-panel"'));
  assert.ok(root.innerHTML.includes("state=state-1"));

  root.handlers.submit({
    target: formWith({ form: "accounts-login-poll" }, { code: "" }),
    preventDefault() {},
  });
  assert.equal(calls.filter((call) => call.name === "pollAccountLogin").length, 0);
  assert.ok(root.innerHTML.includes("Authorization code is required."));
  root.handlers.submit({
    target: formWith({ form: "accounts-login-poll" }, { code: "https://127.0.0.1:8765/oauth/callback?code=auth-code-123&state=state-1" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "pollAccountLogin").pop().args, [
    "copilot",
    { state: "state-1", code: "auth-code-123" },
  ]);
  assert.ok(!root.innerHTML.includes('data-role="login-panel"'));
  assert.ok(root.innerHTML.includes("Account connected: Work Copilot"));
  assert.ok(root.innerHTML.includes('data-account-id="acc-9"'));
  assert.ok(root.innerHTML.includes("octo"));

  clickAction(root, { action: "accounts-edit", accountId: "acc-9" });
  assert.ok(root.innerHTML.includes('data-role="account-editor"'));
  root.handlers.submit({
    target: formWith({ form: "accounts-edit" }, { label: "Renamed", auto_query: false }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "updateAccount").pop().args, [
    "acc-9",
    { label: "Renamed", auto_query: false },
  ]);
  assert.ok(root.innerHTML.includes("Renamed"));
  assert.ok(root.innerHTML.includes("auto-query off"));
  assert.ok(!root.innerHTML.includes('data-role="account-editor"'));

  accounts.push({
    id: "acc-10",
    account_type: "codex",
    label: "Second",
    is_default: false,
    status: "active",
    metadata: {},
    expires_at: null,
    has_refresh_token: false,
    auto_query: true,
  });
  root.handlers.submit({
    target: formWith({ form: "accounts-filter" }, { type: "codex" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "listAccounts").pop().args, ["codex"]);
  assert.ok(root.innerHTML.includes("Second"));
  assert.ok(!root.innerHTML.includes('data-account-id="acc-9"'));
  root.handlers.submit({
    target: formWith({ form: "accounts-filter" }, { type: "" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "listAccounts").pop().args, [undefined]);
  assert.ok(root.innerHTML.includes('data-account-id="acc-9"'));
  assert.ok(root.innerHTML.includes('data-account-id="acc-10"'));

  clickAction(root, { action: "accounts-default", accountId: "acc-10" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "setDefaultAccount").pop().args, ["acc-10"]);
  assert.ok(root.innerHTML.includes("Default account updated."));
  assert.equal(accounts.find((item) => item.id === "acc-10").is_default, true);

  clickAction(root, { action: "accounts-refresh", accountId: "acc-9" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "refreshAccount").pop().args, ["acc-9"]);
  assert.ok(root.innerHTML.includes("Token refreshed."));
  refreshFail = true;
  clickAction(root, { action: "accounts-refresh", accountId: "acc-10" });
  await flush();
  assert.ok(root.innerHTML.includes("banner-error"));
  refreshFail = false;

  clickAction(root, { action: "accounts-bindings-toggle", accountId: "acc-9" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "accountBindings").pop().args, ["acc-9"]);
  assert.ok(root.innerHTML.includes('data-role="account-bindings"'));
  assert.ok(root.innerHTML.includes("Not bound to any provider card yet."));
  const beforeBadBind = calls.filter((call) => call.name === "bindAccountCard").length;
  root.handlers.submit({
    target: formWith({ form: "accounts-bind", accountId: "acc-9" }, { card_id: "" }),
    preventDefault() {},
  });
  assert.equal(calls.filter((call) => call.name === "bindAccountCard").length, beforeBadBind);
  assert.ok(root.innerHTML.includes("Card ID is required."));
  root.handlers.submit({
    target: formWith({ form: "accounts-bind", accountId: "acc-9" }, { card_id: "card-2" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "bindAccountCard").pop().args, ["acc-9", "card-2"]);
  assert.ok(root.innerHTML.includes("Card bound to account."));
  assert.ok(root.innerHTML.includes("card-2"));
  clickAction(root, { action: "accounts-unbind", accountId: "acc-9", cardId: "card-2" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "unbindAccountCard").pop().args, ["acc-9", "card-2"]);
  assert.ok(root.innerHTML.includes("Card unbound."));
  assert.ok(root.innerHTML.includes("Not bound to any provider card yet."));
  clickAction(root, { action: "accounts-bindings-toggle", accountId: "acc-9" });
  assert.ok(!root.innerHTML.includes('data-role="account-bindings"'));

  clickAction(root, { action: "accounts-remove", accountId: "acc-10" });
  assert.ok(root.innerHTML.includes("Confirm remove"));
  assert.equal(calls.filter((call) => call.name === "deleteAccount").length, 0);
  clickAction(root, { action: "accounts-remove", accountId: "acc-10" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "deleteAccount").pop().args, ["acc-10"]);
  assert.ok(root.innerHTML.includes("Account removed."));
  assert.ok(!root.innerHTML.includes('data-account-id="acc-10"'));

  clickAction(root, { action: "accounts-disable" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "updateAccountSettings").pop().args, [{ enabled: false }]);
  assert.ok(root.innerHTML.includes("Accounts disabled."));
  assert.ok(!root.innerHTML.includes('data-role="accounts-list"'));
  assert.ok(!root.innerHTML.includes('data-role="accounts-login"'));
});

test("Accounts page shows load error and syntax checks pass", async () => {
  const root = makeRoot();
  const client = {
    getAccountSettings: async () => ({ ok: false, error: "missing_bearer" }),
    listAccountTypes: async () => ({ ok: true, data: { types: [], risk_notice: "" } }),
  };
  const page = accountsPage.createAccountsPage({ root, client });
  await page.show();
  await flush();
  assert.ok(root.innerHTML.includes("banner-error"));
  assert.ok(root.innerHTML.includes("missing bearer"));
  assert.equal(accountsPage.extractOAuthCode("code=abc%20def"), "abc def");
  assert.equal(accountsPage.extractOAuthCode("plain-code"), "plain-code");
  assert.equal(accountsPage.extractOAuthCode(""), "");

  for (const file of [
    path.join(SRC_DIR, "shell", "accounts_page.js"),
    path.join(SRC_DIR, "shell", "routes.js"),
    path.join(SRC_DIR, "shell", "api.js"),
    path.join(SRC_DIR, "shell", "app.js"),
    path.join(APP_DIR, "engine", "daemon-bridge.cjs"),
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
    console.log(`renderer accounts UI tests: ${passed} passed`);
  }
})();
