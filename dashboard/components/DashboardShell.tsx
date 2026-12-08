"use client";

import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";

type Source = { id: string; name: string; hostname: string; enabled: boolean | number; created_at: string };
type Run = {
  id: string; source_id: string; source_url: string;
  status: "queued" | "running" | "succeeded" | "failed";
  content_type?: string | null; upstream_status?: number | null;
  title?: string | null; text?: string | null; data?: unknown;
  error?: string | null; created_at: string; finished_at?: string | null;
  duration_ms?: number | null;
};
type Overview = {
  total_runs: number; successful_runs: number; failed_runs: number;
  success_rate: number; average_duration_ms: number; enabled_sources: number;
  daily: { date: string; total: number; succeeded: number }[];
};
type SettingsView = {
  environment: string; database: string; database_url_configured: boolean;
  queue_backend: string; queue_broker_configured: boolean;
  queue_encryption_key_configured: boolean; pending_queue_dispatches: number;
  request_timeout_seconds: number; max_response_bytes: number;
  max_concurrent_extractions: number; max_extractions_per_minute: number;
  session_ttl_hours: number;
  secure_cookies: boolean; api_version: string;
};
type Workspace = { id: string; name: string; role: string; created_at: string };
type Member = { id: string; membership_id: string; username: string; display_name: string; email?: string | null; role: string; is_active: boolean };
type ApiKey = { id: string; name: string; prefix: string; scopes: string[]; created_at: string; expires_at?: string | null; last_used_at?: string | null; revoked_at?: string | null };
type AuditItem = { id: string; actor_id?: string | null; action: string; resource_type: string; resource_id?: string | null; metadata: Record<string, unknown>; created_at: string };
type Tab = "Overview" | "Runs" | "Sources" | "Members" | "Audit" | "Settings";

async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  headers.set("X-Requested-With", "DataFlow-Dashboard");
  const response = await fetch("/api/v1" + path, {
    ...init, headers, credentials: "same-origin", cache: "no-store",
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.detail || "The request could not be completed.");
  return payload as T;
}

function formatDate(value: string) {
  return new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(value));
}
function formatDuration(value?: number | null) {
  if (value === undefined || value === null) return "—";
  return value >= 1000 ? (value / 1000).toFixed(2) + " s" : value + " ms";
}
function StatusPill({ status }: { status: Run["status"] }) {
  return <span className={"status-pill status-" + status}>{status}</span>;
}
function EmptyState({ title, detail }: { title: string; detail: string }) {
  return <div className="empty-state"><div className="empty-icon">⌁</div><h3>{title}</h3><p>{detail}</p></div>;
}

export default function DashboardShell() {
  const [username, setUsername] = useState("");
  const [userRole, setUserRole] = useState("member");
  const [workspaceId, setWorkspaceId] = useState("");
  const [workspaces, setWorkspaces] = useState<Workspace[]>([]);
  const [members, setMembers] = useState<Member[]>([]);
  const [apiKeys, setApiKeys] = useState<ApiKey[]>([]);
  const [auditEvents, setAuditEvents] = useState<AuditItem[]>([]);
  const [createdApiKey, setCreatedApiKey] = useState("");
  const [memberUsername, setMemberUsername] = useState("");
  const [memberDisplayName, setMemberDisplayName] = useState("");
  const [memberPassword, setMemberPassword] = useState("");
  const [memberRole, setMemberRole] = useState("member");
  const [apiKeyName, setApiKeyName] = useState("");
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [tab, setTab] = useState<Tab>("Overview");
  const [overview, setOverview] = useState<Overview | null>(null);
  const [runs, setRuns] = useState<Run[]>([]);
  const [sources, setSources] = useState<Source[]>([]);
  const [settings, setSettings] = useState<SettingsView | null>(null);
  const [selectedRun, setSelectedRun] = useState<Run | null>(null);
  const [url, setUrl] = useState("");
  const [sourceName, setSourceName] = useState("");
  const [hostname, setHostname] = useState("");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [totalRuns, setTotalRuns] = useState(0);
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [toast, setToast] = useState("");

  const refresh = useCallback(async () => {
    const [stats, sourceItems] = await Promise.all([api<Overview>("/overview"), api<Source[]>("/sources")]);
    const params = new URLSearchParams({ limit: "20", offset: String(offset) });
    if (statusFilter) params.set("status", statusFilter);
    if (search.trim()) params.set("query", search.trim());
    const history = await api<{ items: Run[]; total: number }>("/extractions?" + params.toString());
    setOverview(stats); setSources(sourceItems); setRuns(history.items); setTotalRuns(history.total);
  }, [offset, search, statusFilter]);

  useEffect(() => {
    let alive = true;
    api<{ username: string; role: string; workspace_id: string; workspaces: Workspace[] }>("/auth/me")
      .then(async (identity) => {
        if (!alive) return;
        setUsername(identity.username);
        setUserRole(identity.role);
        setWorkspaceId(identity.workspace_id);
        setWorkspaces(identity.workspaces);
        try {
          await refresh();
          if (alive) setLoading(false);
        } catch {
          if (alive) window.location.assign("/login");
        }
      })
      .catch(() => { if (alive) window.location.assign("/login"); });
    return () => { alive = false; };
  }, [refresh]);

  useEffect(() => {
    if (!toast) return;
    const id = window.setTimeout(() => setToast(""), 3800);
    return () => window.clearTimeout(id);
  }, [toast]);

  useEffect(() => {
    if (!runs.some((run) => run.status === "queued" || run.status === "running")) return;
    const id = window.setInterval(() => { refresh().catch(() => undefined); }, 3000);
    return () => window.clearInterval(id);
  }, [runs, refresh]);

  const maxDaily = useMemo(() => Math.max(1, ...(overview?.daily.map((item) => item.total) ?? [1])), [overview]);

  async function createExtraction(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true);
    try {
      const result = await api<Run>("/extractions", { method: "POST", body: JSON.stringify({ url }) });
      setSelectedRun(result);
      setUrl("");
      setToast(result.status === "queued"
        ? "Extraction queued. DataFlow will update its status automatically."
        : "Extraction completed and saved to history.");
      await refresh();
    } catch (reason) {
      setToast(reason instanceof Error ? reason.message : "Extraction failed.");
      await refresh().catch(() => undefined);
    } finally { setBusy(false); }
  }

  async function addSource(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true);
    try {
      await api<Source>("/sources", { method: "POST", body: JSON.stringify({ name: sourceName, hostname }) });
      setSourceName(""); setHostname(""); setToast("Source added to your allowlist."); await refresh();
    } catch (reason) {
      setToast(reason instanceof Error ? reason.message : "Could not add source.");
    } finally { setBusy(false); }
  }

  async function toggleSource(source: Source) {
    try {
      await api("/sources/" + source.id + "?enabled=" + String(!Boolean(source.enabled)), { method: "PATCH" });
      await refresh(); setToast(source.enabled ? "Source disabled." : "Source enabled.");
    } catch (reason) { setToast(reason instanceof Error ? reason.message : "Could not update source."); }
  }

  async function openRun(run: Run) {
    try { setSelectedRun(await api<Run>("/extractions/" + run.id)); }
    catch (reason) { setToast(reason instanceof Error ? reason.message : "Could not load extraction."); }
  }

  async function removeRun(run: Run) {
    if (!window.confirm("Delete this extraction record and its stored result?")) return;
    try {
      await api("/extractions/" + run.id, { method: "DELETE" });
      setSelectedRun(null); await refresh(); setToast("Extraction record deleted.");
    } catch (reason) { setToast(reason instanceof Error ? reason.message : "Could not delete record."); }
  }

  async function loadSettings() {
    try {
      setSettings(await api<SettingsView>("/settings"));
      if (userRole === "owner" || userRole === "admin") setApiKeys(await api<ApiKey[]>("/api-keys"));
    } catch (reason) { setToast(reason instanceof Error ? reason.message : "Could not load settings."); }
  }

  async function loadMembers() {
    try { setMembers(await api<Member[]>("/members")); }
    catch (reason) { setToast(reason instanceof Error ? reason.message : "Could not load workspace members."); }
  }

  async function loadAudit() {
    try {
      const result = await api<{ items: AuditItem[] }>("/audit?limit=50");
      setAuditEvents(result.items);
    } catch (reason) { setToast(reason instanceof Error ? reason.message : "Could not load audit events."); }
  }

  async function createWorkspace() {
    const name = window.prompt("Name your new workspace");
    if (!name || name.trim().length < 2) return;
    try {
      const created = await api<Workspace>("/workspaces", {
        method: "POST",
        body: JSON.stringify({ name: name.trim() }),
      });
      const identity = await api<{ role: string; workspaces: Workspace[] }>("/auth/me");
      setWorkspaceId(created.id);
      setWorkspaces(identity.workspaces);
      setUserRole(identity.role);
      setSelectedRun(null);
      setMembers([]);
      setApiKeys([]);
      setAuditEvents([]);
      await refresh();
      setToast("Workspace created and selected.");
    } catch (reason) {
      setToast(reason instanceof Error ? reason.message : "Could not create workspace.");
    }
  }

  async function changePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    try {
      await api("/auth/change-password", {
        method: "POST",
        body: JSON.stringify({
          current_password: currentPassword,
          new_password: newPassword,
        }),
      });
      setCurrentPassword("");
      setNewPassword("");
      setToast("Password updated. Other active sessions have been revoked.");
    } catch (reason) {
      setToast(reason instanceof Error ? reason.message : "Could not update password.");
    } finally { setBusy(false); }
  }

  async function switchWorkspace(nextId: string) {
    try {
      const result = await api<{ id: string }>("/workspaces/" + nextId + "/switch", { method: "POST" });
      setWorkspaceId(result.id);
      const identity = await api<{ role: string; workspaces: Workspace[] }>("/auth/me");
      setUserRole(identity.role);
      setWorkspaces(identity.workspaces);
      setSelectedRun(null);
      setMembers([]);
      setApiKeys([]);
      setAuditEvents([]);
      await refresh();
      setToast("Workspace switched.");
    } catch (reason) { setToast(reason instanceof Error ? reason.message : "Could not switch workspace."); }
  }

  async function addMember(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true);
    try {
      await api<Member>("/members", { method: "POST", body: JSON.stringify({
        username: memberUsername, display_name: memberDisplayName,
        password: memberPassword, role: memberRole,
      }) });
      setMemberUsername(""); setMemberDisplayName(""); setMemberPassword("");
      await loadMembers(); setToast("Workspace member created.");
    } catch (reason) { setToast(reason instanceof Error ? reason.message : "Could not create member."); }
    finally { setBusy(false); }
  }

  async function changeMemberRole(member: Member, role: string) {
    try {
      await api("/members/" + member.membership_id, { method: "PATCH", body: JSON.stringify({ role }) });
      await loadMembers(); setToast("Member role updated.");
    } catch (reason) { setToast(reason instanceof Error ? reason.message : "Could not update member role."); }
  }

  async function removeMember(member: Member) {
    if (!window.confirm("Remove " + member.username + " from this workspace?")) return;
    try {
      await api("/members/" + member.membership_id, { method: "DELETE" });
      await loadMembers(); setToast("Workspace membership removed.");
    } catch (reason) { setToast(reason instanceof Error ? reason.message : "Could not remove member."); }
  }

  async function addApiKey(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true);
    try {
      const result = await api<ApiKey & { key: string }>("/api-keys", { method: "POST", body: JSON.stringify({
        name: apiKeyName, scopes: ["extractions:create", "extractions:read"], expires_in_days: 90,
      }) });
      setCreatedApiKey(result.key); setApiKeyName("");
      await loadSettings(); setToast("API key created. Copy it now; it will not be shown again.");
    } catch (reason) { setToast(reason instanceof Error ? reason.message : "Could not create API key."); }
    finally { setBusy(false); }
  }

  async function revokeApiKey(key: ApiKey) {
    if (!window.confirm("Revoke this API key? Existing integrations using it will stop working.")) return;
    try {
      await api("/api-keys/" + key.id, { method: "DELETE" });
      await loadSettings(); setToast("API key revoked.");
    } catch (reason) { setToast(reason instanceof Error ? reason.message : "Could not revoke API key."); }
  }

  async function signOut() {
    try { await api("/auth/logout", { method: "POST" }); }
    finally { window.location.assign("/login"); }
  }

  async function copyValue(value: string) {
    try { await navigator.clipboard.writeText(value); setToast("Copied to clipboard."); }
    catch { setToast("Clipboard access is unavailable in this browser."); }
  }

  if (loading) return <main className="loading-screen"><span className="loading-mark">D</span><p>Opening your workspace…</p></main>;

  return (
    <main className="app-shell">
      <aside className="sidebar">
        <div className="brand-lockup sidebar-brand"><span className="brand-mark">D</span><span>dataflow<span className="brand-dot">.</span></span></div>
        <div className="workspace-label">WORKSPACE</div>
        <nav className="nav-list" aria-label="Main navigation">
          {([["Overview", "◫"], ["Runs", "↗"], ["Sources", "◎"], ...(userRole === "owner" || userRole === "admin" ? [["Members", "♙"], ["Audit", "≋"]] as [Tab, string][] : []), ["Settings", "⌘"]] as [Tab, string][]).map(([item, icon]) => (
            <button key={item} className={"nav-item " + (tab === item ? "nav-active" : "")} onClick={() => {
              setTab(item);
              if (item === "Settings" && !settings) void loadSettings();
              if (item === "Members") void loadMembers();
              if (item === "Audit") void loadAudit();
            }}>
              <span className="nav-icon">{icon}</span>{item}
              {item === "Runs" && totalRuns > 0 ? <span className="nav-count">{totalRuns}</span> : null}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="sidebar-note"><span className="note-icon">↗</span><strong>Controlled collection</strong><p>Only enabled, allowlisted hosts can be queried.</p></div>
          <div className="user-row"><div className="avatar">{username.slice(0, 1).toUpperCase() || "U"}</div><div className="user-meta"><strong>{username}</strong><span>{userRole}</span></div><button className="icon-button signout" title="Sign out" onClick={signOut}>↪</button></div>
        </div>
      </aside>

      <section className="main-panel">
        <header className="topbar">
          <div><div className="breadcrumb">DataFlow <span>/</span> {tab}</div><h1>{tab === "Overview" ? "Workspace overview" : tab === "Runs" ? "Extraction history" : tab === "Sources" ? "Source registry" : tab === "Members" ? "Workspace members" : tab === "Audit" ? "Audit history" : "Workspace settings"}</h1></div>
          <div className="topbar-actions">
            <button className="secondary-button" onClick={() => void createWorkspace()}>+ New workspace</button>
            {workspaces.length > 1 ? <select className="workspace-picker" value={workspaceId} onChange={(event) => void switchWorkspace(event.target.value)} aria-label="Select workspace">{workspaces.map((workspace) => <option key={workspace.id} value={workspace.id}>{workspace.name}</option>)}</select> : null}
            <span className="live-indicator"><i /> API connected</span>
            <button className="secondary-button" onClick={() => refresh().catch((e) => setToast(e.message))}>↻ Refresh</button>
          </div>
        </header>

        {tab === "Overview" ? <div className="page-content">
          <div className="welcome-row"><div><p className="eyebrow">YOUR DATA, IN ONE PLACE</p><h2>Good work starts with reliable inputs.</h2><p className="muted-copy">Run a new extraction or review the latest activity across your trusted sources.</p></div><div className="welcome-orbit"><span>DF</span><i /><b /></div></div>
          <div className="stat-grid">
            <article className="stat-card"><div className="stat-label">Total extractions <span>↗</span></div><strong>{overview?.total_runs ?? 0}</strong><small>All recorded runs</small></article>
            <article className="stat-card"><div className="stat-label">Success rate <span>◉</span></div><strong>{overview?.success_rate ?? 0}<em>%</em></strong><small>{overview?.successful_runs ?? 0} completed successfully</small></article>
            <article className="stat-card"><div className="stat-label">Avg. duration <span>◷</span></div><strong>{formatDuration(overview?.average_duration_ms)}</strong><small>Successful extractions only</small></article>
            <article className="stat-card"><div className="stat-label">Active sources <span>◎</span></div><strong>{overview?.enabled_sources ?? 0}</strong><small>Enabled allowlisted hosts</small></article>
          </div>
          <div className="content-grid">
            <section className="surface-card extraction-card">
              <div className="section-heading"><div><p className="eyebrow">QUICK ACTION</p><h3>New extraction</h3></div><span className="section-mark">↗</span></div>
              <p className="muted-copy">Enter a source URL from an enabled host. DataFlow detects JSON or HTML automatically.</p>
              <form className="extract-form" onSubmit={createExtraction}>
                <label htmlFor="source-url">Source URL</label>
                <div className="url-input-wrap"><span>↗</span><input id="source-url" type="url" placeholder="https://example.com/catalog" value={url} onChange={(event) => setUrl(event.target.value)} required /></div>
                <div className="form-foot"><span>HTTPS · Allowlisted hosts only</span><button className="primary-button" disabled={busy || !url.trim()}>{busy ? "Extracting…" : "Run extraction"} <span>→</span></button></div>
              </form>
              {sources.filter((source) => Boolean(source.enabled)).length === 0 ? <p className="inline-warning">Add and enable a source in the Source Registry before running an extraction.</p> : null}
            </section>
            <section className="surface-card activity-card">
              <div className="section-heading"><div><p className="eyebrow">LAST 7 DAYS</p><h3>Collection activity</h3></div><span className="activity-total">{overview?.daily.reduce((sum, item) => sum + item.total, 0) ?? 0} runs</span></div>
              <div className="chart-area">{(overview?.daily ?? []).map((item) => <div className="chart-column" key={item.date}><div className="chart-bar-track"><div className="chart-bar" style={{ height: Math.max(5, (item.total / maxDaily) * 100) + "%" }} /></div><span>{new Intl.DateTimeFormat(undefined, { weekday: "short" }).format(new Date(item.date + "T12:00:00"))}</span></div>)}</div>
              <div className="chart-legend"><span><i /> Total extractions</span><span>Daily volume</span></div>
            </section>
          </div>
          <section className="surface-card table-card"><div className="section-heading"><div><p className="eyebrow">RECENT ACTIVITY</p><h3>Latest extractions</h3></div><button className="text-button" onClick={() => setTab("Runs")}>View history →</button></div><RunsTable runs={runs.slice(0, 6)} onOpen={openRun} /></section>
        </div> : null}

        {tab === "Runs" ? <div className="page-content"><section className="surface-card table-card">
          <div className="section-heading"><div><p className="eyebrow">RUN LIBRARY</p><h3>All extractions</h3><p className="muted-copy">Inspect, search, and remove previously collected results.</p></div><span className="activity-total">{totalRuns} records</span></div>
          <div className="table-toolbar"><div className="search-input"><span>⌕</span><input value={search} onChange={(event) => setSearch(event.target.value)} onKeyDown={(event) => { if (event.key === "Enter") { setOffset(0); void refresh(); } }} placeholder="Search URL or page title" /></div>
            <select value={statusFilter} onChange={(event) => { setStatusFilter(event.target.value); setOffset(0); }} aria-label="Filter by status"><option value="">All statuses</option><option value="queued">Queued</option><option value="running">Running</option><option value="succeeded">Succeeded</option><option value="failed">Failed</option></select>
            <button className="secondary-button" onClick={() => { setOffset(0); void refresh(); }}>Search</button></div>
          <RunsTable runs={runs} onOpen={openRun} />
          <div className="pagination"><span>Showing {runs.length === 0 ? 0 : offset + 1}–{Math.min(offset + runs.length, totalRuns)} of {totalRuns}</span><div><button className="secondary-button" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 20))}>← Previous</button><button className="secondary-button" disabled={offset + 20 >= totalRuns} onClick={() => setOffset(offset + 20)}>Next →</button></div></div>
        </section></div> : null}

        {tab === "Sources" ? <div className="page-content">
          <section className="surface-card source-intro"><div><p className="eyebrow">SOURCE GOVERNANCE</p><h3>Only collect from sources you trust.</h3><p className="muted-copy">Every extraction must match an enabled hostname. Subdomains are not implicitly included.</p></div><div className="source-count"><strong>{sources.filter((source) => Boolean(source.enabled)).length}</strong><span>Enabled sources</span></div></section>
          <section className="surface-card source-add-card"><div className="section-heading"><div><p className="eyebrow">ALLOWLIST</p><h3>Add a source</h3></div></div>
            <form className="source-form" onSubmit={addSource}>
              <div><label htmlFor="source-name">Display name</label><input id="source-name" value={sourceName} onChange={(event) => setSourceName(event.target.value)} placeholder="Public product catalogue" required minLength={2} maxLength={80} /></div>
              <div><label htmlFor="source-host">Hostname</label><input id="source-host" value={hostname} onChange={(event) => setHostname(event.target.value)} placeholder="catalog.example.com" required /></div>
              <button className="primary-button" disabled={busy || !sourceName.trim() || !hostname.trim()}>Add source <span>+</span></button>
            </form><p className="form-hint">Use a hostname only, without protocol, path, wildcard, or port. DNS must resolve to public IP addresses.</p>
          </section>
          <section className="surface-card table-card"><div className="section-heading"><div><p className="eyebrow">REGISTERED HOSTS</p><h3>Source registry</h3></div><span className="activity-total">{sources.length} total</span></div>
            {sources.length === 0 ? <EmptyState title="No sources configured" detail="Add a trusted hostname above to enable extraction." /> : <div className="source-list">{sources.map((source) => <div className="source-row" key={source.id}><div className="source-symbol">◎</div><div className="source-meta"><strong>{source.name}</strong><span>{source.hostname}</span></div><span className={"source-state " + (source.enabled ? "source-on" : "source-off")}>{source.enabled ? "Enabled" : "Disabled"}</span><button className="secondary-button compact" onClick={() => void toggleSource(source)}>{source.enabled ? "Disable" : "Enable"}</button></div>)}</div>}
          </section>
        </div> : null}

        {tab === "Settings" ? <div className="page-content">
          <section className="surface-card settings-header"><p className="eyebrow">SYSTEM CONFIGURATION</p><h3>Workspace settings</h3><p className="muted-copy">Database and queue providers are selected by deployment configuration. Change environment values and restart the services to apply them; the application does not silently move data between providers.</p></section>
          <section className="surface-card source-add-card">
            <div className="section-heading"><div><p className="eyebrow">ACCOUNT SECURITY</p><h3>Change your password</h3></div></div>
            <form className="password-form" onSubmit={changePassword}>
              <div><label htmlFor="current-password">Current password</label><input id="current-password" type="password" autoComplete="current-password" value={currentPassword} onChange={(event) => setCurrentPassword(event.target.value)} required /></div>
              <div><label htmlFor="new-password">New password</label><input id="new-password" type="password" autoComplete="new-password" minLength={12} maxLength={256} value={newPassword} onChange={(event) => setNewPassword(event.target.value)} required /></div>
              <button className="primary-button" disabled={busy || newPassword.length < 12}>Update password <span>→</span></button>
            </form>
            <p className="form-hint">Use at least 12 characters. Other active sessions will be revoked after a successful change.</p>
          </section>
          <section className="settings-grid">
            <div className="surface-card setting-group"><p className="eyebrow">EXTRACTION LIMITS</p><SettingRow label="Request timeout" value={(settings?.request_timeout_seconds ?? "—") + " seconds"} /><SettingRow label="Maximum response" value={settings ? (settings.max_response_bytes / 1000000).toFixed(1) + " MB" : "—"} /><SettingRow label="Concurrent requests" value={settings?.max_concurrent_extractions ?? "—"} /><SettingRow label="Workspace requests / minute" value={settings?.max_extractions_per_minute ?? "—"} /></div>
            <div className="surface-card setting-group"><p className="eyebrow">SECURITY & STORAGE</p><SettingRow label="Environment" value={settings?.environment ?? "—"} /><SettingRow label="Session lifetime" value={settings ? settings.session_ttl_hours + " hours" : "—"} /><SettingRow label="Secure cookies" value={settings ? (settings.secure_cookies ? "Enabled" : "Disabled") : "—"} /><SettingRow label="Database provider" value={settings?.database ?? "—"} /><SettingRow label="Queue provider" value={settings?.queue_backend ?? "—"} /><SettingRow label="Queue broker" value={settings ? (settings.queue_broker_configured ? "Configured" : "Not configured") : "—"} /><SettingRow label="Queue encryption" value={settings ? (settings.queue_backend === "celery" ? (settings.queue_encryption_key_configured ? "Configured" : "Missing key") : "Not required") : "—"} /><SettingRow label="Pending dispatches" value={settings?.pending_queue_dispatches ?? 0} /></div>
          </section>
          {userRole === "owner" || userRole === "admin" ? <section className="surface-card api-reference">
            <p className="eyebrow">API CREDENTIALS</p><h3>Scoped API keys</h3>
            <p className="muted-copy">Create keys for scripts and backend integrations. The full value is displayed only once.</p>
            <form className="source-form api-key-form" onSubmit={addApiKey}>
              <div><label htmlFor="api-key-name">Key name</label><input id="api-key-name" value={apiKeyName} onChange={(event) => setApiKeyName(event.target.value)} placeholder="Nightly catalogue sync" minLength={2} maxLength={100} required /></div>
              <button className="primary-button" disabled={busy || !apiKeyName.trim()}>Create API key <span>+</span></button>
            </form>
            {createdApiKey ? <div className="created-key"><div><strong>Copy this key now</strong><code>{createdApiKey}</code></div><button className="secondary-button compact" onClick={() => void copyValue(createdApiKey)}>Copy key</button></div> : null}
            <div className="api-key-list">{apiKeys.map((key) => <div className="api-key-row" key={key.id}><div><strong>{key.name}</strong><span>{key.prefix}… · {key.scopes.join(", ")}</span></div><span className={"source-state " + (key.revoked_at ? "source-off" : "source-on")}>{key.revoked_at ? "Revoked" : "Active"}</span>{!key.revoked_at ? <button className="danger-button compact" onClick={() => void revokeApiKey(key)}>Revoke</button> : null}</div>)}</div>
          </section> : null}
          <section className="surface-card api-reference"><p className="eyebrow">API REFERENCE</p><h3>Build on top of DataFlow</h3><p className="muted-copy">The dashboard and API share the same versioned endpoint prefix. API documentation is enabled in development mode only.</p>
            <div className="endpoint-row"><code>POST</code><span>/api/v1/extractions</span><button className="icon-button" onClick={() => void copyValue("POST /api/v1/extractions")}>Copy</button></div>
            <div className="endpoint-row"><code>GET</code><span>/api/v1/extractions</span><button className="icon-button" onClick={() => void copyValue("GET /api/v1/extractions")}>Copy</button></div>
          </section>
        </div> : null}

        {tab === "Members" ? <div className="page-content">
          <section className="surface-card source-add-card">
            <div className="section-heading"><div><p className="eyebrow">ACCESS CONTROL</p><h3>Add a workspace member</h3></div></div>
            <form className="member-form" onSubmit={addMember}>
              <div><label htmlFor="member-username">Username</label><input id="member-username" value={memberUsername} onChange={(event) => setMemberUsername(event.target.value)} placeholder="jane.doe" autoComplete="off" required minLength={3} maxLength={80} /></div>
              <div><label htmlFor="member-display">Display name</label><input id="member-display" value={memberDisplayName} onChange={(event) => setMemberDisplayName(event.target.value)} placeholder="Jane Doe" required minLength={2} maxLength={120} /></div>
              <div><label htmlFor="member-password">Initial password</label><input id="member-password" type="password" value={memberPassword} onChange={(event) => setMemberPassword(event.target.value)} required minLength={12} maxLength={256} autoComplete="new-password" /></div>
              <div><label htmlFor="member-role">Role</label><select id="member-role" value={memberRole} onChange={(event) => setMemberRole(event.target.value)}><option value="member">Member</option><option value="admin">Admin</option></select></div>
              <button className="primary-button" disabled={busy}>Add member <span>+</span></button>
            </form>
            <p className="form-hint">Share the initial password securely. The member should change it after signing in.</p>
          </section>
          <section className="surface-card table-card">
            <div className="section-heading"><div><p className="eyebrow">WORKSPACE ACCESS</p><h3>Members and roles</h3></div><span className="activity-total">{members.length} members</span></div>
            <div className="member-list">{members.map((member) => <div className="member-row" key={member.membership_id}>
              <div className="avatar member-avatar">{member.username.slice(0,1).toUpperCase()}</div>
              <div className="source-meta"><strong>{member.display_name}</strong><span>@{member.username}{member.email ? " · " + member.email : ""}</span></div>
              <span className={"source-state " + (member.is_active ? "source-on" : "source-off")}>{member.is_active ? "Active" : "Disabled"}</span>
              <select aria-label={"Role for " + member.username} value={member.role} disabled={member.role === "owner"} onChange={(event) => void changeMemberRole(member, event.target.value)}><option value="member">Member</option><option value="admin">Admin</option></select>
              {member.role !== "owner" ? <button className="danger-button compact" onClick={() => void removeMember(member)}>Remove</button> : <span className="owner-label">Owner</span>}
            </div>)}</div>
          </section>
        </div> : null}

        {tab === "Audit" ? <div className="page-content">
          <section className="surface-card table-card">
            <div className="section-heading"><div><p className="eyebrow">SECURITY & TRACEABILITY</p><h3>Workspace audit trail</h3><p className="muted-copy">Events are recorded for workspace administration, keys, sources, and extraction activity.</p></div><span className="activity-total">{auditEvents.length} events</span></div>
            <div className="audit-list">{auditEvents.map((event) => <div className="audit-row" key={event.id}>
              <div className="audit-marker">•</div><div className="audit-meta"><strong>{event.action}</strong><span>{event.resource_type}{event.resource_id ? " · " + event.resource_id : ""}</span></div><time>{formatDate(event.created_at)}</time>
            </div>)}</div>
            {auditEvents.length === 0 ? <EmptyState title="No audit events yet" detail="Administrative and extraction activity will appear here." /> : null}
          </section>
        </div> : null}
      </section>

      {selectedRun ? <RunDetail run={selectedRun} onClose={() => setSelectedRun(null)} onCopy={copyValue} onDelete={removeRun} /> : null}
      {toast ? <div className="toast-message" role="status">{toast}</div> : null}
    </main>
  );
}

function RunsTable({ runs, onOpen }: { runs: Run[]; onOpen: (run: Run) => void }) {
  if (!runs.length) return <EmptyState title="Nothing here yet" detail="Your extraction records will appear here after the first run." />;
  return <div className="table-scroll"><table className="runs-table">
    <thead><tr><th>Source</th><th>Status</th><th>HTTP</th><th>Duration</th><th>Created</th><th /></tr></thead>
    <tbody>{runs.map((run) => <tr key={run.id} onClick={() => onOpen(run)} className="clickable-row">
      <td><strong>{run.title || new URL(run.source_url).hostname}</strong><span className="table-url">{run.source_url}</span></td>
      <td><StatusPill status={run.status} /></td><td>{run.upstream_status ?? "—"}</td><td>{formatDuration(run.duration_ms)}</td><td>{formatDate(run.created_at)}</td>
      <td><button className="row-arrow" aria-label="Open extraction" onClick={(event) => { event.stopPropagation(); onOpen(run); }}>↗</button></td>
    </tr>)}</tbody>
  </table></div>;
}

function SettingRow({ label, value }: { label: string; value: string | number }) {
  return <div className="setting-row"><span>{label}</span><strong>{value}</strong></div>;
}

function RunDetail({ run, onClose, onCopy, onDelete }: {
  run: Run; onClose: () => void; onCopy: (value: string) => void; onDelete: (run: Run) => void;
}) {
  const output = run.data !== undefined ? JSON.stringify(run.data, null, 2) : run.text || "No content was extracted.";
  const exportContent = JSON.stringify({
    source_url: run.source_url,
    status: run.status,
    content_type: run.content_type,
    upstream_status: run.upstream_status,
    created_at: run.created_at,
    finished_at: run.finished_at,
    duration_ms: run.duration_ms,
    result: run.data !== undefined ? run.data : run.text,
    error: run.error,
  }, null, 2);
  function downloadResult() {
    const blob = new Blob([exportContent], { type: "application/json" });
    const objectUrl = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = objectUrl;
    anchor.download = "dataflow-" + run.id + ".json";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    URL.revokeObjectURL(objectUrl);
  }
  return <div className="modal-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <section className="detail-panel" role="dialog" aria-modal="true" aria-labelledby="detail-title">
      <div className="detail-top"><div><p className="eyebrow">EXTRACTION DETAIL</p><h2 id="detail-title">{run.title || "Collected result"}</h2></div><button className="icon-button close-button" onClick={onClose} aria-label="Close detail">×</button></div>
      <StatusPill status={run.status} />
      <div className="detail-url"><span>{run.source_url}</span><button className="icon-button" onClick={() => onCopy(run.source_url)}>Copy URL</button></div>
      <div className="detail-metrics"><div><span>HTTP status</span><strong>{run.upstream_status ?? "—"}</strong></div><div><span>Duration</span><strong>{formatDuration(run.duration_ms)}</strong></div><div><span>Content type</span><strong>{run.content_type || "—"}</strong></div></div>
      {run.error ? <div className="result-error">{run.error}</div> : null}
      <div className="result-heading"><strong>Extracted output</strong><div className="result-actions"><button className="secondary-button compact" onClick={() => onCopy(output)}>Copy result</button><button className="secondary-button compact" onClick={downloadResult}>Download JSON</button></div></div>
      <pre className="result-code">{output}</pre>
      <div className="detail-footer"><span>Created {formatDate(run.created_at)}</span><button className="danger-button" onClick={() => onDelete(run)}>Delete record</button></div>
    </section>
  </div>;
}
