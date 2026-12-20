#!/usr/bin/env python3
"""Idempotently patch app/main.cjs for M5i deep-link protocol + silent start."""

from __future__ import annotations

import sys
from pathlib import Path

HELPERS = '''const desktopIntegration = require("./engine/desktop-integration.cjs");
let pendingDeepLink = null;

function registerProtocolClients() {
  for (const scheme of desktopIntegration.PROTOCOL_SCHEMES) {
    try {
      if (process.defaultApp) {
        const reg = desktopIntegration.protocolRegistration(scheme, process.execPath, {
          isDefaultApp: true,
          scriptPath: process.argv[1],
        });
        if (reg) app.setAsDefaultProtocolClient(scheme, reg.execPath, reg.args);
      } else {
        app.setAsDefaultProtocolClient(scheme);
      }
    } catch {
      /* protocol registration is best-effort */
    }
  }
}

function handleDeepLinkArgv(argv) {
  const link = desktopIntegration.extractDeepLinkFromArgv(argv);
  if (!link) return false;
  pendingDeepLink = link;
  try {
    pushEvent({
      type: "deep_link",
      ok: true,
      detail: link.slice(0, 200),
      at: new Date().toISOString(),
    });
  } catch {
    /* ignore */
  }
  return true;
}
'''

PATCHES = [
    (
        "desktop integration require",
        'const { getAutoStartState, setAutoStart } = require("./engine/autostart.cjs");\n',
        'const { getAutoStartState, setAutoStart } = require("./engine/autostart.cjs");\n'
        'const desktopIntegration = require("./engine/desktop-integration.cjs");\n'
        'let pendingDeepLink = null;\n',
        "desktop-integration.cjs",
    ),
    (
        "desktop helpers",
        "function registerIpc() {\n",
        '''function registerProtocolClients() {
  for (const scheme of desktopIntegration.PROTOCOL_SCHEMES) {
    try {
      if (process.defaultApp) {
        const reg = desktopIntegration.protocolRegistration(scheme, process.execPath, {
          isDefaultApp: true,
          scriptPath: process.argv[1],
        });
        if (reg) app.setAsDefaultProtocolClient(scheme, reg.execPath, reg.args);
      } else {
        app.setAsDefaultProtocolClient(scheme);
      }
    } catch {
      /* protocol registration is best-effort */
    }
  }
}

function handleDeepLinkArgv(argv) {
  const link = desktopIntegration.extractDeepLinkFromArgv(argv);
  if (!link) return false;
  pendingDeepLink = link;
  try {
    pushEvent({
      type: "deep_link",
      ok: true,
      detail: link.slice(0, 200),
      at: new Date().toISOString(),
    });
  } catch {
    /* ignore */
  }
  return true;
}

function registerIpc() {
''',
        "function registerProtocolClients()",
    ),
    (
        "second-instance deep link",
        '  app.on("second-instance", showWindow);\n',
        '  app.on("second-instance", (_event, argv) => {\n'
        "    handleDeepLinkArgv(argv);\n"
        "    showWindow();\n"
        "  });\n",
        "handleDeepLinkArgv(argv);\n    showWindow();",
    ),
    (
        "open-url handler",
        '  app.whenReady().then(() => {\n',
        '  app.on("open-url", (event, url) => {\n'
        "    event.preventDefault();\n"
        "    handleDeepLinkArgv([url]);\n"
        "    if (app.isReady()) showWindow();\n"
        "  });\n"
        "  app.whenReady().then(() => {\n"
        "    registerProtocolClients();\n"
        "    handleDeepLinkArgv(process.argv);\n",
        "registerProtocolClients();\n    handleDeepLinkArgv(process.argv);",
    ),
    (
        "silent start",
        '    if (!process.argv.includes("--hidden")) createWindow();\n',
        '    if (!desktopIntegration.shouldStartHidden(loadSettings(), process.argv)) createWindow();\n',
        "desktopIntegration.shouldStartHidden",
    ),
]


def main() -> int:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("app/main.cjs")
    text = target.read_text(encoding="utf-8")
    for name, anchor, replacement, marker in PATCHES:
        if marker in text:
            print(f"skip (already patched): {name}")
            continue
        if anchor not in text:
            print(f"ERROR: anchor not found for {name}", file=sys.stderr)
            return 1
        text = text.replace(anchor, replacement, 1)
        print(f"patched: {name}")
    target.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
