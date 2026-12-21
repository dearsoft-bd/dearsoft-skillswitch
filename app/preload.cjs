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
  gateStatus: () => ipcRenderer.invoke("ss:gateStatus"),
  gateSaveFix: (payload) => ipcRenderer.invoke("ss:gateSaveFix", payload),
  gateTest: (kind) => ipcRenderer.invoke("ss:gateTest", kind),
  gateOpenUi: () => ipcRenderer.invoke("ss:gateOpenUi"),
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
  version: () => ipcRenderer.invoke("ss:version"),
});
