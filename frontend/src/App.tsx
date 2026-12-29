import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, CreditLedgerEntry, UserProfile, VideoJob } from "./api";

const TOKEN_STORAGE_KEY = "securegen_jwt";

function createIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export default function App() {
  const [token, setToken] = useState<string | null>(() => localStorage.getItem(TOKEN_STORAGE_KEY));
  const [user, setUser] = useState<UserProfile | null>(null);
  const [jobs, setJobs] = useState<VideoJob[]>([]);
  const [ledger, setLedger] = useState<CreditLedgerEntry[]>([]);
  const [authMode, setAuthMode] = useState<"login" | "register">("register");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Auth form fields
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");

  // Generate form fields
  const [title, setTitle] = useState("");
  const [category, setCategory] = useState("EdTech Learning Tool");
  const [targetAudience, setTargetAudience] = useState("K-12 Schools & Teachers");
  const [description, setDescription] = useState("");

  const refreshWorkspace = useCallback(async (activeToken: string) => {
    try {
      const [me, jobList, ledgerList] = await Promise.all([
        api.me(activeToken),
        api.listJobs(activeToken),
        api.getLedger(activeToken),
      ]);
      setUser(me);
      setJobs(jobList);
      setLedger(ledgerList);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to load session";
      setError(msg);
      if (msg.toLowerCase().includes("token") || msg.includes("401")) {
        localStorage.removeItem(TOKEN_STORAGE_KEY);
        setToken(null);
        setUser(null);
      }
    }
  }, []);

  useEffect(() => {
    if (token) {
      refreshWorkspace(token);
    }
  }, [token, refreshWorkspace]);

  // Poll job statuses automatically while queued or processing jobs exist.
  useEffect(() => {
    if (!token) return;
    const hasActiveJobs = jobs.some((j) => j.status === "queued" || j.status === "processing");
    if (!hasActiveJobs) return;

    const timer = window.setInterval(() => {
      refreshWorkspace(token);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [token, jobs, refreshWorkspace]);

  async function handleAuthSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setNotice(null);
    setSubmitting(true);
    try {
      const res =
        authMode === "register"
          ? await api.register(email, fullName, password)
          : await api.login(email, password);
      localStorage.setItem(TOKEN_STORAGE_KEY, res.access_token);
      setToken(res.access_token);
      setUser(res.user);
      setPassword("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleGenerateSubmit(event: FormEvent) {
    event.preventDefault();
    if (!token) return;
    setError(null);
    setNotice(null);
    setSubmitting(true);
    try {
      const idempotencyKey = createIdempotencyKey();
      const res = await api.generateVideo(
        token,
        { title, category, target_audience: targetAudience, description },
        idempotencyKey
      );
      setNotice(`Job ${res.job_id} queued (${res.credits_reserved} credits reserved).`);
      setTitle("");
      setDescription("");
      await refreshWorkspace(token);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to enqueue generation job");
    } finally {
      setSubmitting(false);
    }
  }

  async function handleRetry(jobId: string) {
    if (!token) return;
    setError(null);
    setNotice(null);
    try {
      const res = await api.retryJob(token, jobId);
      setNotice(`Job ${res.job_id} requeued (attempt #${res.attempt_number}).`);
      await refreshWorkspace(token);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Retry failed");
    }
  }

  function handleLogout() {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
    setToken(null);
    setUser(null);
    setJobs([]);
    setLedger([]);
    setNotice(null);
    setError(null);
  }

  return (
    <>
      <div className="banner">
        SecureGen AI — Synthetic Assessment Environment (Local Infrastructure &amp; Fictional Data Only)
      </div>

      <main className="container">
        <header className="header">
          <div>
            <h1>SecureGen AI Studio</h1>
            <p className="subtitle">
              Asynchronous AI Video Ad Generator with Safe Credit Reservation &amp; Ledger Auditing
            </p>
          </div>
          {user && (
            <div style={{ display: "flex", alignItems: "center", gap: "0.75rem" }}>
              <span className="muted">
                Signed in as <strong>{user.email}</strong> ({user.role})
              </span>
              <button className="btn btn-secondary btn-sm" onClick={handleLogout}>
                Sign out
              </button>
            </div>
          )}
        </header>

        {error && <div className="alert alert-error" role="alert">{error}</div>}
        {notice && <div className="alert alert-info" role="status">{notice}</div>}

        {!user ? (
          <section className="card auth-shell">
            <div className="tabs">
              <button
                type="button"
                className={`btn btn-sm ${authMode === "register" ? "btn-primary" : "btn-secondary"}`}
                onClick={() => setAuthMode("register")}
              >
                Create Synthetic Account
              </button>
              <button
                type="button"
                className={`btn btn-sm ${authMode === "login" ? "btn-primary" : "btn-secondary"}`}
                onClick={() => setAuthMode("login")}
              >
                Sign In
              </button>
            </div>

            <form onSubmit={handleAuthSubmit}>
              {authMode === "register" && (
                <div className="field">
                  <label htmlFor="full-name">Full Name (Synthetic)</label>
                  <input
                    id="full-name"
                    type="text"
                    required
                    minLength={2}
                    placeholder="e.g., Priya Demo"
                    value={fullName}
                    onChange={(e) => setFullName(e.target.value)}
                  />
                </div>
              )}

              <div className="field">
                <label htmlFor="email">Email (Synthetic)</label>
                <input
                  id="email"
                  type="email"
                  required
                  placeholder="demo.user@synthetic.example.com"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                />
              </div>

              <div className="field">
                <label htmlFor="password">Password (min 8 characters)</label>
                <input
                  id="password"
                  type="password"
                  required
                  minLength={8}
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </div>

              <button type="submit" className="btn btn-primary" disabled={submitting} style={{ width: "100%" }}>
                {submitting
                  ? "Submitting..."
                  : authMode === "register"
                  ? "Register & Receive 50 Test Credits"
                  : "Sign In"}
              </button>
            </form>
          </section>
        ) : (
          <>
            <div className="grid">
              <section className="card">
                <h2>Generate Synthetic Video Ad (10 Credits)</h2>
                <form onSubmit={handleGenerateSubmit}>
                  <div className="field">
                    <label htmlFor="prod-title">Product Title</label>
                    <input
                      id="prod-title"
                      type="text"
                      required
                      minLength={2}
                      placeholder="e.g., Interactive STEM Lab Kit"
                      value={title}
                      onChange={(e) => setTitle(e.target.value)}
                    />
                  </div>

                  <div className="field">
                    <label htmlFor="prod-cat">Category</label>
                    <input
                      id="prod-cat"
                      type="text"
                      required
                      value={category}
                      onChange={(e) => setCategory(e.target.value)}
                    />
                  </div>

                  <div className="field">
                    <label htmlFor="prod-aud">Target Audience</label>
                    <input
                      id="prod-aud"
                      type="text"
                      required
                      value={targetAudience}
                      onChange={(e) => setTargetAudience(e.target.value)}
                    />
                  </div>

                  <div className="field">
                    <label htmlFor="prod-desc">Product Brief</label>
                    <textarea
                      id="prod-desc"
                      rows={3}
                      required
                      minLength={10}
                      placeholder="Describe the synthetic product features for the 30-90s video ad..."
                      value={description}
                      onChange={(e) => setDescription(e.target.value)}
                    />
                  </div>

                  <button
                    type="submit"
                    className="btn btn-primary"
                    disabled={submitting || user.available_credits < 10}
                  >
                    {submitting ? "Queueing..." : "Generate Video Ad"}
                  </button>
                </form>
              </section>

              <section className="card">
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "1rem" }}>
                  <h2 style={{ margin: 0 }}>Credit Balance &amp; Safety</h2>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => token && refreshWorkspace(token)}
                  >
                    Refresh
                  </button>
                </div>

                <div className="metrics-row" style={{ marginBottom: "1rem" }}>
                  <div className="metric-box">
                    <div className="metric-label">Total Balance</div>
                    <div className="metric-value">{user.credits_balance}</div>
                  </div>
                  <div className="metric-box">
                    <div className="metric-label">Reserved</div>
                    <div className="metric-value">{user.credits_reserved}</div>
                  </div>
                  <div className="metric-box">
                    <div className="metric-label">Available</div>
                    <div className="metric-value">{user.available_credits}</div>
                  </div>
                </div>

                <p className="muted" style={{ margin: "0 0 0.75rem" }}>
                  Credits are reserved on job creation and captured only when the background worker succeeds.
                  Failed or abandoned jobs release reserved credits automatically.
                </p>

                <h3 style={{ fontSize: "0.9rem", margin: "0.75rem 0 0.5rem" }}>Recent Credit Ledger</h3>
                <div className="table-wrap" style={{ maxHeight: "200px", overflowY: "auto" }}>
                  <table>
                    <thead>
                      <tr>
                        <th>Type</th>
                        <th>Delta</th>
                        <th>Reserved</th>
                        <th>Balance</th>
                        <th>Note</th>
                      </tr>
                    </thead>
                    <tbody>
                      {ledger.length === 0 ? (
                        <tr>
                          <td colSpan={5} className="muted">No ledger entries yet.</td>
                        </tr>
                      ) : (
                        ledger.slice(0, 8).map((entry) => (
                          <tr key={entry.id}>
                            <td><strong>{entry.entry_type}</strong></td>
                            <td>{entry.amount > 0 ? `+${entry.amount}` : entry.amount}</td>
                            <td>{entry.reserved_delta > 0 ? `+${entry.reserved_delta}` : entry.reserved_delta}</td>
                            <td>{entry.balance_after}</td>
                            <td className="muted">{entry.note}</td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              </section>
            </div>

            <section className="card">
              <h2>Video Generation Jobs</h2>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Job ID</th>
                      <th>Status</th>
                      <th>Credits</th>
                      <th>Sim Time</th>
                      <th>Result / Error</th>
                      <th>Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {jobs.length === 0 ? (
                      <tr>
                        <td colSpan={6} className="muted">
                          No jobs submitted yet. Create a product brief above to queue your first job.
                        </td>
                      </tr>
                    ) : (
                      jobs.map((job) => (
                        <tr key={job.id}>
                          <td className="mono">
                            {job.id.slice(0, 8)}...
                            <div className="muted">Attempt #{job.attempt_number}</div>
                          </td>
                          <td>
                            <span className={`badge badge-${job.status}`}>{job.status}</span>
                          </td>
                          <td>
                            <div>Charged: {job.credits_charged}</div>
                            <div className="muted">Reserved: {job.credits_reserved}</div>
                          </td>
                          <td>{job.sim_duration_seconds}s</td>
                          <td style={{ maxWidth: "360px" }}>
                            {job.ad_script_summary && <div>{job.ad_script_summary}</div>}
                            {job.error_message && (
                              <div style={{ color: "var(--danger-text)" }}>{job.error_message}</div>
                            )}
                            {!job.ad_script_summary && !job.error_message && (
                              <span className="muted">Waiting for worker output...</span>
                            )}
                          </td>
                          <td>
                            {job.status === "failed" && (
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                onClick={() => handleRetry(job.id)}
                              >
                                Retry
                              </button>
                            )}
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>
            </section>
          </>
        )}
      </main>
    </>
  );
}
