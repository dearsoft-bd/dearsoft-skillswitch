"use strict";

// Desktop integration helpers (M5i): deep-link argument extraction, Linux
// .desktop protocol registration content, startup-hidden decision and desktop
// settings defaults. Pure functions; main.cjs calls them around Electron APIs.

const PROTOCOL_SCHEMES = ["ccswitch", "dearsoft-skillswitch"];
const DEEP_LINK_RE = /^(ccswitch|dearsoft-skillswitch):\/\//i;

function isDeepLink(value) {
  return typeof value === "string" && DEEP_LINK_RE.test(value.trim());
}

function extractDeepLinkFromArgv(argv) {
  if (!Array.isArray(argv)) return null;
  for (const arg of argv) {
    if (isDeepLink(arg)) return arg.trim();
  }
  return null;
}

function parseDeepLink(value) {
  if (!isDeepLink(value)) return null;
  const text = value.trim();
  try {
    const url = new URL(text);
    const scheme = url.protocol.replace(/:$/, "").toLowerCase();
    if (PROTOCOL_SCHEMES.indexOf(scheme) === -1) return null;
    const version = url.hostname || "";
    const action = (url.pathname || "").replace(/^\/+|\/+$/g, "");
    if (!version || !action) return null;
    return {
      scheme,
      version,
      action,
      resource: url.searchParams.get("resource") || "",
      raw: text,
    };
  } catch (error) {
    return null;
  }
}

function desktopSettingsDefaults(settings) {
  const input = settings && typeof settings === "object" ? settings : {};
  return {
    closeToTray: input.closeToTray !== false,
    startHidden: Boolean(input.startHidden || input.silentStart),
    silentStart: Boolean(input.silentStart || input.startHidden),
    lightweight: Boolean(input.lightweight),
  };
}

function shouldStartHidden(settings, argv) {
  const args = Array.isArray(argv) ? argv : [];
  if (args.includes("--hidden") || args.includes("--minimized")) return true;
  const defaults = desktopSettingsDefaults(settings);
  return defaults.startHidden || defaults.silentStart || defaults.lightweight;
}

function sanitizeDesktopValue(value) {
  return String(value == null ? "" : value).replace(/[\r\n]+/g, " ").trim();
}

function quoteExecArg(value) {
  const text = sanitizeDesktopValue(value);
  if (!text) return '""';
  if (/[\s"'\\$`]/.test(text)) {
    return '"' + text.replace(/(["\\$`])/g, "\\$1") + '"';
  }
  return text;
}

function buildLinuxDesktopEntry(options = {}) {
  const name = sanitizeDesktopValue(options.name || "DearSoft Skill Switch") || "DearSoft Skill Switch";
  const execPath = sanitizeDesktopValue(options.execPath || "");
  if (!execPath) throw new Error("execPath is required");
  const iconPath = sanitizeDesktopValue(options.iconPath || "");
  const schemes = Array.isArray(options.schemes) && options.schemes.length
    ? options.schemes.filter((item) => PROTOCOL_SCHEMES.indexOf(item) !== -1)
    : PROTOCOL_SCHEMES.slice();
  const mime = schemes.map((scheme) => `x-scheme-handler/${scheme}`).join(";") + ";";
  const command = options.extraArgs && Array.isArray(options.extraArgs) && options.extraArgs.length
    ? [quoteExecArg(execPath), ...options.extraArgs.map(quoteExecArg), "%U"].join(" ")
    : `${quoteExecArg(execPath)} %U`;
  return [
    "[Desktop Entry]",
    "Type=Application",
    `Name=${name}`,
    `Exec=${command}`,
    iconPath ? `Icon=${iconPath}` : "",
    "Terminal=false",
    "Categories=Development;Utility;",
    `MimeType=${mime}`,
    "StartupNotify=true",
    "",
  ]
    .filter((line) => line !== "")
    .join("\n") + "\n";
}

function protocolRegistration(scheme, execPath, options = {}) {
  if (PROTOCOL_SCHEMES.indexOf(scheme) === -1) return null;
  const opts = options || {};
  if (opts.isDefaultApp) {
    const script = sanitizeDesktopValue(opts.scriptPath || "");
    if (!script) return null;
    return { scheme, execPath, args: [script] };
  }
  return { scheme, execPath, args: [] };
}

module.exports = {
  PROTOCOL_SCHEMES,
  isDeepLink,
  extractDeepLinkFromArgv,
  parseDeepLink,
  desktopSettingsDefaults,
  shouldStartHidden,
  buildLinuxDesktopEntry,
  protocolRegistration,
};
