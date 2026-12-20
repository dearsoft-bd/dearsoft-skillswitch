"use strict";

const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("skillSwitch", {
  snapshot: () => ipcRenderer.invoke("ss:snapshot"),
  enforce: (appId) => ipcRenderer.invoke("ss:enforce", appId || null),
  rollback: (appId) => ipcRenderer.invoke("ss:rollback", appId),
  setAutoHeal: (on) => ipcRenderer.invoke("ss:autoHeal", Boolean(on)),
  setAutoStart: (on) => ipcRenderer.invoke("ss:setAutoStart", Boolean(on)),
  openConfig: (appId) => ipcRenderer.invoke("ss:openConfig", appId),
  openSkillsDir: () => ipcRenderer.invoke("ss:openSkillsDir"),
  connectEngine: () => ipcRenderer.invoke("ss:connectEngine"),
  setAutoUpdate: (on) => ipcRenderer.invoke("ss:autoUpdate", Boolean(on)),
  syncNow: () => ipcRenderer.invoke("ss:syncNow"),
  updateSkills: () => ipcRenderer.invoke("ss:updateSkills"),
  setTokenGate: (on) => ipcRenderer.invoke("ss:setTokenGate", Boolean(on)),
  decideToken: (id, approved) => ipcRenderer.invoke("ss:decideToken", id, Boolean(approved)),
  providers: () => ipcRenderer.invoke("ss:providers"),
  providerStoreStatus: () => ipcRenderer.invoke("ss:providerStoreStatus"),
  providerStoreLogin: (profile, secret) => ipcRenderer.invoke("ss:providerStoreLogin", profile, secret),
  providerStoreLogout: () => ipcRenderer.invoke("ss:providerStoreLogout"),
  providerProfiles: () => ipcRenderer.invoke("ss:providerProfiles"),
  activeProvider: () => ipcRenderer.invoke("ss:activeProvider"),
  routingConfig: () => ipcRenderer.invoke("ss:routingConfig"),
  saveRoutingConfig: (config) => ipcRenderer.invoke("ss:saveRoutingConfig", config),
  activateProvider: (id, model) => ipcRenderer.invoke("ss:activateProvider", id, model),
  clearActiveProvider: () => ipcRenderer.invoke("ss:clearActiveProvider"),
  providerUsage: () => ipcRenderer.invoke("ss:providerUsage"),
  saveProviderProfile: (profile) => ipcRenderer.invoke("ss:saveProviderProfile", profile),
  deleteProviderProfile: (id) => ipcRenderer.invoke("ss:deleteProviderProfile", id),
  testProviderProfile: (id) => ipcRenderer.invoke("ss:testProviderProfile", id),
  exportProviderProfiles: () => ipcRenderer.invoke("ss:exportProviderProfiles"),
  importProviderProfiles: () => ipcRenderer.invoke("ss:importProviderProfiles"),
  configurationProfiles: () => ipcRenderer.invoke("ss:configurationProfiles"),
  createConfigurationProfile: (name) => ipcRenderer.invoke("ss:createConfigurationProfile", name),
  activateConfigurationProfile: (id) => ipcRenderer.invoke("ss:activateConfigurationProfile", id),
  deleteConfigurationProfile: (id) => ipcRenderer.invoke("ss:deleteConfigurationProfile", id),
  exportConfigurationProfiles: () => ipcRenderer.invoke("ss:exportConfigurationProfiles"),
  importConfigurationProfiles: () => ipcRenderer.invoke("ss:importConfigurationProfiles"),
  githubState: () => ipcRenderer.invoke("ss:githubState"),
  githubConnect: (token) => ipcRenderer.invoke("ss:githubConnect", token),
  githubDisconnect: () => ipcRenderer.invoke("ss:githubDisconnect"),
  importSkill: (url) => ipcRenderer.invoke("ss:importSkill", url),
  importFolder: () => ipcRenderer.invoke("ss:importFolder"),
  setAutoDetect: (on) => ipcRenderer.invoke("ss:autoDetect", Boolean(on)),
  detectNow: () => ipcRenderer.invoke("ss:detectNow"),
  addDetectFolder: () => ipcRenderer.invoke("ss:addDetectFolder"),
  selfCheck: () => ipcRenderer.invoke("ss:selfCheck"),
  copyText: (text) => ipcRenderer.invoke("ss:copyText", text),
  openUrl: (url) => ipcRenderer.invoke("ss:openUrl", url),
  setProviderKey: (id, key) => ipcRenderer.invoke("ss:setProviderKey", id, key),
  testProvider: (id, key) => ipcRenderer.invoke("ss:testProvider", id, key),
  openProvider: (id) => ipcRenderer.invoke("ss:openProvider", id),
  restoreAll: () => ipcRenderer.invoke("ss:restoreAll"),
  uninstall: () => ipcRenderer.invoke("ss:uninstall"),
  onPermission: (cb) => {
    const listener = (_e, payload) => cb(payload);
    ipcRenderer.on("ss:permission", listener);
    return () => ipcRenderer.removeListener("ss:permission", listener);
  },
  onEvent: (cb) => {
    const listener = (_event, payload) => cb(payload);
    ipcRenderer.on("ss:event", listener);
    return () => ipcRenderer.removeListener("ss:event", listener);
  },
  daemonStatus: () => ipcRenderer.invoke("ss:daemonStatus"),
  daemonRequest: (method, route, body) => ipcRenderer.invoke("ss:daemonRequest", method, route, body),
  setLanguage: (language) => ipcRenderer.invoke("ss:setLanguage", language),
  version: () => ipcRenderer.invoke("ss:version"),
});
