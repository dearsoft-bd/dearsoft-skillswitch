"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

const APP_DIR = path.resolve(__dirname, "../../app");

const tests = [];
function test(name, fn) {
  tests.push({ name, fn });
}

test("package.json declares both deep-link schemes for Linux desktop entry", () => {
  const pkg = JSON.parse(fs.readFileSync(path.join(APP_DIR, "package.json"), "utf8"));
  const linux = pkg.build && pkg.build.linux;
  assert.ok(linux, "build.linux missing");
  assert.ok(Array.isArray(linux.mimeTypes), "build.linux.mimeTypes missing");
  assert.ok(linux.mimeTypes.includes("x-scheme-handler/ccswitch"));
  assert.ok(linux.mimeTypes.includes("x-scheme-handler/dearsoft-skillswitch"));
  assert.ok(fs.existsSync(path.join(APP_DIR, "build", "after-install.sh")));
});

test("after-install.sh registers schemes and remains valid bash", () => {
  const afterPath = path.join(APP_DIR, "build", "after-install.sh");
  const text = fs.readFileSync(afterPath, "utf8");
  assert.ok(text.includes("register_deep_link_schemes"));
  assert.ok(text.includes("x-scheme-handler/ccswitch"));
  assert.ok(text.includes("x-scheme-handler/dearsoft-skillswitch"));
  assert.ok(text.includes("/etc/xdg/mimeapps.list"));
  assert.ok(text.includes("update-desktop-database /usr/share/applications"));
  assert.ok(!text.includes("${mime}"), "fpm macros must not see ${mime}");
  assert.ok(!text.includes("${desktop_file}"), "fpm macros must not see ${desktop_file}");
  assert.ok(!text.includes("${desktop_base}"), "fpm macros must not see ${desktop_base}");
  assert.ok(!text.includes("${mimeapps}"), "fpm macros must not see ${mimeapps}");
  assert.ok(text.includes("repair_copilot_prompt"), "existing installer logic must remain");
  assert.ok(text.includes("dearsoft-skillswitch.desktop"), "existing autostart logic must remain");
  const syntax = spawnSync("bash", ["-n", afterPath], { encoding: "utf8" });
  assert.equal(syntax.status, 0, syntax.stderr);
});

let passed = 0;
for (const item of tests) {
  try {
    item.fn();
    passed += 1;
  } catch (error) {
    console.error(`FAIL: ${item.name}`);
    console.error(error && error.stack ? error.stack : error);
    process.exitCode = 1;
  }
}
if (!process.exitCode) console.log(`packaging tests: ${passed} passed`);
