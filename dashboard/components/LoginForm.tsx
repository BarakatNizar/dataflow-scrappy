"use client";

import { useState } from "react";
import type { FormEvent } from "react";
import { useRouter } from "next/navigation";

export default function LoginForm() {
  const router = useRouter();
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const response = await fetch("/api/v1/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ username, password }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(result.detail || "Unable to sign in.");
      router.replace("/");
      router.refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to sign in.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="login-page">
      <aside className="login-aside">
        <div className="brand-lockup"><span className="brand-mark">D</span><span>dataflow<span className="brand-dot">.</span></span></div>
        <div className="login-pitch">
          <p className="eyebrow">DATA COLLECTION WORKSPACE</p>
          <h1>Turn trusted sources into usable data.</h1>
          <p className="muted-copy">Run controlled extractions, keep every result organized, and understand what is happening across your collection workflow.</p>
          <div className="login-feature"><span>01</span> Allowlisted sources only</div>
          <div className="login-feature"><span>02</span> Structured JSON and HTML output</div>
          <div className="login-feature"><span>03</span> Searchable extraction history</div>
        </div>
        <p className="login-footer">Built for deliberate, reliable data collection.</p>
      </aside>
      <section className="login-panel">
        <div className="login-card">
          <div className="mobile-brand brand-lockup"><span className="brand-mark">D</span><span>dataflow<span className="brand-dot">.</span></span></div>
          <p className="eyebrow">WORKSPACE ACCESS</p>
          <h2>Welcome back</h2>
          <p className="muted-copy">Sign in with the dashboard credentials configured by your operator.</p>
          <form onSubmit={submit} className="login-form">
            <label htmlFor="username">Username</label>
            <input id="username" autoComplete="username" value={username} onChange={(event) => setUsername(event.target.value)} required />
            <label htmlFor="password">Password</label>
            <input id="password" type="password" autoComplete="current-password" value={password} onChange={(event) => setPassword(event.target.value)} required />
            {error ? <div className="form-error" role="alert">{error}</div> : null}
            <button type="submit" className="primary-button login-submit" disabled={busy}>
              {busy ? "Signing in…" : "Sign in to DataFlow"} <span aria-hidden="true">→</span>
            </button>
          </form>
          <p className="login-security"><span className="security-dot" /> Protected workspace · HttpOnly session</p>
        </div>
      </section>
    </main>
  );
}
