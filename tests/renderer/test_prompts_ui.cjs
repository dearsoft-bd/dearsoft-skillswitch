"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const RENDERER_DIR = path.join(APP_DIR, "renderer");
const SRC_DIR = path.join(RENDERER_DIR, "src");

const { validateDaemonRequest } = require(path.join(APP_DIR, "engine", "daemon-bridge.cjs"));
const { createDaemonClient } = require(path.join(SRC_DIR, "shell", "api.js"));
const promptsPage = require(path.join(SRC_DIR, "shell", "prompts_page.js"));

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

const APPS = [
  { id: "claude", label: "Claude Code" },
  { id: "codex", label: "Codex" },
  { id: "gemini", label: "Gemini CLI" },
  { id: "hermes", label: "Hermes" },
];

const TARGETS = [
  { app_id: "claude", label: "Claude Code", filename: "CLAUDE.md", path: "/home/u/.claude/CLAUDE.md", exists: true },
  { app_id: "codex", label: "Codex", filename: "AGENTS.md", path: "/home/u/.codex/AGENTS.md", exists: false },
  { app_id: "gemini", label: "Gemini CLI", filename: "GEMINI.md", path: "/home/u/.gemini/GEMINI.md", exists: false },
  { app_id: "hermes", label: "Hermes", filename: "SOUL.md", path: "/home/u/.hermes/SOUL.md", exists: false },
];

function makePrompt(id, appId, name, extra) {
  return Object.assign(
    {
      id,
      app_id: appId,
      name,
      description: "Description",
      content: "Prompt content body",
      enabled: false,
      source: "user",
    },
    extra || {}
  );
}

test("daemon bridge allows prompt routes", () => {
  const allowed = [
    ["GET", "/api/prompts"],
    ["GET", "/api/prompts?app=claude&query=rules"],
    ["GET", "/api/prompts/current?app=claude"],
    ["GET", "/api/prompts/pr-123"],
    ["POST", "/api/prompts", { app_id: "claude", name: "x" }],
    ["PUT", "/api/prompts/pr-123", { name: "y" }],
    ["DELETE", "/api/prompts/pr-123"],
    ["POST", "/api/prompts/pr-123/enable", {}],
    ["POST", "/api/prompts/pr-123/disable", {}],
    ["POST", "/api/prompts/pr-123/copy", { apps: ["codex"] }],
    ["POST", "/api/prompts/import-current", { app_id: "claude" }],
  ];
  for (const [method, route, body] of allowed) {
    assert.equal(validateDaemonRequest(method, route, body).ok, true, `${method} ${route}`);
  }
  assert.equal(validateDaemonRequest("GET", "/api/prompts-other").ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/prompts", {}).ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/prompts/../secret").ok, false);
});

test("daemon client covers prompt routes", async () => {
  const calls = [];
  const bridge = {
    daemonRequest: async (method, route, body) => {
      calls.push({ method, route, body });
      return { ok: true, data: {} };
    },
  };
  const client = createDaemonClient(bridge);
  await client.listPrompts("claude", "rules");
  await client.listPrompts(null, "");
  await client.getPrompt("pr-1");
  await client.createPrompt({ app_id: "claude", name: "Rules" });
  await client.updatePrompt("pr-1", { content: "x" });
  await client.deletePrompt("pr-1");
  await client.enablePrompt("pr-1");
  await client.disablePrompt("pr-1");
  await client.copyPrompt("pr-1", ["codex"]);
  await client.importCurrentPrompt("claude", "Imported");
  await client.promptCurrent("claude");

  assert.deepEqual(
    calls.map((call) => `${call.method} ${call.route}`),
    [
      "GET /api/prompts?app=claude&query=rules",
      "GET /api/prompts",
      "GET /api/prompts/pr-1",
      "POST /api/prompts",
      "PUT /api/prompts/pr-1",
      "DELETE /api/prompts/pr-1",
      "POST /api/prompts/pr-1/enable",
      "POST /api/prompts/pr-1/disable",
      "POST /api/prompts/pr-1/copy",
      "POST /api/prompts/import-current",
      "GET /api/prompts/current?app=claude",
    ]
  );
  assert.deepEqual(calls[8].body, { apps: ["codex"] });
  assert.deepEqual(calls[9].body, { app_id: "claude", name: "Imported" });
  for (const call of calls) {
    assert.equal(
      validateDaemonRequest(call.method, call.route, call.body).ok,
      true,
      `${call.method} ${call.route}`
    );
  }
});

test("renderPromptsPage renders current file, list, editor and copy modals", () => {
  const state = promptsPage.makePromptsState();
  state.loaded = true;
  state.apps = APPS;
  state.targets = TARGETS;
  state.prompts = [
    makePrompt("pr-1", "claude", "Main rules", { enabled: true, description: "Primary rules" }),
    makePrompt("pr-2", "claude", "Alt rules", { source: "copy" }),
  ];
  state.current = {
    app_id: "claude",
    path: "/home/u/.claude/CLAUDE.md",
    filename: "CLAUDE.md",
    exists: true,
    content: "Existing instruction content",
    managed_prompt_id: "pr-1",
    matches_managed: true,
  };
  const html = promptsPage.renderPromptsPage(state);
  assert.ok(html.includes('data-page="prompts"'));
  assert.ok(html.includes("Prompts"));
  assert.ok(html.includes('data-form="prompt-filter"'));
  assert.ok(html.includes('data-role="prompt-current"'));
  assert.ok(html.includes("Current instruction file — Claude Code"));
  assert.ok(html.includes("/home/u/.claude/CLAUDE.md"));
  assert.ok(html.includes("managed prompt active"));
  assert.ok(html.includes("Existing instruction content"));
  assert.ok(html.includes('data-action="prompt-import-current"'));
  assert.ok(html.includes('data-prompt-id="pr-1"'));
  assert.ok(html.includes("Main rules"));
  assert.ok(html.includes("enabled"));
  assert.ok(html.includes("Alt rules"));
  assert.ok(html.includes('data-action="prompt-edit"'));
  assert.ok(html.includes('data-action="prompt-toggle"'));
  assert.ok(html.includes('data-action="prompt-copy"'));
  assert.ok(html.includes('data-action="prompt-delete"'));

  state.editor = {
    mode: "create",
    app_id: "claude",
    name: "New rules",
    description: "Desc",
    content: "Body",
    enabled: true,
    error: "Name is required.",
  };
  const editorHtml = promptsPage.renderPromptsPage(state);
  assert.ok(editorHtml.includes('data-form="prompt-editor"'));
  assert.ok(editorHtml.includes("Name is required."));
  assert.ok(editorHtml.includes('name="app_id"'));
  assert.ok(editorHtml.includes('value="New rules"'));
  assert.ok(editorHtml.includes('name="enabled" checked'));

  state.editor = {
    mode: "edit",
    id: "pr-1",
    app_id: "claude",
    name: "Main rules",
    description: "",
    content: "Body",
    enabled: false,
    error: "",
  };
  const editHtml = promptsPage.renderPromptsPage(state);
  assert.ok(editHtml.includes('type="hidden" name="app_id" value="claude"'));

  state.editor = null;
  state.copyFor = "pr-1";
  state.copyError = "Choose at least one target app.";
  const copyHtml = promptsPage.renderPromptsPage(state);
  assert.ok(copyHtml.includes('data-form="prompt-copy"'));
  assert.ok(copyHtml.includes("Choose at least one target app."));
  assert.ok(copyHtml.includes('name="target_codex"'));
  assert.ok(!copyHtml.includes('name="target_claude"'));
});

test("Prompts controller loads, filters, edits, toggles, copies, imports and deletes", async () => {
  let prompts = [
    makePrompt("pr-1", "claude", "Main rules"),
    makePrompt("pr-2", "codex", "Codex rules"),
  ];
  const calls = [];
  const client = {
    listPrompts: async (appId, query) => {
      calls.push({ name: "listPrompts", args: [appId, query] });
      return {
        ok: true,
        data: {
          prompts: prompts.filter((item) => !appId || item.app_id === appId),
          targets: TARGETS,
          apps: APPS,
        },
      };
    },
    promptCurrent: async (appId) => {
      calls.push({ name: "promptCurrent", args: [appId] });
      return {
        ok: true,
        data: {
          app_id: appId,
          path: `/home/u/.${appId}/PROMPT.md`,
          filename: appId === "claude" ? "CLAUDE.md" : "AGENTS.md",
          exists: true,
          content: "Existing instruction content",
          managed_prompt_id: null,
          matches_managed: false,
        },
      };
    },
    createPrompt: async (payload) => {
      calls.push({ name: "createPrompt", args: [payload] });
      const created = makePrompt("pr-3", payload.app_id, payload.name, payload);
      prompts = prompts.concat([created]);
      return { ok: true, data: { ok: true, prompt: created } };
    },
    updatePrompt: async (id, payload) => {
      calls.push({ name: "updatePrompt", args: [id, payload] });
      prompts = prompts.map((item) =>
        item.id === id ? Object.assign({}, item, payload) : item
      );
      return { ok: true, data: { ok: true, prompt: prompts.find((item) => item.id === id) } };
    },
    enablePrompt: async (id) => {
      calls.push({ name: "enablePrompt", args: [id] });
      prompts = prompts.map((item) =>
        item.id === id ? Object.assign({}, item, { enabled: true }) : item
      );
      return { ok: true, data: { ok: true, prompt: prompts.find((item) => item.id === id) } };
    },
    disablePrompt: async (id) => {
      calls.push({ name: "disablePrompt", args: [id] });
      prompts = prompts.map((item) =>
        item.id === id ? Object.assign({}, item, { enabled: false }) : item
      );
      return { ok: true, data: { ok: true, file_modified: true } };
    },
    copyPrompt: async (id, apps) => {
      calls.push({ name: "copyPrompt", args: [id, apps] });
      return { ok: true, data: { ok: true, created: apps.map((app) => ({ app_id: app })), skipped: [] } };
    },
    importCurrentPrompt: async (appId, name) => {
      calls.push({ name: "importCurrentPrompt", args: [appId, name] });
      return { ok: true, data: { ok: true, prompt: makePrompt("pr-4", appId, "Imported") } };
    },
    deletePrompt: async (id) => {
      calls.push({ name: "deletePrompt", args: [id] });
      prompts = prompts.filter((item) => item.id !== id);
      return { ok: true, data: { ok: true, id } };
    },
  };
  const root = makeRoot();
  const page = promptsPage.createPromptsPage({ root, client });
  await page.show();
  await flush();
  assert.ok(root.innerHTML.includes("Current instruction file — Claude Code"));
  assert.ok(root.innerHTML.includes("Main rules"));
  assert.ok(root.innerHTML.includes("Execute") === false);
  assert.deepEqual(calls[0], { name: "listPrompts", args: ["claude", ""] });
  assert.deepEqual(calls[1], { name: "promptCurrent", args: ["claude"] });

  root.handlers.submit({
    target: formWith({ form: "prompt-filter" }, { app: "codex", query: "rules" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(
    calls.filter((call) => call.name === "listPrompts").pop().args,
    ["codex", "rules"]
  );
  assert.ok(root.innerHTML.includes("Codex rules"));
  assert.ok(root.innerHTML.includes("Current instruction file — Codex"));

  root.handlers.submit({
    target: formWith({ form: "prompt-filter" }, { app: "claude", query: "" }),
    preventDefault() {},
  });
  await flush();

  clickAction(root, { action: "prompt-new" });
  assert.ok(root.innerHTML.includes('data-form="prompt-editor"'));
  root.handlers.submit({
    target: formWith(
      { form: "prompt-editor" },
      {
        app_id: "claude",
        name: "New rules",
        description: "New desc",
        content: "New content",
        enabled: true,
      }
    ),
    preventDefault() {},
  });
  await flush();
  const createCall = calls.find((call) => call.name === "createPrompt");
  assert.equal(createCall.args[0].name, "New rules");
  assert.equal(createCall.args[0].app_id, "claude");
  assert.equal(createCall.args[0].enabled, true);
  assert.ok(root.innerHTML.includes("New rules"));

  clickAction(root, { action: "prompt-edit", promptId: "pr-1" });
  assert.ok(root.innerHTML.includes('type="hidden" name="app_id" value="claude"'));
  root.handlers.submit({
    target: formWith(
      { form: "prompt-editor" },
      {
        name: "Main rules v2",
        description: "Updated",
        content: "Updated content",
        enabled: false,
      }
    ),
    preventDefault() {},
  });
  await flush();
  const updateCall = calls.find((call) => call.name === "updatePrompt");
  assert.equal(updateCall.args[0], "pr-1");
  assert.equal(updateCall.args[1].content, "Updated content");

  clickAction(root, { action: "prompt-toggle", promptId: "pr-1" });
  await flush();
  assert.deepEqual(calls.find((call) => call.name === "enablePrompt").args, ["pr-1"]);
  assert.ok(root.innerHTML.includes("Prompt enabled"));
  clickAction(root, { action: "prompt-toggle", promptId: "pr-1" });
  await flush();
  assert.deepEqual(calls.find((call) => call.name === "disablePrompt").args, ["pr-1"]);
  assert.ok(root.innerHTML.includes("modified externally"));

  clickAction(root, { action: "prompt-copy", promptId: "pr-1" });
  assert.ok(root.innerHTML.includes('data-form="prompt-copy"'));
  root.handlers.submit({
    target: formWith(
      { form: "prompt-copy" },
      { target_codex: true, target_gemini: false, target_hermes: true }
    ),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(
    calls.find((call) => call.name === "copyPrompt").args,
    ["pr-1", ["codex", "hermes"]]
  );
  assert.ok(root.innerHTML.includes("Copied prompt to 2 app(s)"));

  clickAction(root, { action: "prompt-import-current" });
  await flush();
  assert.deepEqual(
    calls.find((call) => call.name === "importCurrentPrompt").args,
    ["claude", undefined]
  );
  assert.ok(root.innerHTML.includes("Imported the current instruction file"));

  clickAction(root, { action: "prompt-delete", promptId: "pr-3" });
  assert.ok(root.innerHTML.includes("Confirm delete"));
  clickAction(root, { action: "prompt-delete", promptId: "pr-3" });
  await flush();
  assert.ok(calls.some((call) => call.name === "deletePrompt"));
});

test("Prompts renderer sources pass node syntax checks", () => {
  for (const file of [
    path.join(SRC_DIR, "shell", "prompts_page.js"),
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
    console.log(`renderer prompts UI tests: ${passed} passed`);
  }
})();
