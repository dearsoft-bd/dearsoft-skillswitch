"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const RENDERER_DIR = path.join(APP_DIR, "renderer");
const SRC_DIR = path.join(RENDERER_DIR, "src");

const theme = require(path.join(SRC_DIR, "shell", "theme.js"));
const i18n = require(path.join(SRC_DIR, "shell", "i18n.js"));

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
    removeItem: (key) => {
      delete items[key];
    },
  };
}

function makeDoc() {
  const nodes = { "[data-i18n]": [], "[data-i18n-placeholder]": [], "[data-i18n-title]": [] };
  const attrs = {};
  return {
    _nodes: nodes,
    _attrs: attrs,
    documentElement: {
      lang: "",
      style: {},
      setAttribute(name, value) {
        attrs[name] = value;
      },
    },
    body: { dataset: {} },
    querySelectorAll(selector) {
      return nodes[selector] || [];
    },
  };
}

function makeNode(attr, key) {
  const node = {
    textContent: "",
    attrs: {},
    getAttribute(name) {
      return name === attr ? key : "";
    },
    setAttribute(name, value) {
      this.attrs[name] = value;
    },
  };
  return node;
}

test("Theme normalization, resolution and applyTheme", () => {
  assert.deepEqual(
    theme.THEMES.map((item) => item.id),
    ["system", "dark", "light"]
  );
  assert.equal(theme.normalizeTheme("DARK"), "dark");
  assert.equal(theme.normalizeTheme(" light "), "light");
  assert.equal(theme.normalizeTheme("neon"), "system");
  assert.equal(theme.normalizeTheme(null), "system");
  assert.equal(theme.resolveTheme("dark", false), "dark");
  assert.equal(theme.resolveTheme("light", true), "light");
  assert.equal(theme.resolveTheme("system", true), "dark");
  assert.equal(theme.resolveTheme("system", false), "light");
  const doc = makeDoc();
  assert.equal(theme.applyTheme("light", doc), "light");
  assert.equal(doc._attrs["data-theme"], "light");
  assert.equal(doc.documentElement.style.colorScheme, "light");
  assert.equal(doc.body.dataset.theme, "light");
  assert.equal(theme.applyTheme("system", doc), "dark");
  assert.equal(doc._attrs["data-theme"], "dark");
});

test("Theme controller persists, follows media changes and notifies", () => {
  const storage = makeStorage({ "dss.theme": "light" });
  const doc = makeDoc();
  let mediaHandler = null;
  let removed = null;
  const mq = {
    matches: true,
    addEventListener(type, fn) {
      assert.equal(type, "change");
      mediaHandler = fn;
    },
    removeEventListener(type, fn) {
      assert.equal(type, "change");
      removed = fn;
    },
  };
  const win = {
    localStorage: storage,
    matchMedia: (query) => {
      assert.equal(query, "(prefers-color-scheme: dark)");
      return mq;
    },
  };
  const events = [];
  const controller = theme.createThemeController({
    window: win,
    document: doc,
    onChange: (detail) => events.push(detail),
  });
  assert.equal(controller.getTheme(), "light");
  assert.equal(controller.getResolved(), "light");
  assert.equal(doc._attrs["data-theme"], "light");

  const unsubscribe = controller.onChange((detail) => events.push({ listener: detail.theme }));
  assert.equal(controller.setTheme("dark"), "dark");
  assert.equal(storage.items["dss.theme"], "dark");
  assert.equal(doc._attrs["data-theme"], "dark");
  assert.equal(events.length, 2);

  mq.matches = false;
  controller.setTheme("system");
  assert.equal(doc._attrs["data-theme"], "light");
  const before = events.length;
  mediaHandler();
  assert.equal(events.length, before + 2);
  assert.equal(events[events.length - 1].resolved, "light");

  unsubscribe();
  controller.setTheme("dark");
  assert.equal(events[events.length - 1].listener, undefined);
  controller.destroy();
  assert.equal(removed, mediaHandler);
});

test("i18n language catalog, fallback, interpolation and labels", () => {
  assert.deepEqual(
    i18n.LANGUAGES.map((item) => item.id),
    ["en", "zh", "ja", "ko", "de", "es", "fr", "ru", "bn"]
  );
  for (const language of i18n.LANGUAGES) {
    assert.ok(i18n.MESSAGES[language.id], language.id);
    assert.equal(typeof i18n.MESSAGES[language.id]["common.save"], "string");
  }
  assert.equal(i18n.normalizeLanguage("BN-bd"), "bn");
  assert.equal(i18n.normalizeLanguage("fr_CA"), "fr");
  assert.equal(i18n.normalizeLanguage("xx"), "en");
  assert.equal(i18n.normalizeLanguage(""), "en");
  assert.equal(i18n.t("bn", "common.save"), "সংরক্ষণ");
  assert.equal(i18n.t("zh", "nav.tools"), "CLI 工具");
  assert.equal(i18n.t("de", "theme.dark"), "Dunkel");
  assert.equal(i18n.t("bn", "missing.key"), "missing.key");
  assert.equal(i18n.t("en", "Hello {name}", { name: "Rafi" }), "Hello Rafi");
  assert.equal(i18n.languageLabel("ja"), "日本語");
  assert.equal(i18n.languageLabel("unknown"), "English");
});

test("i18n controller translates DOM, persists language and switches at runtime", () => {
  const doc = makeDoc();
  const textNode = makeNode("data-i18n", "common.save");
  const placeholderNode = makeNode("data-i18n-placeholder", "common.language");
  const titleNode = makeNode("data-i18n-title", "common.theme");
  doc._nodes["[data-i18n]"].push(textNode);
  doc._nodes["[data-i18n-placeholder]"].push(placeholderNode);
  doc._nodes["[data-i18n-title]"].push(titleNode);
  const storage = makeStorage();
  const events = [];
  const controller = i18n.createI18nController({
    document: doc,
    storage,
    onChange: (detail) => events.push(detail.language),
  });
  assert.equal(controller.getLanguage(), "en");
  assert.equal(textNode.textContent, "Save");
  assert.equal(placeholderNode.attrs.placeholder, "Language");
  assert.equal(titleNode.attrs.title, "Theme");
  assert.equal(doc.documentElement.lang, "en");

  assert.equal(controller.setLanguage("bn"), "bn");
  assert.equal(storage.items["dss.language"], "bn");
  assert.equal(doc.documentElement.lang, "bn");
  assert.equal(doc.documentElement._attrs ? "" : "", "");
  assert.equal(doc._attrs.lang, "bn");
  assert.equal(textNode.textContent, "সংরক্ষণ");
  assert.equal(placeholderNode.attrs.placeholder, "ভাষা");
  assert.equal(titleNode.attrs.title, "থিম");
  assert.equal(controller.translate("common.cancel"), "বাতিল");
  assert.deepEqual(events, ["bn"]);

  controller.setLanguage("xx");
  assert.equal(controller.getLanguage(), "en");
  assert.equal(textNode.textContent, "Save");

  const restored = i18n.createI18nController({ document: makeDoc(), storage });
  assert.equal(restored.getLanguage(), "en");
});

test("Shell wiring and syntax checks pass", () => {
  const appSource = fs.readFileSync(path.join(SRC_DIR, "shell", "app.js"), "utf8");
  assert.ok(appSource.includes('require("./theme")'));
  assert.ok(appSource.includes('require("./i18n")'));
  assert.ok(appSource.includes("createThemeController"));
  assert.ok(appSource.includes("createI18nController"));
  assert.ok(appSource.includes("browserWindow.DSS.system"));
  const css = fs.readFileSync(path.join(RENDERER_DIR, "shell.css"), "utf8");
  assert.ok(css.includes(':root[data-theme="light"]'));
  assert.ok(css.includes("prefers-reduced-motion"));
  assert.ok(css.includes(':root[data-theme="light"] #dashboardView'));
  assert.ok(css.includes(':root[data-theme="light"] #dashboardView input'));
  assert.ok(css.includes("min-height: 100vh;"));
  for (const file of [
    path.join(SRC_DIR, "shell", "theme.js"),
    path.join(SRC_DIR, "shell", "i18n.js"),
    path.join(SRC_DIR, "shell", "app.js"),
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
    console.log(`renderer theme/i18n tests: ${passed} passed`);
  }
})();
