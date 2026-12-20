"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const RENDERER_DIR = path.join(APP_DIR, "renderer");
const SRC_DIR = path.join(RENDERER_DIR, "src");

const { validateDaemonRequest } = require(path.join(APP_DIR, "engine", "daemon-bridge.cjs"));
const { createDaemonClient } = require(path.join(SRC_DIR, "shell", "api.js"));
const workspacePage = require(path.join(SRC_DIR, "shell", "workspace_page.js"));

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

function flush(rounds) {
  let chain = Promise.resolve();
  const count = rounds || 18;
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

const WORKSPACE = {
  app_id: "openclaw",
  workspace_dir: "/home/u/.openclaw/workspace",
  memory_dir: "/home/u/.openclaw/workspace/memory",
  files: [
    {
      filename: "AGENTS.md",
      description: "Agents definition and configuration",
      path: "/home/u/.openclaw/workspace/AGENTS.md",
      exists: true,
      size_bytes: 1234,
      modified_at: 1700000000,
    },
    {
      filename: "SOUL.md",
      description: "System soul/personality settings",
      path: "/home/u/.openclaw/workspace/SOUL.md",
      exists: false,
      size_bytes: 0,
      modified_at: 0,
    },
  ],
};

const DAILY = {
  directory: "/home/u/.openclaw/workspace/memory",
  today: "2026-04-01",
  files: [
    {
      filename: "2026-04-01.md",
      date: "2026-04-01",
      size_bytes: 1234,
      modified_at: 1700000000,
      preview: "Learned alpha today",
    },
    {
      filename: "2026-03-31.md",
      date: "2026-03-31",
      size_bytes: 100,
      modified_at: 1699990000,
      preview: "Older note",
    },
  ],
};

const HERMES = {
  config_dir: "/home/u/.hermes",
  config_path: "/home/u/.hermes/config.yaml",
  files: {
    memory: {
      kind: "memory",
      filename: "MEMORY.md",
      path: "/home/u/.hermes/memories/MEMORY.md",
      exists: true,
      content: "Remember alpha",
      chars: 14,
      char_limit: 2200,
      enabled: true,
      over_limit: false,
    },
    user: {
      kind: "user",
      filename: "USER.md",
      path: "/home/u/.hermes/memories/USER.md",
      exists: true,
      content: "Profile text",
      chars: 12,
      char_limit: 10,
      enabled: false,
      over_limit: true,
    },
  },
};

test("daemon bridge allows workspace routes", () => {
  const allowed = [
    ["GET", "/api/workspace"],
    ["GET", "/api/workspace/files/AGENTS.md"],
    ["PUT", "/api/workspace/files/AGENTS.md", { content: "x" }],
    ["GET", "/api/workspace/daily-memory"],
    ["GET", "/api/workspace/daily-memory/search?q=alpha"],
    ["GET", "/api/workspace/daily-memory/2026-04-01.md"],
    ["PUT", "/api/workspace/daily-memory/2026-04-01.md", { content: "x" }],
    ["DELETE", "/api/workspace/daily-memory/2026-04-01.md"],
    ["GET", "/api/workspace/hermes/memory"],
    ["GET", "/api/workspace/hermes/memory/memory"],
    ["PUT", "/api/workspace/hermes/memory/user", { content: "x", enabled: true }],
  ];
  for (const [method, route, body] of allowed) {
    assert.equal(validateDaemonRequest(method, route, body).ok, true, `${method} ${route}`);
  }
  assert.equal(validateDaemonRequest("GET", "/api/workspace", {}).ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/workspace-other").ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/workspace/../secret").ok, false);
});

test("daemon client covers workspace routes", async () => {
  const calls = [];
  const bridge = {
    daemonRequest: async (method, route, body) => {
      calls.push({ method, route, body });
      return { ok: true, data: {} };
    },
  };
  const client = createDaemonClient(bridge);
  await client.getWorkspace();
  await client.getWorkspaceFile("AGENTS.md");
  await client.saveWorkspaceFile("AGENTS.md", "# Agents");
  await client.listDailyMemory();
  await client.searchDailyMemory("alpha");
  await client.getDailyMemory("2026-04-01.md");
  await client.saveDailyMemory("2026-04-01.md", "Note");
  await client.deleteDailyMemory("2026-04-01.md");
  await client.getHermesMemory();
  await client.getHermesMemoryKind("memory");
  await client.updateHermesMemory("memory", { content: "x", enabled: false });

  assert.deepEqual(
    calls.map((call) => `${call.method} ${call.route}`),
    [
      "GET /api/workspace",
      "GET /api/workspace/files/AGENTS.md",
      "PUT /api/workspace/files/AGENTS.md",
      "GET /api/workspace/daily-memory",
      "GET /api/workspace/daily-memory/search?q=alpha",
      "GET /api/workspace/daily-memory/2026-04-01.md",
      "PUT /api/workspace/daily-memory/2026-04-01.md",
      "DELETE /api/workspace/daily-memory/2026-04-01.md",
      "GET /api/workspace/hermes/memory",
      "GET /api/workspace/hermes/memory/memory",
      "PUT /api/workspace/hermes/memory/memory",
    ]
  );
  assert.deepEqual(calls[2].body, { content: "# Agents" });
  assert.deepEqual(calls[6].body, { content: "Note" });
  assert.deepEqual(calls[10].body, { content: "x", enabled: false });
  for (const call of calls) {
    assert.equal(
      validateDaemonRequest(call.method, call.route, call.body).ok,
      true,
      `${call.method} ${call.route}`
    );
  }
});

test("renderWorkspacePage renders OpenClaw files, daily memory, editor and Hermes memory", () => {
  const state = workspacePage.makeWorkspaceState();
  state.loaded = true;
  state.workspace = WORKSPACE;
  state.dailyList = DAILY;
  state.workspaceFile = {
    filename: "AGENTS.md",
    path: "/home/u/.openclaw/workspace/AGENTS.md",
    exists: true,
    content: "# Agents\nBe helpful",
  };
  state.dailyFile = {
    filename: "2026-04-01.md",
    date: "2026-04-01",
    exists: true,
    content: "# Notes\nLearned alpha",
  };
  state.dailyConfirmDelete = "2026-03-31.md";
  state.dailySearchQuery = "alpha";
  state.dailySearch = {
    query: "alpha",
    results: [
      {
        filename: "2026-04-01.md",
        date: "2026-04-01",
        size_bytes: 1234,
        match_count: 2,
        snippet: "...Learned alpha...",
      },
    ],
  };
  const html = workspacePage.renderWorkspacePage(state);
  assert.ok(html.includes('data-page="workspace"'));
  assert.ok(html.includes("Workspace"));
  assert.ok(html.includes('data-role="workspace-openclaw"'));
  assert.ok(html.includes('data-action="workspace-tab" data-tab="openclaw"'));
  assert.ok(html.includes('data-action="workspace-tab" data-tab="hermes"'));
  assert.ok(html.includes("/home/u/.openclaw/workspace"));
  assert.ok(html.includes('data-action="workspace-refresh"'));
  assert.ok(html.includes('data-action="workspace-file-open" data-filename="AGENTS.md"'));
  assert.ok(html.includes("Agents definition and configuration"));
  assert.ok(html.includes("created on first save"));
  assert.ok(html.includes('data-role="workspace-editor"'));
  assert.ok(html.includes('data-form="workspace-file-save"'));
  assert.ok(html.includes("# Agents"));
  assert.ok(html.includes('data-action="workspace-memory-new"'));
  assert.ok(html.includes('data-form="workspace-memory-search"'));
  assert.ok(html.includes('data-role="memory-search-results"'));
  assert.ok(html.includes("Learned alpha"));
  assert.ok(html.includes('data-action="workspace-memory-open" data-filename="2026-04-01.md"'));
  assert.ok(html.includes("Confirm delete"));
  assert.ok(html.includes('data-role="memory-editor"'));
  assert.ok(html.includes('data-form="workspace-memory-save"'));
  assert.ok(html.includes("Learned alpha"));

  state.tab = "hermes";
  state.hermes = HERMES;
  state.hermesEditing = {
    kind: "memory",
    content: "Draft memory",
    limit: 3000,
    enabled: false,
    error: "Character limit must be an integer between 1 and 200000.",
  };
  const hermesHtml = workspacePage.renderWorkspacePage(state);
  assert.ok(hermesHtml.includes('data-role="workspace-hermes"'));
  assert.ok(hermesHtml.includes('data-role="hermes-memory" data-kind="memory"'));
  assert.ok(hermesHtml.includes('data-role="hermes-memory" data-kind="user"'));
  assert.ok(hermesHtml.includes("MEMORY.md"));
  assert.ok(hermesHtml.includes("USER.md"));
  assert.ok(hermesHtml.includes("14 / 2200 chars"));
  assert.ok(hermesHtml.includes('data-role="hermes-meter"'));
  assert.ok(hermesHtml.includes("over limit"));
  assert.ok(hermesHtml.includes('data-form="hermes-save" data-kind="memory"'));
  assert.ok(hermesHtml.includes("Draft memory"));
  assert.ok(hermesHtml.includes('value="3000"'));
  assert.ok(hermesHtml.includes("Character limit must be an integer"));
  assert.ok(hermesHtml.includes('data-action="hermes-edit" data-kind="user"'));
  assert.ok(hermesHtml.includes('data-action="hermes-toggle" data-kind="user" data-enabled="false"'));
  assert.ok(hermesHtml.includes("Profile text"));
});

test("Workspace controller edits files, daily memory, searches and Hermes memory", async () => {
  const workspace = JSON.parse(JSON.stringify(WORKSPACE));
  const dailyList = JSON.parse(JSON.stringify(DAILY));
  const dailyFiles = {
    "2026-04-01.md": {
      filename: "2026-04-01.md",
      date: "2026-04-01",
      exists: true,
      content: "# Notes\nLearned alpha",
    },
    "2026-03-31.md": {
      filename: "2026-03-31.md",
      date: "2026-03-31",
      exists: true,
      content: "Older note",
    },
  };
  const hermes = JSON.parse(JSON.stringify(HERMES));
  const calls = [];
  const client = {
    getWorkspace: async () => {
      calls.push({ name: "getWorkspace", args: [] });
      return { ok: true, data: JSON.parse(JSON.stringify(workspace)) };
    },
    listDailyMemory: async () => {
      calls.push({ name: "listDailyMemory", args: [] });
      return { ok: true, data: JSON.parse(JSON.stringify(dailyList)) };
    },
    getWorkspaceFile: async (filename) => {
      calls.push({ name: "getWorkspaceFile", args: [filename] });
      return {
        ok: true,
        data: {
          filename,
          path: `/home/u/.openclaw/workspace/${filename}`,
          exists: filename === "AGENTS.md",
          content: filename === "AGENTS.md" ? "# Agents original" : "",
        },
      };
    },
    saveWorkspaceFile: async (filename, content) => {
      calls.push({ name: "saveWorkspaceFile", args: [filename, content] });
      const file = workspace.files.find((item) => item.filename === filename);
      if (file) file.exists = true;
      return { ok: true, data: { ok: true, filename, content, created: true } };
    },
    getDailyMemory: async (filename) => {
      calls.push({ name: "getDailyMemory", args: [filename] });
      const file = dailyFiles[filename] || { filename, exists: false, content: "" };
      return { ok: true, data: JSON.parse(JSON.stringify(file)) };
    },
    saveDailyMemory: async (filename, content) => {
      calls.push({ name: "saveDailyMemory", args: [filename, content] });
      dailyFiles[filename] = {
        filename,
        date: filename.replace(/\.md$/, ""),
        exists: true,
        content,
      };
      if (!dailyList.files.some((item) => item.filename === filename)) {
        dailyList.files.unshift({
          filename,
          date: filename.replace(/\.md$/, ""),
          size_bytes: content.length,
          modified_at: 1700000000,
          preview: content.slice(0, 200),
        });
      }
      return { ok: true, data: { ok: true, filename, created: true } };
    },
    deleteDailyMemory: async (filename) => {
      calls.push({ name: "deleteDailyMemory", args: [filename] });
      dailyList.files = dailyList.files.filter((item) => item.filename !== filename);
      return { ok: true, data: { ok: true, filename, deleted: true } };
    },
    searchDailyMemory: async (query) => {
      calls.push({ name: "searchDailyMemory", args: [query] });
      return {
        ok: true,
        data: {
          query,
          results: [
            {
              filename: "2026-04-01.md",
              date: "2026-04-01",
              size_bytes: 1234,
              match_count: 1,
              snippet: "alpha snippet",
            },
          ],
        },
      };
    },
    getHermesMemory: async () => {
      calls.push({ name: "getHermesMemory", args: [] });
      return { ok: true, data: JSON.parse(JSON.stringify(hermes)) };
    },
    updateHermesMemory: async (kind, payload) => {
      calls.push({ name: "updateHermesMemory", args: [kind, payload] });
      const entry = hermes.files[kind];
      if (payload.content != null) {
        entry.content = payload.content;
        entry.chars = payload.content.length;
        entry.exists = true;
      }
      if (payload.enabled != null) entry.enabled = payload.enabled;
      if (payload.limit != null) entry.char_limit = payload.limit;
      entry.over_limit = entry.chars > entry.char_limit;
      return { ok: true, data: { ok: true, ...entry } };
    },
  };
  const root = makeRoot();
  const page = workspacePage.createWorkspacePage({ root, client });
  await page.show();
  await flush();
  assert.ok(root.innerHTML.includes("AGENTS.md"));
  assert.ok(root.innerHTML.includes("2026-04-01.md"));
  assert.deepEqual(
    calls.slice(0, 2).map((call) => call.name).sort(),
    ["getWorkspace", "listDailyMemory"]
  );

  clickAction(root, { action: "workspace-file-open", filename: "AGENTS.md" });
  await flush();
  assert.ok(root.innerHTML.includes('data-role="workspace-editor"'));
  assert.ok(root.innerHTML.includes("# Agents original"));
  root.handlers.submit({
    target: formWith({ form: "workspace-file-save" }, { content: "# Updated agents" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "saveWorkspaceFile").pop().args, [
    "AGENTS.md",
    "# Updated agents",
  ]);
  assert.ok(root.innerHTML.includes("Saved AGENTS.md."));
  assert.ok(root.innerHTML.includes("# Updated agents"));
  clickAction(root, { action: "workspace-file-close" });
  assert.ok(!root.innerHTML.includes('data-role="workspace-editor"'));

  clickAction(root, { action: "workspace-memory-new" });
  assert.ok(root.innerHTML.includes('data-role="memory-editor"'));
  assert.ok(root.innerHTML.includes('data-filename="2026-04-01.md"'));
  root.handlers.submit({
    target: formWith({ form: "workspace-memory-save" }, { content: "Today note" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "saveDailyMemory").pop().args, [
    "2026-04-01.md",
    "Today note",
  ]);
  assert.ok(root.innerHTML.includes("Saved daily memory 2026-04-01.md."));
  assert.ok(!root.innerHTML.includes('data-role="memory-editor"'));

  clickAction(root, { action: "workspace-memory-open", filename: "2026-03-31.md" });
  await flush();
  assert.ok(root.innerHTML.includes("Older note"));
  root.handlers.submit({
    target: formWith({ form: "workspace-memory-save" }, { content: "Edited older" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "saveDailyMemory").pop().args, [
    "2026-03-31.md",
    "Edited older",
  ]);

  root.handlers.submit({
    target: formWith({ form: "workspace-memory-search" }, { q: "alpha" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "searchDailyMemory").pop().args, ["alpha"]);
  assert.ok(root.innerHTML.includes('data-role="memory-search-results"'));
  assert.ok(root.innerHTML.includes("alpha snippet"));
  root.handlers.submit({
    target: formWith({ form: "workspace-memory-search" }, { q: "" }),
    preventDefault() {},
  });
  assert.ok(!root.innerHTML.includes('data-role="memory-search-results"'));

  clickAction(root, { action: "workspace-memory-delete", filename: "2026-03-31.md" });
  assert.ok(root.innerHTML.includes("Confirm delete"));
  clickAction(root, { action: "workspace-memory-delete", filename: "2026-03-31.md" });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "deleteDailyMemory").pop().args, [
    "2026-03-31.md",
  ]);
  assert.ok(root.innerHTML.includes("Deleted daily memory 2026-03-31.md."));
  assert.ok(!root.innerHTML.includes('data-filename="2026-03-31.md"'));

  clickAction(root, { action: "workspace-tab", tab: "hermes" });
  await flush();
  assert.ok(calls.some((call) => call.name === "getHermesMemory"));
  assert.ok(root.innerHTML.includes('data-role="workspace-hermes"'));
  assert.ok(root.innerHTML.includes("MEMORY.md"));
  assert.ok(root.innerHTML.includes("Remember alpha"));
  assert.ok(root.innerHTML.includes("Profile text"));

  clickAction(root, { action: "hermes-edit", kind: "memory" });
  assert.ok(root.innerHTML.includes('data-form="hermes-save" data-kind="memory"'));
  root.handlers.submit({
    target: formWith(
      { form: "hermes-save", kind: "memory" },
      { content: "New memory", limit: "3000", enabled: true }
    ),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "updateHermesMemory").pop().args, [
    "memory",
    { content: "New memory", limit: 3000, enabled: true },
  ]);
  assert.ok(root.innerHTML.includes("Saved agent memory."));
  assert.ok(root.innerHTML.includes("New memory"));

  const beforeInvalid = calls.filter((c) => c.name === "updateHermesMemory").length;
  clickAction(root, { action: "hermes-edit", kind: "user" });
  root.handlers.submit({
    target: formWith(
      { form: "hermes-save", kind: "user" },
      { content: "x", limit: "abc", enabled: true }
    ),
    preventDefault() {},
  });
  assert.equal(calls.filter((c) => c.name === "updateHermesMemory").length, beforeInvalid);
  assert.ok(root.innerHTML.includes("Character limit must be an integer"));
  clickAction(root, { action: "hermes-cancel-edit" });
  assert.ok(!root.innerHTML.includes('data-form="hermes-save"'));

  clickAction(root, { action: "hermes-toggle", kind: "user", enabled: "false" });
  await flush();
  assert.deepEqual(calls.filter((c) => c.name === "updateHermesMemory").pop().args, [
    "user",
    { enabled: true },
  ]);
  assert.ok(root.innerHTML.includes("User profile enabled."));

  clickAction(root, { action: "workspace-refresh" });
  await flush();
  assert.ok(calls.filter((c) => c.name === "getHermesMemory").length >= 3);

  clickAction(root, { action: "workspace-tab", tab: "openclaw" });
  assert.ok(root.innerHTML.includes('data-role="workspace-openclaw"'));
});

test("Workspace page shows load error and syntax checks pass", async () => {
  const root = makeRoot();
  const client = {
    getWorkspace: async () => ({ ok: false, error: "missing_bearer" }),
    listDailyMemory: async () => ({ ok: true, data: { files: [], today: "2026-04-01" } }),
  };
  const page = workspacePage.createWorkspacePage({ root, client });
  await page.show();
  await flush();
  assert.ok(root.innerHTML.includes("banner-error"));
  assert.ok(root.innerHTML.includes("missing bearer"));

  for (const file of [
    path.join(SRC_DIR, "shell", "workspace_page.js"),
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
    console.log(`renderer workspace UI tests: ${passed} passed`);
  }
})();
