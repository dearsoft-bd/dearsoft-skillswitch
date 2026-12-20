"use strict";

// Pure helpers for lightweight (tray-only) mode in the Electron main process.

function withLightweightSetting(enabled, settings) {
  const current = settings && typeof settings === "object" ? settings : {};
  return Object.assign({}, current, { lightweightMode: Boolean(enabled) });
}

function shouldCreateWindowOnStartup(settings, argv, shouldStartHidden) {
  const current = settings && typeof settings === "object" ? settings : {};
  if (current.lightweightMode) return false;
  if (typeof shouldStartHidden === "function") {
    try {
      if (shouldStartHidden(current, Array.isArray(argv) ? argv : [])) return false;
    } catch {
      /* fall through: create the window if the hidden check fails */
    }
  }
  return true;
}

module.exports = { withLightweightSetting, shouldCreateWindowOnStartup };
