"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const RENDERER_DIR = path.join(APP_DIR, "renderer");
const SRC_DIR = path.join(RENDERER_DIR, "src");

const { validateDaemonRequest } = require(path.join(APP_DIR, "engine", "daemon-bridge.cjs"));
const { createDaemonClient } = require(path.join(SRC_DIR, "shell", "api.js"));
const sessionsPage = require(path.join(SRC_DIR, "shell", "sessions_page.js"));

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

const APPS = [
  { id: "claude", label: "Claude Code", count: 1 },
  { id: "codex", label: "Codex", count: 2 },
  { id: "hermes", label: "Hermes", count: 1 },
];

const LOCATIONS = [
  { app_id: "claude", label: "Claude Code", roots: ["/home/u/.claude/projects"], resume_supported: true },
  { app_id: "codex", label: "Codex", roots: ["/home/u/.codex/sessions", "/home/u/.codex/archived_sessions"], resume_supported: true },
];

function makeSession(id, appId, title, extra) {
  return Object.assign(
    {
      id,
      app_id: appId,
      label: appId === "claude" ? "Claude Code" : appId === "codex" ? "Codex" : "Hermes",
      native_id: `${id}-native`,
      title,
      project_dir: "/tmp/proj",
      source_path: `/home/u/sessions/${id}.jsonl`,
      created_at: 1700000000,
      updated_at: 1700000100,
      archived: false,
      preview: "Last message preview",
      resume_command: appId === "hermes" ? "" : `${appId} --resume ${id}-native`,
      can_resume: appId !== "hermes",
      can_delete: true,
      message_count: 5,
    },
    extra || {}
  );
}

function makeDetail(id) {
  return {
    id,
    app_id: "claude",
    label: "Claude Code",
    native_id: "claude-native-1",
    title: "Question one",
    project_dir: "/tmp/proj",
    source_path: "/home/u/sessions/s1.jsonl",
    created_at: 1700000000,
    updated_at: 1700000100,
    archived: false,
    preview: "Answer done",
    resume_command: "claude --resume claude-native-1",
    resume_cwd: "/tmp/proj",
    can_resume: true,
    can_delete: true,
    message_count: 5,
    messages: [
      { role: "user", text: "Question one", ts: 1700000000 },
      { role: "assistant", kind: "thinking", text: "Thinking about it", ts: 1700000001 },
      { role: "tool", kind: "call", name: "Edit", input: "{\"file\":\"a.py\"}", ts: 1700000002 },
      { role: "tool", kind: "result", output: "ok", ts: 1700000003 },
      { role: "assistant", text: "Answer done", ts: 1700000004 },
    ],
  };
}

test("daemon bridge allows session routes", () => {
  const allowed = [
    ["GET", "/api/sessions"],
    ["GET", "/api/sessions?app=claude&query=x&group=project&archive=all"],
    ["GET", "/api/sessions/search?q=hello&app=claude"],
    ["GET", "/api/sessions/locations"],
    ["GET", "/api/sessions/index"],
    ["GET", "/api/sessions/claude-abc123"],
    ["GET", "/api/sessions/claude-abc123/export"],
    ["POST", "/api/sessions/claude-abc123/resume", {}],
    ["DELETE", "/api/sessions/claude-abc123"],
    ["POST", "/api/sessions/batch-delete", { ids: ["a"] }],
    ["POST", "/api/sessions/rescan", {}],
    ["PUT", "/api/sessions/index", { enabled: false }],
  ];
  for (const [method, route, body] of allowed) {
    assert.equal(validateDaemonRequest(method, route, body).ok, true, `${method} ${route}`);
  }
  const rescan = validateDaemonRequest("POST", "/api/sessions/rescan", {});
  assert.equal(rescan.timeoutMs, 30000);
  assert.equal(validateDaemonRequest("GET", "/api/sessions", {}).ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/sessions-other").ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/sessions/../secret").ok, false);
});

test("daemon client covers session routes", async () => {
  const calls = [];
  const bridge = {
    daemonRequest: async (method, route, body) => {
      calls.push({ method, route, body });
      return { ok: true, data: {} };
    },
  };
  const client = createDaemonClient(bridge);
  await client.listSessions({ app: "codex", query: "q", group: "project", archive: "archived" });
  await client.listSessions();
  await client.searchSessionText("hello", "claude");
  await client.getSession("s-1");
  await client.exportSession("s-1");
  await client.resumeSession("s-1");
  await client.deleteSession("s-1");
  await client.batchDeleteSessions(["a", "b"]);
  await client.rescanSessions("claude");
  await client.rescanSessions();
  await client.sessionLocations();
  await client.getSessionIndex();
  await client.setSessionIndexEnabled(false);

  assert.deepEqual(
    calls.map((call) => `${call.method} ${call.route}`),
    [
      "GET /api/sessions?app=codex&query=q&group=project&archive=archived",
      "GET /api/sessions",
      "GET /api/sessions/search?q=hello&app=claude",
      "GET /api/sessions/s-1",
      "GET /api/sessions/s-1/export",
      "POST /api/sessions/s-1/resume",
      "DELETE /api/sessions/s-1",
      "POST /api/sessions/batch-delete",
      "POST /api/sessions/rescan",
      "POST /api/sessions/rescan",
      "GET /api/sessions/locations",
      "GET /api/sessions/index",
      "PUT /api/sessions/index",
    ]
  );
  assert.deepEqual(calls[7].body, { ids: ["a", "b"] });
  assert.deepEqual(calls[8].body, { app_id: "claude" });
  assert.deepEqual(calls[9].body, {});
  assert.deepEqual(calls[12].body, { enabled: false });
  for (const call of calls) {
    assert.equal(
      validateDaemonRequest(call.method, call.route, call.body).ok,
      true,
      `${call.method} ${call.route}`
    );
  }
});

test("renderSessionsPage renders list, groups, search hits, selection, locations and detail", () => {
  const state = sessionsPage.makeSessionsState();
  state.loaded = true;
  state.appFilter = "codex";
  state.query = "cache";
  state.group = "project";
  state.apps = APPS;
  state.counts = { claude: 1, codex: 2 };
  state.index = { enabled: true, ready: true };
  state.sessions = [
    makeSession("codex-1", "codex", "Codex question", { archived: true }),
    makeSession("claude-1", "claude", "Claude question"),
  ];
  state.groups = [
    { key: "/tmp/proj", label: "/tmp/proj", sessions: state.sessions },
  ];
  state.textSearch = {
    enabled: true,
    query: "cache",
    results: [
      {
        session_id: "codex-1",
        app_id: "codex",
        title: "Codex question",
        excerpt: "Text: cache clue here",
        matches: [{ seq: 0, role: "user", excerpt: "cache clue here" }],
        match_count: 1,
      },
    ],
  };
  state.selecting = true;
  state.selected = { "codex-1": true };
  state.showLocations = true;
  state.locations = LOCATIONS;
  state.resumeResult = { command: "codex resume codex-native", cwd: "/tmp/proj" };
  state.notice = "Rescanned session folders.";

  const html = sessionsPage.renderSessionsPage(state);
  assert.ok(html.includes('data-page="sessions"'));
  assert.ok(html.includes("Sessions"));
  assert.ok(html.includes('data-form="sessions-filter"'));
  assert.ok(html.includes('name="archive"'));
  assert.ok(html.includes("Archived"));
  assert.ok(html.includes("By time"));
  assert.ok(html.includes("By project"));
  assert.ok(html.includes("Codex question"));
  assert.ok(html.includes("archived"));
  assert.ok(html.includes('data-action="session-check"'));
  assert.ok(html.includes("1 selected"));
  assert.ok(html.includes("Confirm delete 1 sessions") === false);
  assert.ok(html.includes("Delete 1 sessions"));
  assert.ok(html.includes('data-action="session-resume"'));
  assert.ok(html.includes('data-action="session-copy-resume"'));
  assert.ok(html.includes('data-action="session-delete"'));
  assert.ok(html.includes('data-action="session-refresh"'));
  assert.ok(html.includes('data-action="session-locations-toggle"'));
  assert.ok(html.includes("Text index: on"));
  assert.ok(html.includes('data-role="session-text-results"'));
  assert.ok(html.includes("cache clue here"));
  assert.ok(html.includes('data-action="session-open" data-session-id="codex-1"'));
  assert.ok(html.includes('data-role="session-locations"'));
  assert.ok(html.includes("/home/u/.codex/archived_sessions"));
  assert.ok(html.includes('data-role="session-resume"'));
  assert.ok(html.includes("codex resume codex-native"));

  state.selecting = false;
  state.showLocations = false;
  state.detail = makeDetail("claude-1");
  const detailHtml = sessionsPage.renderSessionsPage(state);
  assert.ok(detailHtml.includes('data-role="session-detail"'));
  assert.ok(detailHtml.includes('data-action="session-back"'));
  assert.ok(detailHtml.includes("Question one"));
  assert.ok(detailHtml.includes('data-role="session-outline"'));
  assert.ok(detailHtml.includes('data-action="session-jump"'));
  assert.ok(detailHtml.includes("Thinking about it"));
  assert.ok(detailHtml.includes("Steps · 2"));
  assert.ok(detailHtml.includes("Tool call — Edit"));
  assert.ok(detailHtml.includes("Answer done"));
  assert.ok(detailHtml.includes('data-action="session-export"'));
  assert.ok(detailHtml.includes('data-action="session-copy-markdown"'));
  assert.ok(detailHtml.includes('data-form="session-find"'));

  state.view = "chat";
  const chatHtml = sessionsPage.renderSessionsPage(state);
  assert.ok(chatHtml.includes("Answer done"));
  assert.ok(!chatHtml.includes("Steps · 2"));
  assert.ok(!chatHtml.includes("Thinking about it"));

  state.view = "changes";
  const changesHtml = sessionsPage.renderSessionsPage(state);
  assert.ok(changesHtml.includes("Steps · 2"));
  assert.ok(!changesHtml.includes("session-msg-user"));

  state.view = "all";
  state.find = "answer";
  const findHtml = sessionsPage.renderSessionsPage(state);
  assert.ok(findHtml.includes("Answer done"));
  assert.ok(!findHtml.includes("session-msg-user"));

  state.find = "";
  state.highlight = 0;
  state.exportData = { filename: "Question-one.md", markdown: "# Question one\n\nAnswer done" };
  const exportHtml = sessionsPage.renderSessionsPage(state);
  assert.ok(exportHtml.includes("session-highlight"));
  assert.ok(exportHtml.includes('data-role="session-export"'));
  assert.ok(exportHtml.includes("Question-one.md"));
  assert.ok(exportHtml.includes('data-action="session-download-markdown"'));
});

test("Sessions controller loads, filters, searches text, reads, exports, resumes and deletes", async () => {
  let sessions = [
    makeSession("s1", "claude", "Question one"),
    makeSession("s2", "codex", "Codex question", { archived: true }),
  ];
  const calls = [];
  const client = {
    listSessions: async (opts) => {
      calls.push({ name: "listSessions", args: [opts] });
      let list = sessions.slice();
      if (opts.app) list = list.filter((item) => item.app_id === opts.app);
      if (opts.archive === "archived") list = list.filter((item) => item.archived);
      if (opts.archive === "unarchived") list = list.filter((item) => !item.archived);
      if (opts.query) {
        const q = opts.query.toLowerCase();
        list = list.filter((item) => item.title.toLowerCase().includes(q));
      }
      const groups =
        opts.group === "project"
          ? [{ key: "/tmp/proj", label: "/tmp/proj", sessions: list }]
          : [{ key: "Today", label: "Today", sessions: list }];
      return {
        ok: true,
        data: {
          sessions: list,
          total: list.length,
          counts: { claude: 1, codex: 1 },
          apps: APPS,
          locations: LOCATIONS,
          index: { enabled: true, ready: true },
          group: opts.group,
          groups,
        },
      };
    },
    searchSessionText: async (query, appId) => {
      calls.push({ name: "searchSessionText", args: [query, appId] });
      return {
        ok: true,
        data: {
          enabled: true,
          query,
          results: [
            {
              session_id: "s1",
              app_id: "claude",
              title: "Question one",
              excerpt: "Text: answer clue",
              matches: [{ seq: 0, role: "user", excerpt: "answer clue" }],
              match_count: 1,
            },
          ],
        },
      };
    },
    getSession: async (id) => {
      calls.push({ name: "getSession", args: [id] });
      return { ok: true, data: makeDetail(id) };
    },
    exportSession: async (id) => {
      calls.push({ name: "exportSession", args: [id] });
      return {
        ok: true,
        data: { filename: "Question-one.md", markdown: "# Question one\n\nAnswer done" },
      };
    },
    resumeSession: async (id) => {
      calls.push({ name: "resumeSession", args: [id] });
      return {
        ok: true,
        data: { ok: true, id, command: "claude --resume claude-native-1", cwd: "/tmp/proj" },
      };
    },
    deleteSession: async (id) => {
      calls.push({ name: "deleteSession", args: [id] });
      sessions = sessions.filter((item) => item.id !== id);
      return { ok: true, data: { ok: true, id, deleted: true } };
    },
    batchDeleteSessions: async (ids) => {
      calls.push({ name: "batchDeleteSessions", args: [ids] });
      sessions = sessions.filter((item) => !ids.includes(item.id));
      return { ok: true, data: { ok: true, deleted: ids.length, failed: 0, results: [] } };
    },
    rescanSessions: async (...args) => {
      calls.push({ name: "rescanSessions", args });
      return { ok: true, data: { ok: true, sessions: sessions.length } };
    },
    setSessionIndexEnabled: async (enabled) => {
      calls.push({ name: "setSessionIndexEnabled", args: [enabled] });
      return { ok: true, data: { enabled, ready: true, sessions: sessions.length, messages: 1 } };
    },
  };
  const root = makeRoot();
  const page = sessionsPage.createSessionsPage({ root, client });
  await page.show();
  await flush();
  assert.ok(root.innerHTML.includes("Question one"));
  assert.ok(root.innerHTML.includes("Codex question"));
  assert.deepEqual(calls[0].args[0], {
    app: null,
    query: "",
    group: "time",
    archive: "all",
  });
  assert.equal(calls.filter((call) => call.name === "searchSessionText").length, 0);

  root.handlers.submit({
    target: formWith(
      { form: "sessions-filter" },
      { app: "codex", archive: "archived", query: "codex" }
    ),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "listSessions").pop().args[0], {
    app: "codex",
    query: "codex",
    group: "time",
    archive: "archived",
  });
  assert.deepEqual(calls.filter((call) => call.name === "searchSessionText").pop().args, [
    "codex",
    "codex",
  ]);
  assert.ok(root.innerHTML.includes('data-role="session-text-results"'));

  root.handlers.submit({
    target: formWith(
      { form: "sessions-filter" },
      { app: "claude", archive: "", query: "question" }
    ),
    preventDefault() {},
  });
  await flush();
  assert.equal(calls.filter((call) => call.name === "listSessions").pop().args[0].archive, "all");
  assert.deepEqual(calls.filter((call) => call.name === "searchSessionText").pop().args, [
    "question",
    "claude",
  ]);

  clickAction(root, { action: "session-open", sessionId: "s1" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "getSession").pop().args, ["s1"]);
  assert.ok(root.innerHTML.includes('data-role="session-detail"'));
  assert.ok(root.innerHTML.includes("Steps · 2"));
  assert.ok(root.innerHTML.includes("Answer done"));

  clickAction(root, { action: "session-view", view: "chat" });
  assert.ok(root.innerHTML.includes("Answer done"));
  assert.ok(!root.innerHTML.includes("Steps · 2"));
  clickAction(root, { action: "session-view", view: "changes" });
  assert.ok(root.innerHTML.includes("Steps · 2"));
  clickAction(root, { action: "session-view", view: "all" });

  root.handlers.submit({
    target: formWith({ form: "session-find" }, { find: "answer" }),
    preventDefault() {},
  });
  assert.ok(root.innerHTML.includes("Answer done"));
  assert.ok(!root.innerHTML.includes("session-msg-user"));
  clickAction(root, { action: "session-find-clear" });
  assert.ok(root.innerHTML.includes("Question one"));

  clickAction(root, { action: "session-jump", messageIndex: "0" });
  assert.ok(root.innerHTML.includes("session-highlight"));

  clickAction(root, { action: "session-copy-markdown", sessionId: "s1" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "exportSession").pop().args, ["s1"]);
  assert.ok(root.innerHTML.includes('data-role="session-export"'));
  assert.ok(root.innerHTML.includes("Question-one.md"));
  assert.ok(root.innerHTML.includes("Answer done"));

  clickAction(root, { action: "session-export-close" });
  assert.ok(!root.innerHTML.includes('data-role="session-export"'));

  clickAction(root, { action: "session-resume", sessionId: "s1" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "resumeSession").pop().args, ["s1"]);
  assert.ok(root.innerHTML.includes('data-role="session-resume"'));
  assert.ok(root.innerHTML.includes("claude --resume claude-native-1"));

  clickAction(root, { action: "session-back" });
  assert.ok(root.innerHTML.includes("Question one"));
  assert.ok(!root.innerHTML.includes('data-role="session-detail"'));

  root.handlers.submit({
    target: formWith(
      { form: "sessions-filter" },
      { app: "", archive: "", query: "" }
    ),
    preventDefault() {},
  });
  await flush();
  assert.ok(root.innerHTML.includes("Question one"));
  assert.ok(root.innerHTML.includes("Codex question"));

  clickAction(root, { action: "session-group", group: "project" });
  await flush();
  assert.equal(calls.filter((call) => call.name === "listSessions").pop().args[0].group, "project");
  assert.ok(root.innerHTML.includes('data-group-key="/tmp/proj"'));

  clickAction(root, { action: "session-index-toggle" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "setSessionIndexEnabled").pop().args, [false]);
  assert.ok(root.innerHTML.includes("Text index: off"));

  clickAction(root, { action: "session-refresh" });
  await flush();
  assert.ok(calls.some((call) => call.name === "rescanSessions"));
  assert.ok(root.innerHTML.includes("Rescanned session folders"));

  clickAction(root, { action: "session-delete", sessionId: "s2" });
  assert.ok(root.innerHTML.includes("Confirm delete"));
  clickAction(root, { action: "session-delete", sessionId: "s2" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "deleteSession").pop().args, ["s2"]);
  assert.ok(root.innerHTML.includes("Session deleted."));

  clickAction(root, { action: "session-select-toggle" });
  clickAction(root, { action: "session-select-all" });
  assert.ok(root.innerHTML.includes("1 selected"));
  clickAction(root, { action: "session-batch-delete" });
  assert.ok(root.innerHTML.includes("Confirm delete 1 sessions"));
  clickAction(root, { action: "session-batch-delete" });
  await flush();
  assert.deepEqual(calls.filter((call) => call.name === "batchDeleteSessions").pop().args, [["s1"]]);
  assert.ok(root.innerHTML.includes("Deleted 1 session"));
});

test("Sessions page shows load error and syntax checks pass", async () => {
  const root = makeRoot();
  const client = {
    listSessions: async () => ({ ok: false, error: "missing_bearer" }),
  };
  const page = sessionsPage.createSessionsPage({ root, client });
  await page.show();
  await flush();
  assert.ok(root.innerHTML.includes("banner-error"));
  assert.ok(root.innerHTML.includes("missing bearer"));

  for (const file of [
    path.join(SRC_DIR, "shell", "sessions_page.js"),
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
    console.log(`renderer sessions UI tests: ${passed} passed`);
  }
})();
