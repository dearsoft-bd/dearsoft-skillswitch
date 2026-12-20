"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const RENDERER_DIR = path.join(APP_DIR, "renderer");
const SRC_DIR = path.join(RENDERER_DIR, "src");
const BUILD_SCRIPT = path.join(APP_DIR, "scripts", "build-renderer.cjs");

const { DEFAULT_APPS, PAGES } = require(path.join(SRC_DIR, "shell", "routes.js"));
const { normalizeHashInput, parseRoute, createRouter } = require(path.join(SRC_DIR, "shell", "router.js"));
const {
  buildSidebarModel,
  renderSidebarMarkup,
  createSidebar,
} = require(path.join(SRC_DIR, "shell", "sidebar.js"));
const {
  describeRoute,
  renderPlaceholderMarkup,
  createPageHost,
} = require(path.join(SRC_DIR, "shell", "pages.js"));

let passed = 0;
function test(name, fn) {
  try {
    fn();
    passed += 1;
  } catch (error) {
    console.error(`FAIL: ${name}`);
    console.error(error && error.stack ? error.stack : error);
    process.exitCode = 1;
  }
}

test("legacy dashboard source preserved", () => {
  const legacy = path.join(SRC_DIR, "legacy", "dashboard.js");
  assert.ok(fs.existsSync(legacy), "legacy dashboard.js missing");
  const text = fs.readFileSync(legacy, "utf8");
  assert.ok(text.includes("window.skillSwitch.snapshot"), "legacy dashboard content looks wrong");
});

test("routes expose 19 apps and global pages", () => {
  assert.equal(DEFAULT_APPS.length, 19);
  assert.equal(new Set(DEFAULT_APPS.map((app) => app.id)).size, 19);
  for (const id of ["claude", "claude-desktop", "codex", "gemini", "opencode", "agy", "qoder"]) {
    assert.ok(DEFAULT_APPS.some((app) => app.id === id), `missing app ${id}`);
  }
  const pageIds = PAGES.map((page) => page.id);
  for (const id of ["dashboard", "mcp", "prompts", "skills", "sessions", "accounts", "usage", "plugins", "tools", "settings"]) {
    assert.ok(pageIds.includes(id), `missing page ${id}`);
  }
  for (const app of DEFAULT_APPS) assert.ok(app.label);
});

test("parseRoute handles new and legacy hashes", () => {
  assert.equal(parseRoute("").name, "dashboard");
  const dashboard = parseRoute("#dashboard");
  assert.equal(dashboard.name, "dashboard");
  assert.equal(dashboard.legacyHash, null);
  const legacy = parseRoute("#providerRouting");
  assert.equal(legacy.name, "dashboard");
  assert.equal(legacy.legacyHash, "providerRouting");
  assert.equal(parseRoute("#configurationSnapshots").name, "dashboard");
  assert.equal(parseRoute("#usage").legacyHash, "usage");

  const app = parseRoute("#/app/claude");
  assert.deepEqual([app.name, app.appId, app.href], ["app", "claude", "#/app/claude"]);
  assert.equal(parseRoute("#/app/foo%20bar").appId, "foo bar");

  const page = parseRoute("#/mcp");
  assert.deepEqual([page.name, page.pageId, page.href], ["page", "mcp", "#/mcp"]);
  assert.equal(parseRoute("#/settings").pageId, "settings");
  assert.equal(parseRoute("#/does-not-exist").name, "not-found");

  assert.equal(normalizeHashInput("mcp"), "#mcp");
  assert.equal(normalizeHashInput("#/mcp"), "#/mcp");
  assert.equal(normalizeHashInput(""), "#/dashboard");
});

test("router navigates and reacts to hashchange", () => {
  let hash = "#/dashboard";
  let replaceFlag = null;
  const listeners = {};
  const events = [];
  const fakeWin = {
    addEventListener(type, fn) { listeners[type] = fn; },
    removeEventListener(type) { delete listeners[type]; },
  };
  const router = createRouter({
    getHash: () => hash,
    setHash: (next, replace) => { hash = next; replaceFlag = Boolean(replace); },
    onChange: (route, meta) => events.push({ route, meta }),
    win: fakeWin,
  });
  router.start();
  assert.equal(events.length, 1);
  assert.equal(events[0].route.name, "dashboard");
  assert.equal(events[0].meta.source, "start");
  assert.equal(typeof listeners.hashchange, "function");

  router.navigate("#/mcp");
  assert.equal(hash, "#/mcp");
  assert.equal(replaceFlag, false);
  assert.equal(events[events.length - 1].route.pageId, "mcp");
  assert.equal(events[events.length - 1].meta.source, "navigate");

  router.navigate("app/codex");
  assert.equal(hash, "#app/codex");
  assert.equal(events[events.length - 1].route.name, "not-found");

  router.navigate("#/app/codex", { replace: true });
  assert.equal(hash, "#/app/codex");
  assert.equal(replaceFlag, true);
  assert.equal(events[events.length - 1].route.appId, "codex");

  hash = "#/settings";
  listeners.hashchange();
  assert.equal(events[events.length - 1].route.pageId, "settings");
  assert.equal(events[events.length - 1].meta.source, "hash");
  assert.equal(router.current().pageId, "settings");

  router.stop();
  assert.equal(listeners.hashchange, undefined);
  hash = "#/mcp";
  assert.equal(router.resolve().pageId, "mcp");
  assert.equal(router.current().pageId, "settings");
});

test("sidebar model marks active route and hides apps", () => {
  const model = buildSidebarModel({
    route: parseRoute("#/mcp"),
    apps: DEFAULT_APPS,
    hiddenApps: ["qoder"],
  });
  assert.equal(model.primary.length, 1);
  assert.equal(model.primary[0].active, false);
  const mcp = model.global.find((page) => page.id === "mcp");
  assert.ok(mcp && mcp.active === true);
  assert.equal(model.apps.length, 18);
  assert.ok(!model.apps.some((app) => app.id === "qoder"));
  assert.equal(model.bottom.length, 2);

  const activeApp = buildSidebarModel({
    route: parseRoute("#/app/claude"),
    apps: DEFAULT_APPS,
  });
  assert.equal(activeApp.apps.find((app) => app.id === "claude").active, true);
  assert.equal(activeApp.global.filter((page) => page.active).length, 0);

  const html = renderSidebarMarkup(model);
  assert.ok(html.includes('data-route-href="#/mcp"'));
  assert.ok(html.includes('aria-current="page"'));
  assert.ok(html.includes('class="sidebar-badge">M3</span>'));
  assert.ok(html.includes('data-group="apps"'));
});

test("sidebar escapes untrusted labels", () => {
  const model = buildSidebarModel({
    route: parseRoute("#/dashboard"),
    apps: [{ id: "x", label: '<img src=x onerror="alert(1)">' }],
  });
  const html = renderSidebarMarkup(model);
  // The brand icon is the only legitimate <img>; the app label must stay escaped.
  assert.equal((html.match(/<img/g) || []).length, 1);
  assert.ok(html.includes('src="assets/icon.png"'));
  assert.ok(!html.includes("<img src=x"));
  assert.ok(!html.includes('onerror="alert(1)">'));
  assert.ok(html.includes("&lt;img"));
});

test("createSidebar mounts, renders and navigates", () => {
  const root = {
    innerHTML: "",
    listeners: {},
    addEventListener(type, fn) { this.listeners[type] = fn; },
    removeEventListener(type) { delete this.listeners[type]; },
  };
  let navigated = null;
  const sidebar = createSidebar({
    root,
    onNavigate: (href) => { navigated = href; },
    getApps: () => DEFAULT_APPS,
    getHiddenApps: () => [],
    getPages: () => PAGES,
  });
  sidebar.mount(parseRoute("#/mcp"));
  assert.ok(root.innerHTML.includes('aria-current="page"'));
  assert.equal(typeof root.listeners.click, "function");

  let prevented = false;
  sidebar.handleClick({
    target: {
      closest: (selector) => (selector === "a[data-route-href]"
        ? { dataset: { routeHref: "#/app/codex" }, getAttribute: () => "#/app/codex" }
        : null),
    },
    preventDefault: () => { prevented = true; },
  });
  assert.equal(prevented, true);
  assert.equal(navigated, "#/app/codex");
  sidebar.destroy();
  assert.equal(root.listeners.click, undefined);
});

test("describeRoute and placeholder markup", () => {
  assert.equal(describeRoute(parseRoute("#/dashboard")).kind, "dashboard");
  const appInfo = describeRoute(parseRoute("#/app/claude"), { apps: DEFAULT_APPS, pages: PAGES });
  assert.equal(appInfo.title, "Claude Code");
  assert.equal(appInfo.badge, "M1");
  const pageInfo = describeRoute(parseRoute("#/mcp"), { pages: PAGES, apps: DEFAULT_APPS });
  assert.equal(pageInfo.title, "MCP");
  assert.equal(pageInfo.badge, "M3");
  assert.equal(pageInfo.eyebrow, "Extension");
  assert.equal(describeRoute(parseRoute("#/nope")).title, "Page not found");

  const markup = renderPlaceholderMarkup(pageInfo, parseRoute("#/mcp"));
  assert.ok(markup.includes("<h2>MCP</h2>"));
  assert.ok(markup.includes("M3"));
  assert.ok(markup.includes('href="#/dashboard"'));
  const escaped = renderPlaceholderMarkup(
    { kind: "page", title: "<b>bad</b>", eyebrow: "x", description: "<script>", badge: "", milestone: "" },
    { pageId: "x" }
  );
  assert.ok(!escaped.includes("<b>bad</b>"));
  assert.ok(escaped.includes("&lt;b&gt;bad&lt;/b&gt;"));
});

test("page host switches dashboard and placeholder views", () => {
  function makeEl() {
    return {
      hidden: false,
      innerHTML: "",
      listeners: {},
      classList: { toggle() {} },
      addEventListener(type, fn) { this.listeners[type] = fn; },
    };
  }
  const dashboardEl = makeEl();
  const pageEl = makeEl();
  let navigated = null;
  const host = createPageHost({
    dashboardEl,
    pageEl,
    onNavigate: (href) => { navigated = href; },
    getPages: () => PAGES,
    getApps: () => DEFAULT_APPS,
  });

  host.show(parseRoute("#/dashboard"));
  assert.equal(dashboardEl.hidden, false);
  assert.equal(pageEl.hidden, true);

  const info = host.show(parseRoute("#/mcp"));
  assert.equal(info.title, "MCP");
  assert.equal(dashboardEl.hidden, true);
  assert.equal(pageEl.hidden, false);
  assert.ok(pageEl.innerHTML.includes("MCP"));
  assert.equal(typeof pageEl.listeners.click, "function");

  host.handleClick({
    target: {
      closest: () => ({ dataset: { routeHref: "#/dashboard" }, getAttribute: () => "#/dashboard" }),
    },
    preventDefault() {},
  });
  assert.equal(navigated, "#/dashboard");

  host.show(parseRoute("#/dashboard"));
  assert.equal(dashboardEl.hidden, false);
  assert.equal(pageEl.hidden, true);
});

test("build script produces a valid classic bundle", () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "dss-renderer-"));
  try {
    const out = path.join(tmpDir, "app.js");
    let res = spawnSync(process.execPath, [BUILD_SCRIPT, "--renderer-dir", RENDERER_DIR, "--out", out], {
      encoding: "utf8",
    });
    assert.equal(res.status, 0, res.stderr || res.stdout);
    const bundle = fs.readFileSync(out, "utf8");
    assert.ok(bundle.includes("Do not edit directly"));
    assert.ok(bundle.includes('"main.js"'));
    assert.ok(bundle.includes('"legacy/dashboard.js"'));
    assert.ok(bundle.includes('"shell/router.js"'));
    assert.ok(bundle.includes('"shell/app.js"'));

    res = spawnSync(process.execPath, ["--check", out], { encoding: "utf8" });
    assert.equal(res.status, 0, res.stderr);

    res = spawnSync(process.execPath, [BUILD_SCRIPT, "--renderer-dir", RENDERER_DIR, "--out", out, "--check"], {
      encoding: "utf8",
    });
    assert.equal(res.status, 0, res.stderr || res.stdout);

    fs.appendFileSync(out, "\n// stale\n");
    res = spawnSync(process.execPath, [BUILD_SCRIPT, "--renderer-dir", RENDERER_DIR, "--out", out, "--check"], {
      encoding: "utf8",
    });
    assert.equal(res.status, 1);

    for (const file of ["main.js", "shell/app.js", "shell/routes.js", "shell/router.js", "shell/sidebar.js", "shell/pages.js"]) {
      const check = spawnSync(process.execPath, ["--check", path.join(SRC_DIR, file)], { encoding: "utf8" });
      assert.equal(check.status, 0, `${file}: ${check.stderr}`);
    }
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

if (!process.exitCode) {
  console.log(`renderer shell tests: ${passed} passed`);
}
