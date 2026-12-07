import React from "react";

export function Login({ onLogin, api }: { onLogin: (t: string) => void; api: string }) {
  const [profile, setProfile] = React.useState("founder");
  const [secret, setSecret] = React.useState("");
  const [err, setErr] = React.useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setErr("");
    try {
      const r = await fetch(`${api}/api/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ profile, secret }),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || "login failed");
      onLogin(data.token);
    } catch (e: any) {
      setErr(String(e.message || e));
    }
  }

  return (
    <div className="login">
      <h1>DearSoft SkillSwitch</h1>
      <p>Sign in once; the Zero-Token Skills Engine stays active 24/7.</p>
      <form onSubmit={submit}>
        <label>
          Profile
          <input value={profile} onChange={(e) => setProfile(e.target.value)} />
        </label>
        <label>
          Account Key / Passphrase
          <input type="password" value={secret} onChange={(e) => setSecret(e.target.value)} />
        </label>
        {err && <div className="err">{err}</div>}
        <button type="submit">Sign in</button>
      </form>
    </div>
  );
}