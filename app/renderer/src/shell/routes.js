"use strict";

// Built-in renderer app list. The daemon /api/apps payload (M0-B) is the
// source of truth once the shell is wired to it; this fallback keeps the
// sidebar usable offline and in tests.

const DEFAULT_APPS = [
  { id: "claude", label: "Claude Code" },
  { id: "claude-desktop", label: "Claude Desktop" },
  { id: "codex", label: "Codex" },
  { id: "gemini", label: "Gemini CLI" },
  { id: "grokbuild", label: "Grok Build" },
  { id: "opencode", label: "OpenCode" },
  { id: "openclaw", label: "OpenClaw" },
  { id: "hermes", label: "Hermes" },
  { id: "pi", label: "Pi" },
  { id: "mcode", label: "MiniMax Code" },
  { id: "kimi", label: "Kimi Code" },
  { id: "dsh", label: "DeepSeek Harness" },
  { id: "agy", label: "Antigravity CLI" },
  { id: "omp", label: "Oh My Pi" },
  { id: "copilot", label: "GitHub Copilot CLI" },
  { id: "workbuddy", label: "WorkBuddy" },
  { id: "codebuddy", label: "CodeBuddy CLI" },
  { id: "zcode", label: "ZCode" },
  { id: "qoder", label: "Qoder CLI" },
];

const PAGES = [
  {
    id: "dashboard",
    label: "Dashboard",
    group: "primary",
    href: "#/dashboard",
    description: "DearSoft guard, skills engine, provider profiles and routing.",
  },
  {
    id: "mcp",
    label: "MCP",
    group: "global",
    milestone: "M3",
    description: "Manage MCP servers once and enable them per app.",
  },
  {
    id: "prompts",
    label: "Prompts",
    group: "global",
    milestone: "M3",
    description: "Prompt library written to each app's instruction file.",
  },
  {
    id: "skills",
    label: "Skills",
    group: "global",
    milestone: "M3",
    description: "Unified skills matrix, repositories and app sync.",
  },
  {
    id: "sessions",
    label: "Sessions",
    group: "global",
    milestone: "M3",
    description: "Browse, search and resume app session history.",
  },
  {
    id: "workspace",
    label: "Workspace",
    group: "global",
    milestone: "M3",
    description: "OpenClaw workspace files, daily memory and Hermes memory.",
  },
  {
    id: "accounts",
    label: "Accounts",
    group: "global",
    milestone: "M4",
    description: "OAuth accounts with explicit opt-in and token refresh.",
  },
  {
    id: "usage",
    label: "Usage",
    group: "global",
    milestone: "M4",
    description: "Usage, cost, heatmap and per-model breakdowns.",
  },
  {
    id: "plugins",
    label: "Plugins",
    group: "global",
    milestone: "M3",
    description: "Install and toggle app plugins through official CLIs.",
  },
  {
    id: "tools",
    label: "CLI Tools",
    group: "bottom",
    milestone: "M5",
    description: "CLI tool manager and environment diagnostics.",
  },
  {
    id: "system",
    label: "System & Data",
    group: "global",
    milestone: "M5",
    description: "Projects, backups, SQL export/import, cloud sync and deep links.",
  },
  {
    id: "settings",
    label: "Settings",
    group: "bottom",
    milestone: "M1–M5",
    description: "General, app config, routing, network and data settings.",
  },
];

const GLOBAL_PAGE_IDS = PAGES.filter((page) => page.group !== "primary").map((page) => page.id);

module.exports = { DEFAULT_APPS, PAGES, GLOBAL_PAGE_IDS };
