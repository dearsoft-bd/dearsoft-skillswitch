"use strict";

// Thin renderer client for the local daemon bridge exposed by preload.cjs.
// Every method returns {ok: true, data} or {ok: false, error}; the bearer
// session stays in the Electron main process.

function encode(value) {
  return encodeURIComponent(String(value == null ? "" : value));
}

function createDaemonClient(bridge) {
  const b = bridge || (typeof window !== "undefined" && window.skillSwitch) || {};

  async function request(method, route, body) {
    if (!b || typeof b.daemonRequest !== "function") {
      return { ok: false, error: "bridge_unavailable" };
    }
    try {
      const result = await b.daemonRequest(method, route, body);
      if (!result || typeof result !== "object") {
        return { ok: false, error: "invalid_response" };
      }
      return result;
    } catch (error) {
      return { ok: false, error: "bridge_error" };
    }
  }

  async function status() {
    if (!b || typeof b.daemonStatus !== "function") {
      return { connected: false, reachable: false };
    }
    try {
      const result = await b.daemonStatus();
      return {
        connected: Boolean(result && result.connected),
        reachable: Boolean(result && result.reachable),
      };
    } catch (error) {
      return { connected: false, reachable: false };
    }
  }

  async function login(profile, secret) {
    if (!b || typeof b.providerStoreLogin !== "function") {
      return { ok: false, error: "bridge_unavailable" };
    }
    try {
      return await b.providerStoreLogin(profile, secret);
    } catch (error) {
      return { ok: false, error: "bridge_error" };
    }
  }

  async function logout() {
    if (!b || typeof b.providerStoreLogout !== "function") {
      return { ok: false, error: "bridge_unavailable" };
    }
    try {
      return await b.providerStoreLogout();
    } catch (error) {
      return { ok: false, error: "bridge_error" };
    }
  }

  function appPath(appId, suffix) {
    return "/api/apps/" + encode(appId) + (suffix || "");
  }

  function cardPath(appId, cardId, suffix) {
    return appPath(appId, "/providers") + "/" + encode(cardId) + (suffix || "");
  }

  return {
    request,
    status,
    login,
    logout,
    listCards: (appId) => request("GET", appPath(appId, "/providers")),
    createCard: (appId, payload) => request("POST", appPath(appId, "/providers"), payload),
    updateCard: (appId, cardId, payload) =>
      request("PUT", cardPath(appId, cardId), payload),
    deleteCard: (appId, cardId) => request("DELETE", cardPath(appId, cardId)),
    switchCard: (appId, cardId, payload) =>
      request("POST", cardPath(appId, cardId, "/switch"), payload || {}),
    switchOfficial: (appId, payload) =>
      request("POST", appPath(appId, "/switch-official"), payload || {}),
    appStatus: (appId) => request("GET", appPath(appId, "/status")),
    duplicateCard: (appId, cardId, payload) =>
      request("POST", cardPath(appId, cardId, "/duplicate"), payload || {}),
    reorderCards: (appId, order) =>
      request("POST", appPath(appId, "/providers/reorder"), { order }),
    speedtestCard: (appId, cardId, payload) =>
      request("POST", cardPath(appId, cardId, "/speedtest"), payload || {}),
    testCard: (appId, cardId, payload) =>
      request("POST", cardPath(appId, cardId, "/test"), payload || {}),
    fetchModels: (appId, cardId, payload) =>
      request("POST", cardPath(appId, cardId, "/fetch-models"), payload || {}),
    editorView: (appId, cardId) =>
      request("GET", cardPath(appId, cardId, "/editor-view")),
    claudePrefs: () => request("GET", "/api/apps/claude/preferences"),
    updateClaudePrefs: (changes) =>
      request("PUT", "/api/apps/claude/preferences", changes),
    queryPresets: (appId, query, category) => {
      const params = ["app=" + encode(appId)];
      if (query) params.push("query=" + encode(query));
      if (category && category !== "all") params.push("category=" + encode(category));
      return request("GET", "/api/presets?" + params.join("&"));
    },
    createFromPreset: (appId, payload) =>
      request("POST", appPath(appId, "/providers/from-preset"), payload),
    getSettings: () => request("GET", "/api/settings"),
    updateSettings: (payload) => request("PUT", "/api/settings", payload),
    listApps: () => request("GET", "/api/apps"),
    getAppSettings: (appId) => request("GET", appPath(appId, "/settings")),
    updateAppSettings: (appId, payload) =>
      request("PUT", appPath(appId, "/settings"), payload),
    listBackups: () => request("GET", "/api/backups"),
    createBackup: (label) => request("POST", "/api/backups", { label: label || "manual" }),
    restoreBackup: (backupId) =>
      request("POST", `/api/backups/${encode(backupId)}/restore`, {}),
    deleteBackup: (backupId) => request("DELETE", `/api/backups/${encode(backupId)}`),
    claudeImportPreview: () => request("GET", "/api/apps/claude-desktop/import-from-claude"),
    claudeImportApply: () =>
      request("POST", "/api/apps/claude-desktop/import-from-claude", {}),
    listUniversalProviders: () => request("GET", "/api/universal-providers"),
    createUniversalProvider: (payload) =>
      request("POST", "/api/universal-providers", payload),
    updateUniversalProvider: (id, payload) =>
      request("PUT", `/api/universal-providers/${encode(id)}`, payload),
    deleteUniversalProvider: (id) =>
      request("DELETE", `/api/universal-providers/${encode(id)}`),
    syncUniversalProvider: (id) =>
      request("POST", `/api/universal-providers/${encode(id)}/sync`, {}),
    duplicateUniversalProvider: (id, payload) =>
      request("POST", `/api/universal-providers/${encode(id)}/duplicate`, payload || {}),
    listIcons: () => request("GET", "/api/icons"),
    createIcon: (payload) => request("POST", "/api/icons", payload),
    renameIcon: (id, name) => request("PUT", `/api/icons/${encode(id)}`, { name }),
    deleteIcon: (id) => request("DELETE", `/api/icons/${encode(id)}`),
    routingStatus: () => request("GET", "/api/routing/status"),
    getRoutingService: () => request("GET", "/api/routing/service"),
    updateRoutingService: (payload) =>
      request("PUT", "/api/routing/service", payload || {}),
    startRoutingService: () => request("POST", "/api/routing/start", {}),
    stopRoutingService: () => request("POST", "/api/routing/stop", {}),
    rotateRoutingKey: () => request("POST", "/api/routing/rotate-key", {}),
    switchAllDirect: () => request("POST", "/api/routing/switch-all-direct", {}),
    getAppRouting: (appId) => request("GET", appPath(appId, "/routing")),
    updateAppRouting: (appId, payload) =>
      request("PUT", appPath(appId, "/routing"), payload || {}),
    updateRoutingQueue: (appId, queue) =>
      request("PUT", appPath(appId, "/routing/queue"), { queue }),
    getFailoverSettings: (appId) =>
      request("GET", appPath(appId, "/failover-settings")),
    updateFailoverSettings: (appId, payload) =>
      request("PUT", appPath(appId, "/failover-settings"), payload || {}),
    applyAppRouting: (appId, payload) =>
      request("POST", appPath(appId, "/routing/apply"), payload || {}),
    listMcp: () => request("GET", "/api/mcp"),
    mcpTemplates: () => request("GET", "/api/mcp/templates"),
    createMcpServer: (payload) => request("POST", "/api/mcp", payload || {}),
    updateMcpServer: (id, payload) =>
      request("PUT", `/api/mcp/${encode(id)}`, payload || {}),
    deleteMcpServer: (id) => request("DELETE", `/api/mcp/${encode(id)}`),
    updateMcpBindings: (id, bindings) =>
      request("PUT", `/api/mcp/${encode(id)}/bindings`, { bindings }),
    syncMcpServer: (id) =>
      request("POST", `/api/mcp/${encode(id)}/sync`, {}),
    syncAllMcp: () => request("POST", "/api/mcp/sync", {}),
    parseMcpConfig: (config) =>
      request("POST", "/api/mcp/parse", { config }),
    scanMcp: (appId) =>
      request(
        "POST",
        "/api/mcp/import-scan",
        appId ? { app_id: appId } : {}
      ),
    importMcp: (appId, names) =>
      request("POST", "/api/mcp/import", {
        app_id: appId,
        names: Array.isArray(names) ? names : undefined,
      }),
    testMcpServer: (id, payload) =>
      request("POST", `/api/mcp/${encode(id)}/test`, payload || {}),
    listPrompts: (appId, query) => {
      const params = [];
      if (appId) params.push("app=" + encode(appId));
      if (query) params.push("query=" + encode(query));
      return request("GET", "/api/prompts" + (params.length ? "?" + params.join("&") : ""));
    },
    getPrompt: (id) => request("GET", `/api/prompts/${encode(id)}`),
    createPrompt: (payload) => request("POST", "/api/prompts", payload || {}),
    updatePrompt: (id, payload) =>
      request("PUT", `/api/prompts/${encode(id)}`, payload || {}),
    deletePrompt: (id) => request("DELETE", `/api/prompts/${encode(id)}`),
    enablePrompt: (id) =>
      request("POST", `/api/prompts/${encode(id)}/enable`, {}),
    disablePrompt: (id) =>
      request("POST", `/api/prompts/${encode(id)}/disable`, {}),
    copyPrompt: (id, apps) =>
      request("POST", `/api/prompts/${encode(id)}/copy`, { apps }),
    importCurrentPrompt: (appId, name) =>
      request("POST", "/api/prompts/import-current", {
        app_id: appId,
        name: name || undefined,
      }),
    promptCurrent: (appId) =>
      request("GET", "/api/prompts/current?app=" + encode(appId)),
    listSkills: (appId, query) => {
      const params = [];
      if (appId) params.push("app=" + encode(appId));
      if (query) params.push("query=" + encode(query));
      return request("GET", "/api/skills" + (params.length ? "?" + params.join("&") : ""));
    },
    getSkill: (id) => request("GET", `/api/skills/${encode(id)}`),
    updateSkillBinding: (id, bindings) =>
      request("PUT", `/api/skills/${encode(id)}/bindings`, { bindings }),
    syncSkill: (id) => request("POST", `/api/skills/${encode(id)}/sync`, {}),
    resyncSkills: () => request("POST", "/api/skills/resync", {}),
    updateSkillSyncSettings: (payload) =>
      request("PUT", "/api/skills/sync-settings", payload || {}),
    listSkillBackups: () => request("GET", "/api/skills/backups"),
    restoreSkillBackup: (id) =>
      request("POST", `/api/skills/backups/${encode(id)}/restore`, {}),
    uninstallSkill: (id) => request("DELETE", `/api/skills/${encode(id)}`),
    listSkillRepos: () => request("GET", "/api/skills/repos"),
    createSkillRepo: (payload) => request("POST", "/api/skills/repos", payload || {}),
    updateSkillRepo: (id, payload) =>
      request("PUT", `/api/skills/repos/${encode(id)}`, payload || {}),
    deleteSkillRepo: (id) => request("DELETE", `/api/skills/repos/${encode(id)}`),
    discoverSkillRepo: (id) =>
      request("POST", `/api/skills/repos/${encode(id)}/discover`, {}),
    installSkillRepoSkill: (repoId, path, name) => {
      const body = {};
      if (path) body.path = path;
      if (name) body.name = name;
      return request("POST", `/api/skills/repos/${encode(repoId)}/install`, body);
    },
    installSkill: (payload) => request("POST", "/api/skills/install", payload || {}),
    scanLocalSkills: (appId) =>
      request(
        "GET",
        "/api/skills/local" + (appId ? "?app=" + encode(appId) : "")
      ),
    importLocalSkills: (appId, names) =>
      request("POST", "/api/skills/import-local", {
        app_id: appId,
        names: Array.isArray(names) ? names : undefined,
      }),
    checkSkillUpdates: () => request("POST", "/api/skills/check-updates", {}),
    updateSkill: (id) => request("POST", `/api/skills/${encode(id)}/update`, {}),
    updateAllSkills: () => request("POST", "/api/skills/update-all", {}),
    searchSkillsRegistry: (query) =>
      request(
        "GET",
        "/api/skills/discover?tab=skills_sh&query=" + encode(query || "")
      ),
    listPlugins: () => request("GET", "/api/plugins"),
    listAppPlugins: (appId) =>
      request("GET", `/api/plugins/${encode(appId)}`),
    runPluginAction: (appId, action, target) =>
      request("POST", `/api/plugins/${encode(appId)}/action`, { action, target }),
    listSessions: (options) => {
      const opts = options || {};
      const params = [];
      if (opts.app) params.push("app=" + encode(opts.app));
      if (opts.query) params.push("query=" + encode(opts.query));
      if (opts.group) params.push("group=" + encode(opts.group));
      if (opts.archive) params.push("archive=" + encode(opts.archive));
      return request("GET", "/api/sessions" + (params.length ? "?" + params.join("&") : ""));
    },
    searchSessionText: (query, appId) => {
      const params = ["q=" + encode(query || "")];
      if (appId) params.push("app=" + encode(appId));
      return request("GET", "/api/sessions/search?" + params.join("&"));
    },
    getSession: (id) => request("GET", `/api/sessions/${encode(id)}`),
    exportSession: (id) => request("GET", `/api/sessions/${encode(id)}/export`),
    resumeSession: (id) =>
      request("POST", `/api/sessions/${encode(id)}/resume`, {}),
    deleteSession: (id) => request("DELETE", `/api/sessions/${encode(id)}`),
    batchDeleteSessions: (ids) =>
      request("POST", "/api/sessions/batch-delete", { ids }),
    rescanSessions: (appId) =>
      request("POST", "/api/sessions/rescan", appId ? { app_id: appId } : {}),
    sessionLocations: () => request("GET", "/api/sessions/locations"),
    getSessionIndex: () => request("GET", "/api/sessions/index"),
    setSessionIndexEnabled: (enabled) =>
      request("PUT", "/api/sessions/index", { enabled }),
    getWorkspace: () => request("GET", "/api/workspace"),
    getWorkspaceFile: (filename) =>
      request("GET", `/api/workspace/files/${encode(filename)}`),
    saveWorkspaceFile: (filename, content) =>
      request("PUT", `/api/workspace/files/${encode(filename)}`, { content }),
    listDailyMemory: () => request("GET", "/api/workspace/daily-memory"),
    searchDailyMemory: (query) =>
      request(
        "GET",
        "/api/workspace/daily-memory/search?q=" + encode(query || "")
      ),
    getDailyMemory: (filename) =>
      request("GET", `/api/workspace/daily-memory/${encode(filename)}`),
    saveDailyMemory: (filename, content) =>
      request("PUT", `/api/workspace/daily-memory/${encode(filename)}`, { content }),
    deleteDailyMemory: (filename) =>
      request("DELETE", `/api/workspace/daily-memory/${encode(filename)}`),
    getHermesMemory: () => request("GET", "/api/workspace/hermes/memory"),
    getHermesMemoryKind: (kind) =>
      request("GET", `/api/workspace/hermes/memory/${encode(kind)}`),
    updateHermesMemory: (kind, payload) =>
      request(
        "PUT",
        `/api/workspace/hermes/memory/${encode(kind)}`,
        payload || {}
      ),
    usageQuery: (path, options) => {
      const opts = options || {};
      const params = [];
      for (const key of [
        "range",
        "start",
        "end",
        "app",
        "card",
        "model",
        "provider",
        "source",
        "status",
        "limit",
        "offset",
      ]) {
        const value = opts[key];
        if (value !== undefined && value !== null && value !== "") {
          params.push(key + "=" + encode(value));
        }
      }
      return request(
        "GET",
        `/api/usage/${path}` + (params.length ? "?" + params.join("&") : "")
      );
    },
    usageSummary: (options) => {
      const opts = options || {};
      const params = [];
      for (const key of ["range", "start", "end", "app", "card", "model", "provider", "source", "status"]) {
        const value = opts[key];
        if (value !== undefined && value !== null && value !== "") {
          params.push(key + "=" + encode(value));
        }
      }
      return request("GET", "/api/usage/summary" + (params.length ? "?" + params.join("&") : ""));
    },
    usageTrends: (options) => {
      const opts = options || {};
      const params = [];
      for (const key of ["range", "start", "end", "app", "card", "model", "provider", "source", "status"]) {
        const value = opts[key];
        if (value !== undefined && value !== null && value !== "") {
          params.push(key + "=" + encode(value));
        }
      }
      return request("GET", "/api/usage/trends" + (params.length ? "?" + params.join("&") : ""));
    },
    usageHeatmap: (options) => {
      const opts = options || {};
      const params = [];
      for (const key of ["range", "start", "end", "app", "card", "model", "provider", "source", "status"]) {
        const value = opts[key];
        if (value !== undefined && value !== null && value !== "") {
          params.push(key + "=" + encode(value));
        }
      }
      return request("GET", "/api/usage/heatmap" + (params.length ? "?" + params.join("&") : ""));
    },
    usageLogs: (options) => {
      const opts = options || {};
      const params = [];
      for (const key of ["range", "start", "end", "app", "card", "model", "provider", "source", "status", "limit", "offset"]) {
        const value = opts[key];
        if (value !== undefined && value !== null && value !== "") {
          params.push(key + "=" + encode(value));
        }
      }
      return request("GET", "/api/usage/logs" + (params.length ? "?" + params.join("&") : ""));
    },
    usageProviders: (options) => {
      const opts = options || {};
      const params = [];
      for (const key of ["range", "start", "end", "app", "card", "model", "provider", "source", "status"]) {
        const value = opts[key];
        if (value !== undefined && value !== null && value !== "") {
          params.push(key + "=" + encode(value));
        }
      }
      return request("GET", "/api/usage/providers" + (params.length ? "?" + params.join("&") : ""));
    },
    usageModels: (options) => {
      const opts = options || {};
      const params = [];
      for (const key of ["range", "start", "end", "app", "card", "model", "provider", "source", "status"]) {
        const value = opts[key];
        if (value !== undefined && value !== null && value !== "") {
          params.push(key + "=" + encode(value));
        }
      }
      return request("GET", "/api/usage/models" + (params.length ? "?" + params.join("&") : ""));
    },
    usageFilters: () => request("GET", "/api/usage/filters"),
    syncUsage: (payload) => request("POST", "/api/usage/sync", payload || {}),
    listPricing: (query) =>
      request("GET", "/api/pricing" + (query ? "?query=" + encode(query) : "")),
    createPricing: (payload) => request("POST", "/api/pricing", payload || {}),
    updatePricing: (modelId, payload) =>
      request("PUT", `/api/pricing/${encode(modelId)}`, payload || {}),
    deletePricing: (modelId) =>
      request("DELETE", `/api/pricing/${encode(modelId)}`),
    updateExchangeRates: (rates) =>
      request("PUT", "/api/pricing/exchange-rates", { rates: rates || {} }),
    importPricingModelsDev: (payload) =>
      request("POST", "/api/pricing/import-models-dev", payload || {}),
    backfillPricingCosts: (payload) =>
      request("POST", "/api/pricing/backfill", payload || {}),
    getAccountSettings: () => request("GET", "/api/accounts/settings"),
    updateAccountSettings: (payload) =>
      request("PUT", "/api/accounts/settings", payload || {}),
    listAccountTypes: () => request("GET", "/api/accounts/types"),
    listAccounts: (type) =>
      request("GET", "/api/accounts" + (type ? "?type=" + encode(type) : "")),
    getAccount: (id) => request("GET", `/api/accounts/${encode(id)}`),
    updateAccount: (id, payload) =>
      request("PUT", `/api/accounts/${encode(id)}`, payload || {}),
    deleteAccount: (id) => request("DELETE", `/api/accounts/${encode(id)}`),
    startAccountLogin: (type, label) =>
      request(
        "POST",
        `/api/accounts/${encode(type)}/login/start`,
        label ? { label } : {}
      ),
    pollAccountLogin: (type, payload) =>
      request("POST", `/api/accounts/${encode(type)}/login/poll`, payload || {}),
    setDefaultAccount: (id) =>
      request("POST", `/api/accounts/${encode(id)}/default`, {}),
    refreshAccount: (id) =>
      request("POST", `/api/accounts/${encode(id)}/refresh`, {}),
    removeAccount: (id) =>
      request("POST", `/api/accounts/${encode(id)}/remove`, {}),
    accountBindings: (id) =>
      request("GET", `/api/accounts/${encode(id)}/bindings`),
    bindAccountCard: (id, cardId) =>
      request("POST", `/api/accounts/${encode(id)}/bind/${encode(cardId)}`, {}),
    unbindAccountCard: (id, cardId) =>
      request("DELETE", `/api/accounts/${encode(id)}/bind/${encode(cardId)}`),
    listQuotaTemplates: () => request("GET", "/api/quota/templates"),
    listQuotaConfigs: () => request("GET", "/api/quota/configs"),
    getQuotaConfig: (cardId) =>
      request("GET", `/api/quota/${encode(cardId)}/config`),
    updateQuotaConfig: (cardId, payload) =>
      request("PUT", `/api/quota/${encode(cardId)}/config`, payload || {}),
    deleteQuotaConfig: (cardId) =>
      request("DELETE", `/api/quota/${encode(cardId)}/config`),
    testQuotaConfig: (cardId, payload) =>
      request("POST", `/api/quota/${encode(cardId)}/test`, payload || {}),
    refreshQuotaConfig: (cardId) =>
      request("POST", `/api/quota/${encode(cardId)}/refresh`, {}),
    listTools: () => request("GET", "/api/tools"),
    toolsEnv: () => request("GET", "/api/tools/env"),
    runToolAction: (toolId, payload) =>
      request("POST", `/api/tools/${encode(toolId)}/action`, payload || {}),
    wslDistros: () => request("GET", "/api/tools/wsl"),
    wslTools: (distro) => request("GET", `/api/tools/wsl/${encode(distro)}`),
    runWslToolAction: (distro, payload) =>
      request("POST", `/api/tools/wsl/${encode(distro)}/action`, payload || {}),
    listProjects: () => request("GET", "/api/projects"),
    activeProject: () => request("GET", "/api/projects/active"),
    getProject: (id) => request("GET", `/api/projects/${encode(id)}`),
    createProject: (payload) => request("POST", "/api/projects", payload || {}),
    updateProject: (id, payload) =>
      request("PUT", `/api/projects/${encode(id)}`, payload || {}),
    deleteProject: (id) => request("DELETE", `/api/projects/${encode(id)}`),
    captureProject: (id) =>
      request("POST", `/api/projects/${encode(id)}/capture`, {}),
    switchProject: (id) =>
      request("POST", `/api/projects/${encode(id)}/switch`, {}),
    getCloudSyncConfig: () => request("GET", "/api/cloud/sync/config"),
    cloudSyncStatus: () => request("GET", "/api/cloud/sync/status"),
    updateCloudSyncConfig: (payload) =>
      request("PUT", "/api/cloud/sync/config", payload || {}),
    testCloudSync: () => request("POST", "/api/cloud/sync/test", {}),
    uploadCloudSync: () => request("POST", "/api/cloud/sync/upload", {}),
    downloadCloudSync: () => request("POST", "/api/cloud/sync/download", {}),
    restoreCloudSync: (payload) =>
      request("POST", "/api/cloud/sync/restore", payload || {}),
    dataInfo: () => request("GET", "/api/data/info"),
    exportSql: (includeUsage) =>
      request("GET", "/api/data/sql/export" + (includeUsage ? "?include_usage=1" : "")),
    importSql: (payload) => request("POST", "/api/data/sql/import", payload || {}),
    listDbBackups: () => request("GET", "/api/data/db-backups"),
    createDbBackup: (label) =>
      request("POST", "/api/data/db-backups", { label: label || "manual" }),
    updateDbBackupSettings: (payload) =>
      request("PUT", "/api/data/db-backups/settings", payload || {}),
    restoreDbBackup: (id) =>
      request("POST", `/api/data/db-backups/${encode(id)}/restore`, {}),
    renameDbBackup: (id, label) =>
      request("POST", `/api/data/db-backups/${encode(id)}/rename`, { label }),
    deleteDbBackup: (id) =>
      request("DELETE", `/api/data/db-backups/${encode(id)}`),
    deepLinkInfo: () => request("GET", "/api/deeplinks/info"),
    previewDeepLink: (url) => request("POST", "/api/deeplinks/preview", { url }),
    networkDiagnostics: (options) => {
      const opts = options || {};
      return request(
        "GET",
        "/api/diagnostics/network" + (opts.external ? "?external=1" : "")
      );
    },
    checkAppUpdate: () => request("GET", "/api/updates/check"),
  };
}

module.exports = { createDaemonClient };
