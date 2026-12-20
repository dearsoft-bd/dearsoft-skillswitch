"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const SRC_DIR = path.join(APP_DIR, "renderer", "src", "shell");

const onboarding = require(path.join(SRC_DIR, "onboarding.js"));
const { createSidebar } = require(path.join(SRC_DIR, "sidebar.js"));

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

function makeStorage(initial) {
  const items = Object.assign({}, initial || {});
  return {
    items,
    getItem: (key) => (Object.prototype.hasOwnProperty.call(items, key) ? items[key] : null),
    setItem: (key, value) => {
      items[key] = String(value);
    },
  };
}

function makeRoot() {
  return {
    innerHTML: "",
    listeners: {},
    addEventListener(type, fn) {
      this.listeners[type] = fn;
    },
  };
}

function actionEvent(action) {
  const button = {
    dataset: { onboardingAction: action },
    getAttribute(name) {
      return name === "data-onboarding-action" ? action : "";
    },
  };
  return {
    target: {
      closest(selector) {
        return selector === "[data-onboarding-action]" ? button : null;
      },
    },
    preventDefault() {},
  };
}

test("storage helpers tolerate failures and track onboarding/whats-new", () => {
  const storage = makeStorage();
  assert.equal(onboarding.needsOnboarding(storage), true);
  assert.equal(onboarding.markOnboardingDone(storage), true);
  assert.equal(storage.items[onboarding.ONBOARDING_KEY], "done");
  assert.equal(onboarding.needsOnboarding(storage), false);

  assert.equal(onboarding.needsWhatsNew(storage, ""), false);
  assert.equal(onboarding.needsWhatsNew(storage, "1.8.2"), true);
  assert.equal(onboarding.markWhatsNewSeen(storage, "1.8.2"), true);
  assert.equal(onboarding.needsWhatsNew(storage, "1.8.2"), false);
  assert.equal(onboarding.needsWhatsNew(storage, "1.9.0"), true);
  assert.equal(onboarding.markWhatsNewSeen(storage, ""), false);

  const broken = {
    getItem() {
      throw new Error("blocked");
    },
    setItem() {
      throw new Error("blocked");
    },
  };
  assert.equal(onboarding.needsOnboarding(broken), true);
  assert.equal(onboarding.markOnboardingDone(broken), false);
  assert.equal(onboarding.markWhatsNewSeen(broken, "1.8.2"), false);
  assert.equal(onboarding.latestRelease("1.8.2").version, "1.8.2");
  assert.equal(onboarding.latestRelease("9.9.9").version, "1.8.2");
  assert.equal(onboarding.latestRelease("").version, "1.8.2");
});

test("welcome and what's new markup render expected actions", () => {
  const welcome = onboarding.renderOnboardingMarkup();
  assert.ok(welcome.includes("DearSoft Skill Switch"));
  assert.ok(welcome.includes('data-onboarding-action="settings"'));
  assert.ok(welcome.includes('data-onboarding-action="whats-new"'));
  assert.ok(welcome.includes('data-onboarding-action="start"'));
  assert.ok(welcome.includes("Connect the local daemon once"));
  assert.ok(welcome.includes("MCP, Prompts, Skills"));

  const notes = onboarding.renderWhatsNewMarkup({
    version: "1.9.0",
    title: "Test <release>",
    items: ["Item one & two", "Item two"],
  });
  assert.ok(notes.includes("Version 1.9.0"));
  assert.ok(notes.includes("Test &lt;release&gt;"));
  assert.ok(notes.includes("Item one &amp; two"));
  assert.ok(notes.includes('data-onboarding-action="whats-new-close"'));
  assert.equal(onboarding.renderWhatsNewMarkup(null).includes("Version 1.8.2"), true);
});

test("controller boot shows welcome once, then what's-new once per version", () => {
  const storage = makeStorage();
  const root = makeRoot();
  const navigated = [];
  const controller = onboarding.createOnboardingController({
    storage,
    root,
    navigate: (href) => navigated.push(href),
  });
  assert.equal(controller.boot("1.8.2"), "welcome");
  assert.equal(controller.getMode(), "welcome");
  assert.ok(root.innerHTML.includes("DearSoft Skill Switch"));
  assert.equal(typeof root.listeners.click, "function");

  assert.equal(controller.handleClick(actionEvent("settings")), true);
  assert.deepEqual(navigated, ["#/settings"]);
  assert.equal(storage.items[onboarding.ONBOARDING_KEY], "done");
  assert.equal(storage.items[onboarding.WHATS_NEW_KEY], "1.8.2");
  assert.equal(controller.getMode(), null);
  assert.equal(root.innerHTML, "");

  assert.equal(controller.boot("1.8.2"), null);
  assert.equal(controller.getMode(), null);

  assert.equal(controller.boot("1.9.0"), "whats-new");
  assert.equal(controller.getMode(), "whats-new");
  assert.ok(root.innerHTML.includes("Version 1.8.2"));
  assert.equal(controller.handleClick(actionEvent("whats-new-close")), true);
  assert.equal(storage.items[onboarding.WHATS_NEW_KEY], "1.9.0");
  assert.equal(controller.getMode(), null);
  assert.equal(controller.boot("1.9.0"), null);

  assert.equal(controller.handleClick({ target: null }), false);
});

test("welcome dialog can open what's new and start dismisses", () => {
  const storage = makeStorage();
  const root = makeRoot();
  const controller = onboarding.createOnboardingController({ storage, root, version: "1.8.2" });
  controller.showWelcome();
  assert.equal(controller.handleClick(actionEvent("whats-new")), true);
  assert.equal(controller.getMode(), "whats-new");
  assert.equal(controller.handleClick(actionEvent("whats-new-close")), true);
  assert.equal(storage.items[onboarding.WHATS_NEW_KEY], "1.8.2");
  assert.equal(storage.items[onboarding.ONBOARDING_KEY], undefined);
  assert.equal(controller.boot("1.8.2"), "welcome");
  assert.equal(controller.handleClick(actionEvent("start")), true);
  assert.equal(controller.getMode(), null);
  assert.equal(storage.items[onboarding.ONBOARDING_KEY], "done");

  controller.showWhatsNew();
  assert.equal(controller.getMode(), "whats-new");
  assert.equal(controller.getVersion(), "1.8.2");
});

test("sidebar exposes What's new action and wired shell passes syntax checks", () => {
  const actions = [];
  const root = { innerHTML: "", listeners: {}, addEventListener(t, fn) { this.listeners[t] = fn; } };
  const sidebar = createSidebar({ root, onAction: (action) => actions.push(action) });
  sidebar.mount({ name: "dashboard" });
  assert.ok(root.innerHTML.includes('data-sidebar-action="whats-new"'));
  const button = { dataset: { sidebarAction: "whats-new" } };
  sidebar.handleClick({
    target: {
      closest(selector) {
        return selector === "[data-sidebar-action]" ? button : null;
      },
    },
    preventDefault() {},
  });
  assert.deepEqual(actions, ["whats-new"]);

  const appSource = fs.readFileSync(path.join(SRC_DIR, "app.js"), "utf8");
  assert.ok(appSource.includes('require("./onboarding")'));
  assert.ok(appSource.includes("createOnboardingController"));
  assert.ok(appSource.includes("onboarding: onboardingController"));
  assert.ok(appSource.includes("data-sidebar-action") === false);
  assert.ok(appSource.includes("whats-new"));
  const css = fs.readFileSync(path.join(APP_DIR, "renderer", "shell.css"), "utf8");
  assert.ok(css.includes(".onboarding-card"));
  assert.ok(css.includes(".sidebar-whatsnew"));
  for (const file of [
    path.join(SRC_DIR, "onboarding.js"),
    path.join(SRC_DIR, "sidebar.js"),
    path.join(SRC_DIR, "app.js"),
  ]) {
    const result = spawnSync(process.execPath, ["--check", file], { encoding: "utf8" });
    assert.equal(result.status, 0, `${file}: ${result.stderr}`);
  }
});

(async () => {
  let failed = 0;
  for (const t of tests) {
    let timer = null;
    try {
      const timeout = new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error("test timeout")), 5000);
      });
      await Promise.race([t.fn(), timeout]);
      console.log(`ok - ${t.name}`);
    } catch (error) {
      failed += 1;
      console.error(`FAIL - ${t.name}`);
      console.error(error && error.stack ? error.stack : error);
    } finally {
      if (timer) clearTimeout(timer);
    }
  }
  if (failed) process.exit(1);
  console.log(`${tests.length} onboarding tests passed`);
})();
