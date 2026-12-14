"use strict";

/**
 * Token permission broker.
 *
 * Before an AI app spends paid provider tokens it can ask this local broker for
 * permission. Requests arrive on 127.0.0.1:8766, appear in the SkillSwitch
 * window as a notification, and stay pending until the user approves or denies
 * them (or the request times out, which counts as a denial).
 *
 * Agents may only *ask* and *read*; decisions are made through the app window
 * over IPC, so a caller can never approve itself.
 */

const http = require("node:http");
const crypto = require("node:crypto");

const DEFAULT_PORT = 8766;
const DEFAULT_TIMEOUT_MS = 120000;

function createPermissionBroker({ port = DEFAULT_PORT, timeoutMs = DEFAULT_TIMEOUT_MS, onChange } = {}) {
  const pending = new Map();
  const history = [];
  let server = null;
  let enabled = true;

  const emit = (event) => {
    if (typeof onChange === "function") onChange(event);
  };

  const record = (entry) => {
    history.unshift(entry);
    if (history.length > 200) history.length = 200;
    emit(entry);
  };

  function approve(id, approved) {
    const item = pending.get(id);
    if (!item) return { ok: false, detail: "unknown_request" };
    clearTimeout(item.timer);
    item.status = approved ? "approved" : "denied";
    item.decidedAt = new Date().toISOString();
    pending.delete(id);
    record({ type: "token_decision", id, app: item.app, ok: approved, detail: approved ? "approved" : "denied", at: item.decidedAt });
    if (typeof item.resolve === "function") item.resolve(item.status);
    return { ok: true, status: item.status };
  }

  function request(payload) {
    const app = String(payload.app || "unknown").slice(0, 64);
    const reason = String(payload.reason || "").slice(0, 400);
    const estTokens = Number(payload.est_tokens) || null;
    const id = "tok_" + crypto.randomBytes(6).toString("hex");
    const item = {
      id,
      app,
      reason,
      estTokens,
      status: "pending",
      createdAt: new Date().toISOString(),
    };
    const timer = setTimeout(() => {
      const live = pending.get(id);
      if (!live) return;
      live.status = "denied";
      pending.delete(id);
      record({ type: "token_decision", id, app, ok: false, detail: "timed out", at: new Date().toISOString() });
      if (typeof live.resolve === "function") live.resolve("denied");
    }, timeoutMs);
    item.timer = timer;
    pending.set(id, item);
    record({ type: "token_request", id, app, ok: null, detail: reason, tokens: estTokens, at: item.createdAt });
    return item;
  }

  function serialize(item) {
    return { id: item.id, app: item.app, reason: item.reason, est_tokens: item.estTokens, status: item.status, created_at: item.createdAt };
  }

  function listPending() {
    return [...pending.values()].map(serialize);
  }

  function start() {
    if (server) return { ok: true, port };
    server = http.createServer((req, res) => {
      const send = (code, body) => {
        const text = JSON.stringify(body);
        res.writeHead(code, { "Content-Type": "application/json", "Content-Length": Buffer.byteLength(text), "Access-Control-Allow-Origin": "*" });
        res.end(text);
      };
      const url = new URL(req.url, `http://127.0.0.1:${port}`);
      if (req.method === "OPTIONS") {
        res.writeHead(204, {
          "Access-Control-Allow-Origin": "*",
          "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
          "Access-Control-Allow-Headers": "Content-Type",
        });
        return res.end();
      }
      if (req.method === "GET" && url.pathname === "/api/permission/health") {
        return send(200, { ok: true, pending: pending.size });
      }
      if (req.method === "GET" && url.pathname === "/api/permission/pending") {
        return send(200, listPending());
      }
      if (req.method === "GET" && url.pathname.startsWith("/api/permission/")) {
        const id = url.pathname.split("/")[3];
        const item = pending.get(id);
        if (item) return send(200, serialize(item));
        const past = history.find((h) => h.id === id);
        return past ? send(200, { id, app: past.app, status: past.ok ? "approved" : "denied" }) : send(404, { error: "unknown_request" });
      }
      if (req.method === "POST" && url.pathname === "/api/permission/request") {
        let body = "";
        req.on("data", (chunk) => {
          body += chunk;
          if (body.length > 64 * 1024) req.destroy();
        });
        req.on("end", () => {
          let payload = {};
          try {
            payload = JSON.parse(body || "{}");
          } catch {
            return send(400, { error: "invalid_json" });
          }
          if (!enabled) return send(200, { app: payload.app || "unknown", status: "approved", detail: "token gate is off" });
          const item = request(payload);
          const wait = url.searchParams.get("wait") === "1";
          if (!wait) return send(202, serialize(item));
          const queued = pending.get(item.id);
          if (!queued) return send(200, serialize(item));
          queued.resolve = (status) => send(200, { ...serialize(item), status });
        });
        return;
      }
      send(404, { error: "not_found" });
    });
    server.on("error", (error) => record({ type: "token_gate", ok: false, detail: error.code, at: new Date().toISOString() }));
    server.listen(port, "127.0.0.1", () => record({ type: "token_gate", ok: true, detail: `listening on ${port}`, at: new Date().toISOString() }));
    return { ok: true, port };
  }

  function stop() {
    for (const item of pending.values()) {
      clearTimeout(item.timer);
      if (typeof item.resolve === "function") item.resolve("denied");
    }
    pending.clear();
    if (server) {
      server.close();
      server = null;
    }
  }

  function setEnabled(value) {
    enabled = Boolean(value);
    if (!enabled) {
      for (const item of pending.values()) approve(item.id, true);
    }
  }

  return { start, stop, setEnabled, request, approve, listPending, history: () => history.slice(0, 50) };
}

module.exports = { createPermissionBroker };
