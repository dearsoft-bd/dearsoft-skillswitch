"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");
const SRC_DIR = path.join(APP_DIR, "renderer", "src", "shell");

const { TRAY_LANGUAGES, TRAY_MESSAGES, normalizeLanguage, trayT } = require(
  path.join(APP_DIR, "engine", "tray-i18n.cjs")
);
const { buildProviderTrayTemplate, formatQuota } = require(
  path.join(APP_DIR, "engine", "tray-providers.cjs")
);

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

test("tray i18n catalog covers all languages with English keys", () => {
  assert.deepEqual(TRAY_LANGUAGES, ["en", "zh", "ja", "ko", "de", "es", "fr", "ru", "bn"]);
  const enKeys = Object.keys(TRAY_MESSAGES.en).sort();
  for (const lang of TRAY_LANGUAGES) {
    assert.ok(TRAY_MESSAGES[lang], lang);
    assert.deepEqual(Object.keys(TRAY_MESSAGES[lang]).sort(), enKeys, lang);
    for (const key of enKeys) {
      assert.equal(typeof TRAY_MESSAGES[lang][key], "string", `${lang} ${key}`);
      assert.ok(TRAY_MESSAGES[lang][key].length > 0, `${lang} ${key}`);
    }
  }
  assert.equal(normalizeLanguage("zh-CN"), "zh");
  assert.equal(normalizeLanguage("zh_TW"), "zh");
  assert.equal(normalizeLanguage("BN-bd"), "bn");
  assert.equal(normalizeLanguage("pt-BR"), "en");
  assert.equal(normalizeLanguage(""), "en");
  assert.equal(trayT("bn", "tray.guarded", { guarded: 7, total: 9 }), "সুরক্ষিত: 7/9");
  assert.equal(trayT("ja", "tray.providers"), "プロバイダー");
  assert.equal(trayT("xx", "tray.open"), "Open SkillSwitch");
  assert.equal(trayT("en", "missing.key"), "missing.key");
});

test("tray template and quota labels honor translator callback", () => {
  const t = (key, vars) => trayT("bn", key, vars);
  assert.equal(formatQuota({ ok: false }, t), "কোটা ত্রুটি");
  assert.equal(
    formatQuota({ valid: true, primary: { remaining: 3, unit: "days" } }, t),
    "3 days বাকি"
  );
  const data = {
    apps: [
      {
        id: "claude",
        label: "Claude Code",
        active_card_id: "c1",
        cards: [
          { id: "c1", name: "Acme", enabled: true },
          { id: "c2", name: "Beta", enabled: false },
        ],
      },
      {
        id: "codex",
        label: "Codex",
        active_card_id: null,
        cards: [],
      },
    ],
    quotaByCard: {
      c1: { valid: true, primary: { plan_name: "Plus", remaining: 40, total: 100, unit: "USD" } },
    },
  };
  const template = buildProviderTrayTemplate(data, { connected: true, t });
  assert.equal(template[0].label, "Claude Code — Acme · Plus: 40 USD বাকি · 40%");
  assert.equal(template[0].submenu[0].label, "Acme — Plus: 40 USD বাকি · 40%");
  assert.equal(template[0].submenu[1].label, "Beta (নিষ্ক্রিয়)");
  assert.equal(template[0].submenu[3].label, "অফিসিয়াল লগইন");
  assert.equal(template[1].label, "Codex — অফিসিয়াল");

  const disconnected = buildProviderTrayTemplate({ apps: [] }, { connected: false, t });
  assert.equal(disconnected[0].label, "অ্যাপ উইন্ডোতে লোকাল ডেমন কানেক্ট করুন");
  const noData = buildProviderTrayTemplate({ apps: [], error: "x" }, { connected: true, t });
  assert.ok(noData[0].label.includes("এখনো কোনো প্রোভাইডার ডেটা নেই"));
  assert.ok(noData[0].label.includes("(x)"));
});

test("main, preload and renderer wire tray language changes", () => {
  const mainPath = path.join(APP_DIR, "main.cjs");
  const preloadPath = path.join(APP_DIR, "preload.cjs");
  const mainText = fs.readFileSync(mainPath, "utf8");
  const preloadText = fs.readFileSync(preloadPath, "utf8");
  assert.ok(mainText.includes('require("./engine/tray-i18n.cjs")'));
  assert.ok(mainText.includes("function trayText(key, vars)"));
  assert.ok(mainText.includes('trayText("tray.tooltip"'));
  assert.ok(mainText.includes('trayText("tray.enforce_all")'));
  assert.ok(mainText.includes('trayText("tray.quit")'));
  assert.ok(mainText.includes("t: trayText"));
  assert.ok(mainText.includes('ipcMain.handle("ss:setLanguage"'));
  assert.ok(preloadText.includes('setLanguage: (language) => ipcRenderer.invoke("ss:setLanguage", language)'));
  const appSource = fs.readFileSync(path.join(SRC_DIR, "app.js"), "utf8");
  assert.ok(appSource.includes("function syncTrayLanguage"));
  assert.ok(appSource.includes("skillSwitch.setLanguage"));
  assert.ok(appSource.includes("i18nController.onChange"));
  for (const file of [mainPath, preloadPath, path.join(APP_DIR, "engine", "tray-i18n.cjs"), path.join(APP_DIR, "engine", "tray-providers.cjs")]) {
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
  console.log(`${tests.length} tray i18n tests passed`);
})();
