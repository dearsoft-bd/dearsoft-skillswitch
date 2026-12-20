"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const RENDERER_DIR = path.join(APP_DIR, "renderer");
const SRC_DIR = path.join(RENDERER_DIR, "src");

const { validateDaemonRequest } = require(path.join(APP_DIR, "engine", "daemon-bridge.cjs"));
const { createDaemonClient } = require(path.join(SRC_DIR, "shell", "api.js"));
const pluginsPage = require(path.join(SRC_DIR, "shell", "plugins_page.js"));

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

function flush(rounds) {
  let chain = Promise.resolve();
  const count = rounds || 14;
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

const CLI = [
  { app_id: "claude", label: "Claude Code", binary: "claude", installed: true, path: "/usr/bin/claude" },
  { app_id: "codex", label: "Codex", binary: "codex", installed: false, path: "" },
];

function makePlugin(id, extra) {
  return Object.assign(
    {
      id,
      name: id,
      version: "1.0.0",
      description: "Plugin description",
      enabled: true,
      status: "enabled",
      source: "marketplace",
      app_id: "claude",
    },
    extra || {}
  );
}

function makeApps() {
  return [
    {
      ok: true,
      app_id: "claude",
      label: "Claude Code",
      plugins: [makePlugin("hello", { name: "Hello Plugin", description: "Greets you" })],
      cli_installed: true,
      command: ["claude", "plugin", "list", "--json"],
    },
    {
      ok: false,
      app_id: "codex",
      label: "Codex",
      plugins: [],
      error: "cli_not_found",
      cli_installed: false,
      command: ["codex", "plugin", "list", "--json"],
    },
  ];
}

test("daemon bridge allows plugin routes", () => {
  const allowed = [
    ["GET", "/api/plugins"],
    ["GET", "/api/plugins/claude"],
    ["POST", "/api/plugins/claude/action", { action: "install", target: "hello" }],
    ["POST", "/api/plugins/openclaw/action", { action: "enable", target: "p1" }],
  ];
  for (const [method, route, body] of allowed) {
    assert.equal(validateDaemonRequest(method, route, body).ok, true, `${method} ${route}`);
  }
  const action = validateDaemonRequest("POST", "/api/plugins/claude/action", {
    action: "install",
    target: "hello",
  });
  assert.equal(action.timeoutMs, 30000);
  assert.equal(validateDaemonRequest("GET", "/api/plugins", {}).ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/plugins-other").ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/plugins/../secret").ok, false);
});

test("daemon client covers plugin routes", async () => {
  const calls = [];
  const bridge = {
    daemonRequest: async (method, route, body) => {
      calls.push({ method, route, body });
      return { ok: true, data: {} };
    },
  };
  const client = createDaemonClient(bridge);
  await client.listPlugins();
  await client.listAppPlugins("claude");
  await client.runPluginAction("claude", "install", "hello");

  assert.deepEqual(
    calls.map((call) => `${call.method} ${call.route}`),
    ["GET /api/plugins", "GET /api/plugins/claude", "POST /api/plugins/claude/action"]
  );
  assert.deepEqual(calls[2].body, { action: "install", target: "hello" });
  for (const call of calls) {
    assert.equal(
      validateDaemonRequest(call.method, call.route, call.body).ok,
      true,
      `${call.method} ${call.route}`
    );
  }
});

test("renderPluginsPage renders apps, CLI status, plugins, install forms and result", () => {
  const state = pluginsPage.makePluginsState();
  state.loaded = true;
  state.apps = makeApps();
  state.apps.push({
    ok: false,
    app_id: "grokbuild",
    label: "Grok Build",
    plugins: [],
    error: "permission denied",
    cli_installed: true,
  });
  state.cli = CLI.concat([
    { app_id: "grokbuild", label: "Grok Build", binary: "grok", installed: true, path: "/usr/bin/grok" },
  ]);
  state.confirmUninstall = "claude:hello";
  state.installTargets = { claude: "typed-target" };
  state.result = {
    ok: false,
    app_id: "claude",
    action: "install",
    target: "broken",
    returncode: 1,
    stdout: "",
    stderr: "boom from cli",
    error: null,
  };
  const html = pluginsPage.renderPluginsPage(state);
  assert.ok(html.includes('data-page="plugins"'));
  assert.ok(html.includes("Plugins"));
  assert.ok(html.includes('data-action="plugin-refresh"'));
  assert.ok(html.includes('data-plugin-app="claude"'));
  assert.ok(html.includes("Hello Plugin"));
  assert.ok(html.includes("1.0.0"));
  assert.ok(html.includes("Greets you"));
  assert.ok(html.includes("CLI installed"));
  assert.ok(html.includes("/usr/bin/claude"));
  assert.ok(html.includes('data-action="plugin-toggle"'));
  assert.ok(html.includes('data-enabled="true"'));
  assert.ok(html.includes("Confirm uninstall"));
  assert.ok(html.includes('data-form="plugin-install" data-app-id="claude"'));
  assert.ok(html.includes('value="typed-target"'));
  assert.ok(html.includes("was not found on PATH"));
  assert.ok(html.includes("permission denied"));
  assert.ok(html.includes('data-role="plugin-result"'));
  assert.ok(html.includes("boom from cli"));
  assert.ok(html.includes("chip-error"));
  assert.ok(html.includes('data-action="plugin-dismiss-result"'));
});

test("Plugins controller loads, installs, toggles, confirms uninstall and handles failures", async () => {
  let apps = makeApps();
  const calls = [];
  const client = {
    listPlugins: async () => {
      calls.push({ name: "listPlugins", args: [] });
      return { ok: true, data: { apps: JSON.parse(JSON.stringify(apps)), cli: CLI } };
    },
    runPluginAction: async (appId, action, target) => {
      calls.push({ name: "runPluginAction", args: [appId, action, target] });
      const app = apps.find((item) => item.app_id === appId);
      if (target === "broken") {
        return {
          ok: true,
          data: {
            ok: false,
            app_id: appId,
            action,
            target,
            returncode: 1,
            stdout: "",
            stderr: "boom from cli",
            error: null,
          },
        };
      }
      if (action === "install") {
        app.plugins.push(makePlugin(target, { name: target }));
      } else if (action === "uninstall") {
        app.plugins = app.plugins.filter((item) => item.id !== target);
      } else if (action === "disable" || action === "enable") {
        app.plugins = app.plugins.map((item) =>
          item.id === target
            ? Object.assign({}, item, {
                enabled: action === "enable",
                status: action === "enable" ? "enabled" : "disabled",
              })
            : item
        );
      }
      return {
        ok: true,
        data: {
          ok: true,
          app_id: appId,
          action,
          target,
          returncode: 0,
          stdout: `${action} done`,
          stderr: "",
          error: null,
        },
      };
    },
  };
  const root = makeRoot();
  const page = pluginsPage.createPluginsPage({ root, client });
  await page.show();
  await flush();
  assert.ok(root.innerHTML.includes("Hello Plugin"));
  assert.equal(calls.filter((call) => call.name === "listPlugins").length, 1);

  clickAction(root, { action: "plugin-refresh" });
  await flush();
  assert.equal(calls.filter((call) => call.name === "listPlugins").length, 2);

  root.handlers.submit({
    target: formWith({ form: "plugin-install", appId: "claude" }, { target: "new-one" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.find((call) => call.name === "runPluginAction").args, [
    "claude",
    "install",
    "new-one",
  ]);
  assert.ok(root.innerHTML.includes("new-one"));
  assert.ok(root.innerHTML.includes("install new-one succeeded"));
  assert.ok(root.innerHTML.includes('data-role="plugin-result"'));
  assert.ok(root.innerHTML.includes("install done"));

  const actionCountBefore = calls.filter((call) => call.name === "runPluginAction").length;
  root.handlers.submit({
    target: formWith({ form: "plugin-install", appId: "claude" }, { target: "   " }),
    preventDefault() {},
  });
  await flush();
  assert.equal(
    calls.filter((call) => call.name === "runPluginAction").length,
    actionCountBefore
  );
  assert.ok(root.innerHTML.includes("Plugin id or name is required."));

  clickAction(root, {
    action: "plugin-toggle",
    appId: "claude",
    target: "hello",
    enabled: "true",
  });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "runPluginAction").pop().args, [
    "claude",
    "disable",
    "hello",
  ]);
  assert.ok(root.innerHTML.includes("disable hello succeeded"));

  clickAction(root, {
    action: "plugin-toggle",
    appId: "claude",
    target: "hello",
    enabled: "false",
  });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "runPluginAction").pop().args, [
    "claude",
    "enable",
    "hello",
  ]);

  const beforeUninstall = calls.filter((c) => c.name === "runPluginAction").length;
  clickAction(root, { action: "plugin-uninstall", appId: "claude", target: "hello" });
  assert.ok(root.innerHTML.includes("Confirm uninstall"));
  assert.equal(calls.filter((c) => c.name === "runPluginAction").length, beforeUninstall);
  clickAction(root, { action: "plugin-uninstall", appId: "claude", target: "hello" });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "runPluginAction").pop().args, [
    "claude",
    "uninstall",
    "hello",
  ]);
  assert.ok(!root.innerHTML.includes("data-plugin-id=\"hello\""));

  root.handlers.submit({
    target: formWith({ form: "plugin-install", appId: "claude" }, { target: "broken" }),
    preventDefault() {},
  });
  await flush();
  assert.ok(root.innerHTML.includes("boom from cli"));
  assert.ok(root.innerHTML.includes("chip-error"));
  assert.ok(root.innerHTML.includes("failed"));

  clickAction(root, { action: "plugin-dismiss-result" });
  assert.ok(!root.innerHTML.includes('data-role="plugin-result"'));
});

test("Plugins page shows load error and syntax checks pass", async () => {
  const root = makeRoot();
  const client = {
    listPlugins: async () => ({ ok: false, error: "missing_bearer" }),
  };
  const page = pluginsPage.createPluginsPage({ root, client });
  await page.show();
  await flush();
  assert.ok(root.innerHTML.includes("banner-error"));
  assert.ok(root.innerHTML.includes("missing bearer"));

  for (const file of [
    path.join(SRC_DIR, "shell", "plugins_page.js"),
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
    console.log(`renderer plugins UI tests: ${passed} passed`);
  }
})();
