"use strict";

/**
 * Cross-platform auto-run on PC boot / user login.
 *
 * - Linux: manages ~/.config/autostart/dearsoft-skillswitch.desktop following
 *   the XDG Autostart spec (respects and overrides /etc/xdg/autostart).
 * - Windows/macOS: delegates to Electron's app.setLoginItemSettings().
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const DESKTOP_ID = "dearsoft-skillswitch.desktop";
const SYSTEM_AUTOSTART = path.join("/etc/xdg/autostart", DESKTOP_ID);
const DEFAULT_LINUX_EXEC = "/opt/DearSoft Skill Switch/dearsoft-skillswitch";

function userAutostartDir(homeDir) {
  const home = homeDir || os.homedir();
  const xdg = process.env.XDG_CONFIG_HOME && !homeDir ? process.env.XDG_CONFIG_HOME : path.join(home, ".config");
  return path.join(xdg, "autostart");
}

function userDesktopFile(homeDir) {
  return path.join(userAutostartDir(homeDir), DESKTOP_ID);
}

function desktopEntryContent({ execPath, hidden = false } = {}) {
  const bin = execPath || (fs.existsSync(DEFAULT_LINUX_EXEC) ? DEFAULT_LINUX_EXEC : process.execPath);
  const quoted = /\s/.test(bin) ? `"${bin}"` : bin;
  return [
    "[Desktop Entry]",
    "Type=Application",
    "Version=1.0",
    "Name=DearSoft Skill Switch",
    "Comment=Keep DearSoft zero-token skills active across all AI apps on startup",
    `Exec=${quoted} --hidden`,
    "Icon=dearsoft-skillswitch",
    "StartupNotify=false",
    "Terminal=false",
    "Categories=Utility;",
    `Hidden=${hidden ? "true" : "false"}`,
    `X-GNOME-Autostart-enabled=${hidden ? "false" : "true"}`,
    "",
  ].join("\n");
}

function isDesktopEnabled(filePath) {
  if (!fs.existsSync(filePath)) return null;
  try {
    const raw = fs.readFileSync(filePath, "utf8");
    if (/^\s*Hidden\s*=\s*true\b/im.test(raw)) return false;
    if (/^\s*X-GNOME-Autostart-enabled\s*=\s*false\b/im.test(raw)) return false;
    return true;
  } catch {
    return false;
  }
}

function getAutoStartState({ app, homeDir, systemFile = SYSTEM_AUTOSTART } = {}) {
  if (process.platform === "linux") {
    const userFile = userDesktopFile(homeDir);
    const userState = isDesktopEnabled(userFile);
    if (userState !== null) {
      return { enabled: userState, file: userFile, scope: "user" };
    }
    const sysState = isDesktopEnabled(systemFile);
    if (sysState !== null) {
      return { enabled: sysState, file: systemFile, scope: "system" };
    }
    return { enabled: false, file: userFile, scope: "none" };
  }
  if (app && typeof app.getLoginItemSettings === "function") {
    const info = app.getLoginItemSettings({ args: ["--hidden"] });
    return { enabled: Boolean(info && info.openAtLogin), file: null, scope: "loginItem" };
  }
  return { enabled: false, file: null, scope: "unsupported" };
}

function setAutoStart(enabled, { app, execPath, homeDir, systemFile = SYSTEM_AUTOSTART } = {}) {
  const on = Boolean(enabled);
  if (process.platform === "linux") {
    const userFile = userDesktopFile(homeDir);
    const hasSystem = fs.existsSync(systemFile);
    if (on) {
      fs.mkdirSync(path.dirname(userFile), { recursive: true });
      fs.writeFileSync(userFile, desktopEntryContent({ execPath, hidden: false }), "utf8");
      return { ok: true, enabled: true, file: userFile };
    }
    if (hasSystem) {
      fs.mkdirSync(path.dirname(userFile), { recursive: true });
      fs.writeFileSync(userFile, desktopEntryContent({ execPath, hidden: true }), "utf8");
      return { ok: true, enabled: false, file: userFile };
    }
    if (fs.existsSync(userFile)) fs.unlinkSync(userFile);
    return { ok: true, enabled: false, file: userFile };
  }
  if (app && typeof app.setLoginItemSettings === "function") {
    app.setLoginItemSettings({
      openAtLogin: on,
      openAsHidden: true,
      args: ["--hidden"],
    });
    return { ok: true, enabled: on, file: null };
  }
  return { ok: false, enabled: false, detail: "unsupported_platform" };
}

module.exports = {
  DESKTOP_ID,
  SYSTEM_AUTOSTART,
  userDesktopFile,
  desktopEntryContent,
  getAutoStartState,
  setAutoStart,
};
