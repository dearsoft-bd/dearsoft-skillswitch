"use strict";

/**
 * Blocker resolver: identifies what is stopping skills from working in the AI
 * tools and fixes everything that can be fixed without asking. Anything that
 * needs a human decision (a missing API key, an app that is not installed) is
 * reported instead of guessed at.
 */

const fs = require("node:fs");
const path = require("node:path");
const { resolveSkillsDir, ensureAutoSkillPrompt } = require("./core.cjs");

function selfCheck({ engine, settings, detectStateFile }) {
  if (!engine) return { ok: false, fixed: 0, blockers: [{ id: "engine", detail: "engine not started" }], detail: "engine not started" };
  const fixed = [];
  const blockers = [];

  // 1. Engine reachable? Re-probe once, which also re-runs the bundled/PATH fallback chain.
  let snap = engine.snapshot();
  if (!snap.engine.connected) {
    const info = engine.probe();
    snap = engine.snapshot();
    if (snap.engine.connected) fixed.push(`engine reconnected (${info.skillsCount ?? 0} skills)`);
    else blockers.push({ id: "engine", detail: `skills engine unreachable (${info.error || "unknown"}). Use Connect engine or reinstall.` });
  }

  // 2. Skills library folder exists.
  const dir = resolveSkillsDir();
  if (!dir) {
    blockers.push({ id: "skills_dir", detail: "skills library location could not be resolved" });
  } else {
    try {
      if (!fs.existsSync(dir)) {
        fs.mkdirSync(dir, { recursive: true });
        fixed.push("created the skills library folder");
      }
    } catch (error) {
      blockers.push({ id: "skills_dir", detail: `skills library not writable: ${error.message}` });
    }
  }

  // 3. AI tool configs that drifted get re-enforced.
  if (snap.engine.connected) {
    const drifting = snap.apps.filter((a) => a.state === "drift");
    if (drifting.length) {
      engine.enforce(null);
      snap = engine.snapshot();
      const still = snap.apps.filter((a) => a.state === "drift");
      fixed.push(`re-guarded ${drifting.length - still.length}/${drifting.length} drifting app${drifting.length === 1 ? "" : "s"}`);
      for (const app of still) blockers.push({ id: app.id, detail: `${app.name} config could not be repaired automatically` });
    }
  }

  // 4. Corrupt auto-detect state is discarded so detection runs clean again.
  if (detectStateFile && fs.existsSync(detectStateFile)) {
    try {
      JSON.parse(fs.readFileSync(detectStateFile, "utf8"));
    } catch {
      try {
        fs.unlinkSync(detectStateFile);
        fixed.push("reset a corrupt auto-detect cache");
      } catch (error) {
        blockers.push({ id: "detect_state", detail: error.message });
      }
    }
  }

  // 5. The auto-skill-loop rule must exist once, in Copilot's store only.
  const vscode = snap.apps.find((a) => a.id === "vscode");
  const promptFix = ensureAutoSkillPrompt(vscode);
  fixed.push(...promptFix.fixed);
  for (const detail of promptFix.blockers) blockers.push({ id: "copilot_prompt", detail });

  // 6. Providers without keys are reported, never silently "fixed".
  const providers = (settings && settings.providers) || {};
  for (const [id, value] of Object.entries(providers)) {
    if (value && value.enabled && !value.keyEnc) {
      blockers.push({ id: `provider:${id}`, detail: `${id} is enabled but has no API key` });
    }
  }

  const ok = blockers.length === 0;
  const detail = fixed.length
    ? `${fixed.join("; ")}${blockers.length ? ` — ${blockers.length} still needs you` : ""}`
    : ok
      ? "everything checks out"
      : `${blockers.length} blocker${blockers.length === 1 ? "" : "s"} found`;
  return { ok, fixed: fixed.length, fixedList: fixed, blockers, detail, at: new Date().toISOString() };
}

module.exports = { selfCheck };
