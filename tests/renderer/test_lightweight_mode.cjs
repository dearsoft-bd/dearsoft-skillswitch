"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const { withLightweightSetting, shouldCreateWindowOnStartup } = require(
  path.join(APP_DIR, "engine", "lightweight-mode.cjs")
);
const { TRAY_LANGUAGES, TRAY_MESSAGES, trayT } = require(
  path.join(APP_DIR, "engine", "tray-i18n.cjs")
);

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

test("lightweight settings helper preserves other settings", () => {
  const settings = { autoHeal: false, language: "bn", lightweightMode: false };
  const on = withLightweightSetting(true, settings);
  assert.equal(on.lightweightMode, true);
  assert.equal(on.autoHeal, false);
  assert.equal(on.language, "bn");
  assert.equal(settings.lightweightMode, false);
  assert.equal(withLightweightSetting(false, on).lightweightMode, false);
  assert.equal(withLightweightSetting(true, null).lightweightMode, true);
});

test("startup window decision honors lightweight and hidden flags", () => {
  assert.equal(shouldCreateWindowOnStartup({}, [], () => false), true);
  assert.equal(shouldCreateWindowOnStartup({}, ["--hidden"], () => true), false);
  assert.equal(
    shouldCreateWindowOnStartup(
      { lightweightMode: true },
      [],
      () => {
        throw new Error("must not be called");
      }
    ),
    false
  );
  let seen = null;
  assert.equal(
    shouldCreateWindowOnStartup(
      { lightweightMode: false, silentStart: true },
      ["--x"],
      (settings, argv) => {
        seen = [settings.silentStart, argv[0]];
        return false;
      }
    ),
    true
  );
  assert.deepEqual(seen, [true, "--x"]);
  assert.equal(
    shouldCreateWindowOnStartup(
      {},
      [],
      () => {
        throw new Error("boom");
      }
    ),
    true
  );
});

test("tray i18n includes lightweight label in every language", () => {
  for (const lang of TRAY_LANGUAGES) {
    assert.equal(typeof TRAY_MESSAGES[lang]["tray.lightweight"], "string", lang);
    assert.ok(TRAY_MESSAGES[lang]["tray.lightweight"].length > 0, lang);
  }
  assert.equal(trayT("en", "tray.lightweight"), "Lightweight mode");
  assert.equal(trayT("bn", "tray.lightweight"), "লাইটওয়েট মোড");
  assert.equal(trayT("de", "tray.lightweight"), "Leichtmodus");
});

test("main.cjs wires lightweight mode enter/exit and persistence", () => {
  const mainPath = path.join(APP_DIR, "main.cjs");
  const text = fs.readFileSync(mainPath, "utf8");
  assert.ok(text.includes('require("./engine/lightweight-mode.cjs")'));
  assert.ok(text.includes("let lightweightMode = false;"));
  assert.ok(text.includes("function enterLightweightMode()"));
  assert.ok(text.includes("function exitLightweightMode()"));
  assert.ok(text.includes("withLightweightSetting(true, loadSettings())"));
  assert.ok(text.includes("withLightweightSetting(false, loadSettings())"));
  assert.ok(text.includes("mainWindow.destroy()"));
  assert.ok(text.includes('trayText("tray.lightweight")'));
  assert.ok(text.includes("if (item.checked) enterLightweightMode();"));
  assert.ok(text.includes("shouldCreateWindowOnStartup(loadSettings(), process.argv, desktopIntegration.shouldStartHidden)"));
  assert.ok(text.includes("lightweightMode = Boolean(loadSettings().lightweightMode);"));
  assert.ok(text.includes("lightweight: lightweightMode,"));
  assert.ok(text.includes("if (lightweightMode) return exitLightweightMode();"));
  for (const file of [mainPath, path.join(APP_DIR, "engine", "lightweight-mode.cjs"), path.join(APP_DIR, "engine", "tray-i18n.cjs")]) {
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
  console.log(`${tests.length} lightweight mode tests passed`);
})();
