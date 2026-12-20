"use strict";

// Validation for the renderer -> daemon bridge in the Electron main process.
// The renderer can only call the local loopback daemon (127.0.0.1:8768) and
// only on the route families used by the M0/M1 UI. Authentication headers and
// the bearer session never leave the main process.

const ALLOWED_PREFIXES = [
  "/api/apps",
  "/api/presets",
  "/api/icons",
  "/api/universal-providers",
  "/api/settings",
  "/api/backups",
  "/api/routing",
  "/api/mcp",
  "/api/prompts",
  "/api/skills",
  "/api/plugins",
  "/api/sessions",
  "/api/workspace",
  "/api/usage",
  "/api/pricing",
  "/api/accounts",
  "/api/quota",
  "/api/tools",
  "/api/projects",
  "/api/cloud",
  "/api/data",
  "/api/deeplinks",
  "/api/diagnostics",
  "/api/updates",
];

const METHODS = ["GET", "POST", "PUT", "DELETE"];
const MAX_ROUTE_LENGTH = 512;
const MAX_BODY_BYTES = 2 * 1024 * 1024;
const SLOW_ROUTE_RE = /\/(test|speedtest|fetch-models)$|\/api\/plugins\/[^/]+\/action$|\/api\/sessions\/rescan$|\/api\/accounts\/[^/]+\/(refresh|login\/poll)$|\/api\/quota\/[^/]+\/(test|refresh)$|\/api\/tools\/[^/]+\/action$|\/api\/tools\/wsl\/[^/]+\/action$|\/api\/cloud\/sync\/(upload|download|restore|test)$|\/api\/data\/sql\/import$|\/api\/updates\/check$/;

function pathAllowed(pathOnly) {
  return ALLOWED_PREFIXES.some(
    (prefix) => pathOnly === prefix || pathOnly.startsWith(prefix + "/")
  );
}

function validateDaemonRequest(method, route, body) {
  const upper = String(method == null ? "" : method).toUpperCase();
  if (METHODS.indexOf(upper) === -1) return { ok: false, error: "invalid_method" };
  if (typeof route !== "string" || !route || route.length > MAX_ROUTE_LENGTH) {
    return { ok: false, error: "invalid_route" };
  }
  if (route.slice(0, 5) !== "/api/") return { ok: false, error: "route_not_allowed" };
  if (/[\s\\\u0000-\u001f\u007f]/.test(route)) return { ok: false, error: "invalid_route" };
  let decoded;
  try {
    decoded = decodeURIComponent(route);
  } catch (error) {
    return { ok: false, error: "invalid_route" };
  }
  if (decoded.indexOf("..") !== -1 || decoded.indexOf("\\") !== -1) {
    return { ok: false, error: "invalid_route" };
  }
  const pathOnly = route.split("?", 1)[0];
  if (!pathAllowed(pathOnly)) return { ok: false, error: "route_not_allowed" };
  if (body !== undefined && body !== null) {
    if (upper === "GET") return { ok: false, error: "body_not_allowed" };
    if (typeof body !== "object" || Array.isArray(body)) {
      return { ok: false, error: "invalid_body" };
    }
    let serialized;
    try {
      serialized = JSON.stringify(body);
    } catch (error) {
      return { ok: false, error: "invalid_body" };
    }
    if (
      serialized === undefined ||
      Buffer.byteLength(serialized, "utf8") > MAX_BODY_BYTES
    ) {
      return { ok: false, error: "body_too_large" };
    }
  }
  const timeoutMs = SLOW_ROUTE_RE.test(pathOnly) ? 30000 : 10000;
  return { ok: true, method: upper, route, timeoutMs };
}

module.exports = { ALLOWED_PREFIXES, METHODS, validateDaemonRequest };
