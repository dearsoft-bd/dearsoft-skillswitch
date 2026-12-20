"use strict";

const assert = require("node:assert/strict");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const RENDERER_DIR = path.join(APP_DIR, "renderer");
const SRC_DIR = path.join(RENDERER_DIR, "src");

const { validateDaemonRequest } = require(path.join(APP_DIR, "engine", "daemon-bridge.cjs"));
const { createDaemonClient } = require(path.join(SRC_DIR, "shell", "api.js"));
const skillsPage = require(path.join(SRC_DIR, "shell", "skills_page.js"));

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

function flush(rounds) {
  let chain = Promise.resolve();
  const count = rounds || 16;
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
  { app_id: "claude", label: "Claude Code", path: "/home/u/.claude/skills" },
  { app_id: "codex", label: "Codex", path: "/home/u/.codex/skills" },
  { app_id: "gemini", label: "Gemini CLI", path: "/home/u/.gemini/skills" },
];

function makeSkill(id, name, bindings, extra) {
  return Object.assign(
    {
      id,
      name,
      dir_name: id,
      description: "Skill description",
      source_repo: "owner/repo",
      source_path: "skills/alpha",
      content_hash: "abc",
      master_path: `/home/u/.dearsoft-skills-center/skills/${id}`,
      bindings: Object.assign(
        {
          claude: { enabled: false, sync_method: "auto", last_sync_error: null },
          codex: { enabled: false, sync_method: "auto", last_sync_error: null },
          gemini: { enabled: false, sync_method: "auto", last_sync_error: null },
        },
        bindings || {}
      ),
    },
    extra || {}
  );
}

test("daemon bridge allows skills routes", () => {
  const allowed = [
    ["GET", "/api/skills"],
    ["GET", "/api/skills?app=claude&query=x"],
    ["GET", "/api/skills/sk-1"],
    ["PUT", "/api/skills/sk-1/bindings", { bindings: { claude: true } }],
    ["POST", "/api/skills/sk-1/sync", {}],
    ["POST", "/api/skills/resync", {}],
    ["PUT", "/api/skills/sync-settings", { sync_method: "copy" }],
    ["GET", "/api/skills/backups"],
    ["POST", "/api/skills/backups/sb-1/restore", {}],
    ["DELETE", "/api/skills/sk-1"],
    ["GET", "/api/skills/repos"],
    ["POST", "/api/skills/repos", { repo: "owner/repo" }],
    ["PUT", "/api/skills/repos/repo-1", { branch: "main" }],
    ["DELETE", "/api/skills/repos/repo-1"],
    ["POST", "/api/skills/repos/repo-1/discover", {}],
    ["POST", "/api/skills/repos/repo-1/install", { path: "skills/a" }],
    ["POST", "/api/skills/install", { zip_base64: "UEs=" }],
    ["POST", "/api/skills/import-local", { app_id: "claude" }],
    ["GET", "/api/skills/local?app=claude"],
    ["POST", "/api/skills/check-updates", {}],
    ["POST", "/api/skills/sk-1/update", {}],
    ["POST", "/api/skills/update-all", {}],
    ["GET", "/api/skills/discover?tab=skills_sh&query=find"],
  ];
  for (const [method, route, body] of allowed) {
    assert.equal(validateDaemonRequest(method, route, body).ok, true, `${method} ${route}`);
  }
  assert.equal(validateDaemonRequest("GET", "/api/skills-other").ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/skills", {}).ok, false);
  assert.equal(validateDaemonRequest("GET", "/api/skills/../secret").ok, false);
});

test("daemon client covers skills routes", async () => {
  const calls = [];
  const bridge = {
    daemonRequest: async (method, route, body) => {
      calls.push({ method, route, body });
      return { ok: true, data: {} };
    },
  };
  const client = createDaemonClient(bridge);
  await client.listSkills("claude", "alpha");
  await client.getSkill("sk-1");
  await client.updateSkillBinding("sk-1", { claude: true });
  await client.syncSkill("sk-1");
  await client.resyncSkills();
  await client.updateSkillSyncSettings({ sync_method: "copy" });
  await client.listSkillBackups();
  await client.restoreSkillBackup("sb-1");
  await client.uninstallSkill("sk-1");
  await client.listSkillRepos();
  await client.createSkillRepo({ repo: "owner/repo" });
  await client.updateSkillRepo("repo-1", { branch: "main" });
  await client.deleteSkillRepo("repo-1");
  await client.discoverSkillRepo("repo-1");
  await client.installSkillRepoSkill("repo-1", "skills/a");
  await client.installSkillRepoSkill("repo-1");
  await client.installSkill({ zip_base64: "UEs=" });
  await client.scanLocalSkills("claude");
  await client.importLocalSkills("claude", ["alpha"]);
  await client.checkSkillUpdates();
  await client.updateSkill("sk-1");
  await client.updateAllSkills();
  await client.searchSkillsRegistry("find");

  assert.deepEqual(
    calls.map((call) => `${call.method} ${call.route}`),
    [
      "GET /api/skills?app=claude&query=alpha",
      "GET /api/skills/sk-1",
      "PUT /api/skills/sk-1/bindings",
      "POST /api/skills/sk-1/sync",
      "POST /api/skills/resync",
      "PUT /api/skills/sync-settings",
      "GET /api/skills/backups",
      "POST /api/skills/backups/sb-1/restore",
      "DELETE /api/skills/sk-1",
      "GET /api/skills/repos",
      "POST /api/skills/repos",
      "PUT /api/skills/repos/repo-1",
      "DELETE /api/skills/repos/repo-1",
      "POST /api/skills/repos/repo-1/discover",
      "POST /api/skills/repos/repo-1/install",
      "POST /api/skills/repos/repo-1/install",
      "POST /api/skills/install",
      "GET /api/skills/local?app=claude",
      "POST /api/skills/import-local",
      "POST /api/skills/check-updates",
      "POST /api/skills/sk-1/update",
      "POST /api/skills/update-all",
      "GET /api/skills/discover?tab=skills_sh&query=find",
    ]
  );
  assert.deepEqual(calls[15].body, {});
  assert.deepEqual(calls[20].body, {});
  for (const call of calls) {
    assert.equal(
      validateDaemonRequest(call.method, call.route, call.body).ok,
      true,
      `${call.method} ${call.route}`
    );
  }
});

test("renderSkillsPage renders settings, matrix, discovery, backups and modals", () => {
  const state = skillsPage.makeSkillsState();
  state.loaded = true;
  state.apps = APPS;
  state.settings = {
    master_location: "center",
    sync_method: "auto",
    master_root: "/home/u/.dearsoft-skills-center/skills",
  };
  state.skills = [
    makeSkill("sk-1", "Alpha Skill", {
      claude: { enabled: true, sync_method: "auto", last_sync_error: null },
      codex: { enabled: false, sync_method: "auto", last_sync_error: "permission denied" },
    }),
  ];
  state.updates = {
    "sk-1": { id: "sk-1", update_available: true, reason: "repo_changed" },
  };
  state.updateCount = 1;
  state.repos = [
    {
      id: "repo-builtin-anthropics-skills",
      repo: "anthropics/skills",
      branch: "main",
      subpath: "",
      enabled: true,
      is_builtin: true,
    },
    {
      id: "repo-1",
      repo: "owner/skills",
      branch: "dev",
      subpath: "skills",
      enabled: true,
      is_builtin: false,
    },
  ];
  state.repoDiscovery = {
    repo_id: "repo-1",
    repo: "owner/skills",
    skills: [{ name: "alpha", path: "skills/alpha" }],
  };
  state.registryResults = [
    { name: "find-skills", description: "Find skills", url: "https://skills.sh/find" },
  ];
  state.localDiscovery = {
    apps: {
      claude: {
        app_id: "claude",
        skills: [
          {
            name: "Local One",
            dir_name: "local-one",
            path: "/home/u/.claude/skills/local-one",
            registered: false,
          },
        ],
      },
    },
  };
  state.backups = [
    { id: "sb-1", skill_name: "alpha", app_id: "claude", path: "/backups/sb-1/claude/alpha", exists: true },
  ];
  const html = skillsPage.renderSkillsPage(state);
  assert.ok(html.includes('data-page="skills"'));
  assert.ok(html.includes("Skills"));
  assert.ok(html.includes('data-role="skills-settings"'));
  assert.ok(html.includes('data-form="skills-settings"'));
  assert.ok(html.includes('name="master_location"'));
  assert.ok(html.includes('name="sync_method"'));
  assert.ok(html.includes('data-action="skills-resync"'));
  assert.ok(html.includes('data-role="skills-matrix"'));
  assert.ok(html.includes('data-skill-id="sk-1"'));
  assert.ok(html.includes("Alpha Skill"));
  assert.ok(html.includes("update"));
  assert.ok(html.includes('data-app-id="claude" checked'));
  assert.ok(html.includes('data-app-id="codex"'));
  assert.ok(html.includes('title="permission denied"'));
  assert.ok(html.includes('data-action="skill-sync"'));
  assert.ok(html.includes('data-action="skill-update"'));
  assert.ok(html.includes('data-action="skill-uninstall"'));
  assert.ok(html.includes('data-role="skills-discovery"'));
  assert.ok(html.includes('data-repo-id="repo-1"'));
  assert.ok(html.includes("builtin"));
  assert.ok(html.includes('data-action="skill-repo-discover"'));
  assert.ok(html.includes('data-action="skill-repo-install-all"'));
  assert.ok(html.includes('data-action="skill-repo-edit"'));
  assert.ok(html.includes('data-action="skill-repo-delete"'));
  assert.ok(html.includes('data-discovered-skill="alpha"'));
  assert.ok(html.includes('data-action="skill-repo-install"'));
  assert.ok(html.includes('data-form="skill-registry-search"'));
  assert.ok(html.includes("find-skills"));
  assert.ok(html.includes('data-action="skill-local-scan"'));
  assert.ok(html.includes('data-local-skill="local-one"'));
  assert.ok(html.includes('data-action="skill-local-import"'));
  assert.ok(html.includes('data-action="skill-zip-open"'));
  assert.ok(html.includes('data-role="skills-backups"'));
  assert.ok(html.includes('data-backup-id="sb-1"'));
  assert.ok(html.includes('data-action="skill-backup-restore"'));

  state.repoForm = {
    mode: "create",
    repo: "",
    branch: "main",
    subpath: "",
    enabled: true,
    error: "Repository is required.",
  };
  state.zipOpen = true;
  state.zipError = "Choose a ZIP file or paste base64 data.";
  const modalHtml = skillsPage.renderSkillsPage(state);
  assert.ok(modalHtml.includes('data-form="skill-repo-editor"'));
  assert.ok(modalHtml.includes("Repository is required."));
  assert.ok(modalHtml.includes('data-form="skill-zip-install"'));
  assert.ok(modalHtml.includes("Choose a ZIP file or paste base64 data."));
  assert.ok(modalHtml.includes('name="zip_base64"'));
});

test("Skills controller loads, binds, filters, updates, discovers and manages repos", async () => {
  let skills = [
    makeSkill("sk-1", "Alpha Skill"),
  ];
  let repos = [
    {
      id: "repo-1",
      repo: "owner/skills",
      branch: "main",
      subpath: "skills",
      enabled: true,
      is_builtin: false,
    },
  ];
  let settings = {
    master_location: "center",
    sync_method: "auto",
    master_root: "/home/u/.dearsoft-skills-center/skills",
  };
  let backups = [
    { id: "sb-1", skill_name: "alpha", app_id: "claude", path: "/backups/sb-1/claude/alpha", exists: true },
  ];
  const calls = [];
  const client = {
    listSkills: async (appId, query) => {
      calls.push({ name: "listSkills", args: [appId, query] });
      return {
        ok: true,
        data: {
          skills,
          apps: APPS,
          settings,
          backups,
        },
      };
    },
    listSkillRepos: async () => {
      calls.push({ name: "listSkillRepos", args: [] });
      return { ok: true, data: { repos } };
    },
    updateSkillBinding: async (id, bindings) => {
      calls.push({ name: "updateSkillBinding", args: [id, bindings] });
      return {
        ok: true,
        data: {
          ok: true,
          bindings: {},
          sync: { ok: true },
          skill: skills.find((item) => item.id === id),
        },
      };
    },
    syncSkill: async (id) => {
      calls.push({ name: "syncSkill", args: [id] });
      return { ok: true, data: { ok: true, results: {} } };
    },
    resyncSkills: async () => {
      calls.push({ name: "resyncSkills", args: [] });
      return { ok: true, data: { ok: true, results: {} } };
    },
    updateSkillSyncSettings: async (payload) => {
      calls.push({ name: "updateSkillSyncSettings", args: [payload] });
      settings = Object.assign({}, settings, payload);
      return { ok: true, data: settings };
    },
    restoreSkillBackup: async (id) => {
      calls.push({ name: "restoreSkillBackup", args: [id] });
      return { ok: true, data: { ok: true, backup_id: id } };
    },
    uninstallSkill: async (id) => {
      calls.push({ name: "uninstallSkill", args: [id] });
      skills = skills.filter((item) => item.id !== id);
      return { ok: true, data: { ok: true, id } };
    },
    createSkillRepo: async (payload) => {
      calls.push({ name: "createSkillRepo", args: [payload] });
      const created = {
        id: "repo-2",
        repo: payload.repo,
        branch: payload.branch,
        subpath: payload.subpath,
        enabled: payload.enabled,
        is_builtin: false,
      };
      repos = repos.concat([created]);
      return { ok: true, data: { ok: true, repo: created } };
    },
    updateSkillRepo: async (id, payload) => {
      calls.push({ name: "updateSkillRepo", args: [id, payload] });
      repos = repos.map((item) =>
        item.id === id ? Object.assign({}, item, payload) : item
      );
      return { ok: true, data: { ok: true, repo: repos.find((item) => item.id === id) } };
    },
    deleteSkillRepo: async (id) => {
      calls.push({ name: "deleteSkillRepo", args: [id] });
      repos = repos.filter((item) => item.id !== id);
      return { ok: true, data: { ok: true, id } };
    },
    discoverSkillRepo: async (id) => {
      calls.push({ name: "discoverSkillRepo", args: [id] });
      return {
        ok: true,
        data: {
          repo_id: id,
          repo: "owner/skills",
          skills: [{ name: "alpha", path: "skills/alpha" }],
        },
      };
    },
    installSkillRepoSkill: async (repoId, path, name) => {
      calls.push({ name: "installSkillRepoSkill", args: [repoId, path, name] });
      return {
        ok: true,
        data: { ok: true, skill: makeSkill("sk-2", "Repo Skill"), created: [{}], count: 1 },
      };
    },
    installSkill: async (payload) => {
      calls.push({ name: "installSkill", args: [payload] });
      return { ok: true, data: { ok: true, count: 1, created: [makeSkill("sk-zip", "Zip Skill")] } };
    },
    scanLocalSkills: async (appId) => {
      calls.push({ name: "scanLocalSkills", args: [appId] });
      return {
        ok: true,
        data: {
          apps: {
            claude: {
              app_id: "claude",
              skills: [
                {
                  name: "Local One",
                  dir_name: "local-one",
                  path: "/home/u/.claude/skills/local-one",
                  registered: false,
                },
              ],
            },
          },
        },
      };
    },
    importLocalSkills: async (appId, names) => {
      calls.push({ name: "importLocalSkills", args: [appId, names] });
      return { ok: true, data: { ok: true, created: [makeSkill("sk-local", "Local One")] } };
    },
    checkSkillUpdates: async () => {
      calls.push({ name: "checkSkillUpdates", args: [] });
      return {
        ok: true,
        data: {
          ok: true,
          update_count: 1,
          updates: [{ id: "sk-1", update_available: true, reason: "repo_changed" }],
        },
      };
    },
    updateSkill: async (id) => {
      calls.push({ name: "updateSkill", args: [id] });
      return { ok: true, data: { ok: true, updated: true, reason: "repo_updated" } };
    },
    updateAllSkills: async () => {
      calls.push({ name: "updateAllSkills", args: [] });
      return { ok: true, data: { ok: true, updated: [{ id: "sk-1" }] } };
    },
    searchSkillsRegistry: async (query) => {
      calls.push({ name: "searchSkillsRegistry", args: [query] });
      return {
        ok: true,
        data: {
          ok: true,
          results: [{ name: "find-skills", description: "Find skills", url: "https://skills.sh/find" }],
        },
      };
    },
  };
  const root = makeRoot();
  const page = skillsPage.createSkillsPage({ root, client });
  await page.show();
  await flush();
  assert.ok(root.innerHTML.includes('data-skill-id="sk-1"'));
  assert.deepEqual(calls[0], { name: "listSkills", args: [null, ""] });
  assert.deepEqual(calls[1], { name: "listSkillRepos", args: [] });

  root.handlers.change({
    target: {
      dataset: { action: "skill-toggle-binding", skillId: "sk-1", appId: "codex" },
      checked: true,
      getAttribute: () => "",
    },
  });
  await flush();
  assert.deepEqual(
    calls.find((call) => call.name === "updateSkillBinding").args,
    ["sk-1", { codex: true }]
  );

  root.handlers.submit({
    target: formWith({ form: "skills-filter" }, { app: "claude", query: "alpha" }),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(
    calls.filter((call) => call.name === "listSkills").pop().args,
    ["claude", "alpha"]
  );

  root.handlers.submit({
    target: formWith(
      { form: "skills-settings" },
      { master_location: "agents", sync_method: "copy" }
    ),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(
    calls.find((call) => call.name === "updateSkillSyncSettings").args,
    [{ master_location: "agents", sync_method: "copy" }]
  );

  clickAction(root, { action: "skills-resync" });
  await flush();
  assert.ok(calls.some((call) => call.name === "resyncSkills"));

  clickAction(root, { action: "skills-check-updates" });
  await flush();
  assert.ok(root.innerHTML.includes("update"));
  assert.ok(root.innerHTML.includes("1 skill update(s) available"));
  clickAction(root, { action: "skills-update-all" });
  await flush();
  assert.ok(calls.some((call) => call.name === "updateAllSkills"));

  clickAction(root, { action: "skill-sync", skillId: "sk-1" });
  await flush();
  assert.deepEqual(calls.find((call) => call.name === "syncSkill").args, ["sk-1"]);
  clickAction(root, { action: "skill-update", skillId: "sk-1" });
  await flush();
  assert.deepEqual(calls.find((call) => call.name === "updateSkill").args, ["sk-1"]);

  clickAction(root, { action: "skill-repo-new" });
  assert.ok(root.innerHTML.includes('data-form="skill-repo-editor"'));
  root.handlers.submit({
    target: formWith(
      { form: "skill-repo-editor" },
      { repo: "owner/new", branch: "main", subpath: "skills", enabled: true }
    ),
    preventDefault() {},
  });
  await flush();
  assert.equal(calls.find((call) => call.name === "createSkillRepo").args[0].repo, "owner/new");
  assert.ok(root.innerHTML.includes('data-repo-id="repo-2"'));

  clickAction(root, { action: "skill-repo-edit", repoId: "repo-1" });
  root.handlers.submit({
    target: formWith(
      { form: "skill-repo-editor" },
      { repo: "owner/skills", branch: "dev", subpath: "skills", enabled: false }
    ),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(
    calls.find((call) => call.name === "updateSkillRepo").args,
    ["repo-1", { repo: "owner/skills", branch: "dev", subpath: "skills", enabled: false }]
  );

  clickAction(root, { action: "skill-repo-discover", repoId: "repo-1" });
  await flush();
  assert.ok(root.innerHTML.includes('data-discovered-skill="alpha"'));
  clickAction(root, { action: "skill-repo-install", repoId: "repo-1", path: "skills/alpha" });
  await flush();
  assert.equal(calls.find((call) => call.name === "installSkillRepoSkill").args[0], "repo-1");
  assert.equal(calls.find((call) => call.name === "installSkillRepoSkill").args[1], "skills/alpha");
  clickAction(root, { action: "skill-repo-install-all", repoId: "repo-1" });
  await flush();

  clickAction(root, { action: "skill-local-scan" });
  await flush();
  assert.ok(root.innerHTML.includes('data-local-skill="local-one"'));
  clickAction(root, { action: "skill-local-import", appId: "claude", dirName: "local-one" });
  await flush();
  assert.deepEqual(
    calls.find((call) => call.name === "importLocalSkills").args,
    ["claude", ["local-one"]]
  );

  root.handlers.submit({
    target: formWith({ form: "skill-registry-search" }, { query: "find" }),
    preventDefault() {},
  });
  await flush();
  assert.equal(calls.find((call) => call.name === "searchSkillsRegistry").args[0], "find");
  assert.ok(root.innerHTML.includes("find-skills"));

  clickAction(root, { action: "skill-zip-open" });
  assert.ok(root.innerHTML.includes('data-form="skill-zip-install"'));
  root.handlers.submit({
    target: formWith(
      { form: "skill-zip-install" },
      { filename: "bundle.zip", zip_base64: "UEsDBA==" }
    ),
    preventDefault() {},
  });
  await flush();
  assert.deepEqual(
    calls.find((call) => call.name === "installSkill").args[0],
    { zip_base64: "UEsDBA==", filename: "bundle.zip" }
  );

  clickAction(root, { action: "skill-backup-restore", backupId: "sb-1" });
  assert.ok(root.innerHTML.includes("Confirm restore"));
  clickAction(root, { action: "skill-backup-restore", backupId: "sb-1" });
  await flush();
  assert.deepEqual(
    calls.find((call) => call.name === "restoreSkillBackup").args,
    ["sb-1"]
  );

  clickAction(root, { action: "skill-uninstall", skillId: "sk-1" });
  assert.ok(root.innerHTML.includes("Confirm uninstall"));
  clickAction(root, { action: "skill-uninstall", skillId: "sk-1" });
  await flush();
  assert.deepEqual(calls.find((call) => call.name === "uninstallSkill").args, ["sk-1"]);
  assert.ok(!root.innerHTML.includes('data-skill-id="sk-1"'));

  clickAction(root, { action: "skill-repo-delete", repoId: "repo-2" });
  assert.ok(root.innerHTML.includes("Confirm delete"));
  clickAction(root, { action: "skill-repo-delete", repoId: "repo-2" });
  await flush();
  assert.deepEqual(calls.find((call) => call.name === "deleteSkillRepo").args, ["repo-2"]);
});

test("Skills renderer sources pass node syntax checks", () => {
  for (const file of [
    path.join(SRC_DIR, "shell", "skills_page.js"),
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
    console.log(`renderer skills UI tests: ${passed} passed`);
  }
})();
