"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const APP_DIR = path.resolve(__dirname, "../../app");
const SRC_DIR = path.join(APP_DIR, "renderer", "src");
const sidebar = require(path.join(SRC_DIR, "shell", "sidebar.js"));
const onboarding = require(path.join(SRC_DIR, "shell", "onboarding.js"));

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

test("sidebar and onboarding brand use the DearSoft Skill Switch icon asset", () => {
  const model = sidebar.buildSidebarModel({ route: { name: "dashboard" } });
  const markup = sidebar.renderSidebarMarkup(model);
  assert.ok(markup.includes('<img class="sidebar-logo" src="assets/icon.png" alt="" />'));
  assert.ok(!markup.includes(">DS</span>"));
  const welcome = onboarding.renderOnboardingMarkup();
  assert.ok(welcome.includes('src="assets/icon.png"'));
  assert.ok(!welcome.includes(">DS</span>"));
  const iconPath = path.join(APP_DIR, "renderer", "assets", "icon.png");
  assert.ok(fs.existsSync(iconPath), "icon.png asset should exist");
  assert.ok(fs.statSync(iconPath).size > 0, "icon.png should not be empty");
});

test("light-theme gradient primary buttons keep white text", () => {
  const css = fs.readFileSync(path.join(APP_DIR, "renderer", "shell.css"), "utf8");
  const baseBtn = ':root[data-theme="light"] .btn { color: var(--text); }';
  const primaryRule =
    ':root[data-theme="light"] .btn-primary,\n:root[data-theme="light"] .btn-primary:hover:not(:disabled) { color: #fff; }';
  const btnIndex = css.indexOf(baseBtn);
  const primaryIndex = css.indexOf(primaryRule);
  assert.ok(btnIndex !== -1, "light-theme .btn rule should exist");
  assert.ok(primaryIndex !== -1, "light-theme .btn-primary white text rule should exist");
  assert.ok(primaryIndex > btnIndex, ".btn-primary override must come after the generic .btn rule");
  assert.ok(/\.sidebar-logo\s*\{[^}]*object-fit:\s*contain/.test(css));
});

let failed = 0;
for (const item of tests) {
  try {
    item.fn();
    console.log(`ok - ${item.name}`);
  } catch (error) {
    failed += 1;
    console.error(`not ok - ${item.name}`);
    console.error(error && error.stack ? error.stack : error);
  }
}
if (failed) process.exit(1);
console.log(`${tests.length} brand UI tests passed`);
