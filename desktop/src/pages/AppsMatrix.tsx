import React from "react";

const APPS = ["vscode", "claude", "codex", "gemini", "copilot", "opencode", "hermes", "cc-switch", "dearsoft-ai"];

export function AppsMatrix({ api, token }: { api: string; token: string }) {
  const [status, setStatus] = React.useState<any>(null);
  const [busy, setBusy] = React.useState(false);

  async function refresh() {
    const r = await fetch(`${api}/api/guard/status`);
    setStatus(await r.json());
  }
  React.useEffect(() => {
    refresh();
    const t = setInterval(refresh, 5000);
    return () => clearInterval(t);
  }, []);

  async function enforceAll() {
    setBusy(true);
    await fetch(`${api}/api/guard/enforce`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
      body: JSON.stringify({}),
    });
    await refresh();
    setBusy(false);
  }

  return (
    <div className="apps">
      <h2>App Matrix</h2>
      <p>Engine: {status?.engine?.skills ?? "…"} skills loaded</p>
      <button onClick={enforceAll} disabled={busy}>
        {busy ? "Configuring…" : "Configure All + VS Code"}
      </button>
      <table>
        <thead>
          <tr><th>App</th><th>Guarded</th></tr>
        </thead>
        <tbody>
          {APPS.map((a) => (
            <tr key={a}>
              <td>{a}</td>
              <td>{status?.apps?.[a]?.guarded ? "✅" : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}