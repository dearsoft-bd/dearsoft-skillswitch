"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const CSS_PATH = path.resolve(__dirname, "../../app/renderer/shell.css");
const css = fs.readFileSync(CSS_PATH, "utf8");

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

function hasLightRule(selectorText, property, value) {
  const escapedSelector = selectorText.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const around = new RegExp(`:root\\[data-theme="light"\\]\\s+${escapedSelector}\\b[^{]*\\{[^}]*${property}\\s*:\\s*${value}`, "m");
  return around.test(css);
}

test("light-theme banners use readable dark text colors", () => {
  assert.ok(hasLightRule(".banner-ok", "color", "#166534"));
  assert.ok(hasLightRule(".banner-info", "color", "#1e40af"));
  assert.ok(hasLightRule(".banner-error", "color", "#b91c1c"));
});

test("light-theme status chips, links and previews stay readable", () => {
  assert.ok(hasLightRule(".btn-danger", "color", "#b91c1c"));
  assert.ok(hasLightRule(".result-error", "color", "#b91c1c"));
  assert.ok(hasLightRule(".chip-active", "color", "#9d174d"));
  assert.ok(hasLightRule(".status-chip.ok", "color", "#166534"));
  assert.ok(hasLightRule(".status-chip.failed", "color", "#b91c1c"));
  assert.ok(hasLightRule(".latency-green", "color", "#166534"));
  assert.ok(hasLightRule(".latency-yellow", "color", "#a16207"));
  assert.ok(hasLightRule(".latency-orange", "color", "#c2410c"));
  assert.ok(hasLightRule(".latency-red", "color", "#b91c1c"));
  assert.ok(hasLightRule(".provider-link", "color", "#1d4ed8"));
  assert.ok(/\.reply[^{]*\{[^}]*background:\s*#eef2f9/.test(css));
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
console.log(`${tests.length} light contrast tests passed`);
