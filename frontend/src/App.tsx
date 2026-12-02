import { FormEvent, useEffect, useState } from "react";
import { api, type Dataset, type ModelInfo, type Run, type RunItem, type User } from "./api/client";
import { PredictionViewer } from "./components/PredictionViewer";

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [loadingAuth, setLoadingAuth] = useState(true);
  const [authMode, setAuthMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [error, setError] = useState<string | null>(null);

  const [models, setModels] = useState<ModelInfo[]>([]);
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [runs, setRuns] = useState<Run[]>([]);

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [datasetName, setDatasetName] = useState("");
  const [selectedDatasetId, setSelectedDatasetId] = useState("");
  const [selectedVersionId, setSelectedVersionId] = useState("");

  const [activeRun, setActiveRun] = useState<Run | null>(null);
  const [runItems, setRunItems] = useState<RunItem[]>([]);
  const [selectedItemId, setSelectedItemId] = useState<string | null>(null);

  useEffect(() => {
    api
      .me()
      .then((u) => setUser(u))
      .catch(() => setUser(null))
      .finally(() => setLoadingAuth(false));
  }, []);

  const refreshData = async () => {
    const [m, d, r] = await Promise.all([api.listModels(), api.listDatasets(), api.listRuns()]);
    setModels(m);
    setDatasets(d.items);
    setRuns(r.items);
    if (!selectedVersionId && m[0]?.versions[0]) {
      setSelectedVersionId(m[0].versions[0].id);
    }
    const readyDs = d.items.find((x) => x.status === "ready");
    if (!selectedDatasetId && readyDs) {
      setSelectedDatasetId(readyDs.id);
    }
  };

  useEffect(() => {
    if (user) {
      refreshData().catch((e: Error) => setError(e.message));
    }
  }, [user]);

  // Poll validating datasets and active runs
  useEffect(() => {
    if (!user) return;
    const hasPendingDataset = datasets.some((d) => d.status === "validating");
    const hasPendingRun = runs.some((r) => r.status === "queued" || r.status === "running");
    if (!hasPendingDataset && !hasPendingRun) return;

    const timer = window.setInterval(() => {
      refreshData().catch(() => {});
      if (activeRun && (activeRun.status === "queued" || activeRun.status === "running")) {
        api.getRun(activeRun.id).then((updated) => {
          setActiveRun(updated);
          if (updated.status === "completed" || updated.status === "completed_with_errors") {
            api.listRunItems(updated.id).then((res) => {
              setRunItems(res.items);
              if (res.items[0]) setSelectedItemId(res.items[0].id);
            });
          }
        });
      }
    }, 1500);
    return () => window.clearInterval(timer);
  }, [user, datasets, runs, activeRun]);

  const handleAuth = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      const u =
        authMode === "login"
          ? await api.login(email, password)
          : await api.register(email, password, displayName);
      setUser(u);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    }
  };

  const handleUpload = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedFile) return;
    setError(null);
    try {
      const ds = await api.uploadDataset(selectedFile, datasetName || undefined);
      setDatasets((prev) => [ds, ...prev]);
      setSelectedFile(null);
      setDatasetName("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed");
    }
  };

  const handleStartRun = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedDatasetId || !selectedVersionId) return;
    setError(null);
    try {
      const run = await api.createRun(selectedDatasetId, selectedVersionId);
      setRuns((prev) => [run, ...prev]);
      setActiveRun(run);
      setRunItems([]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start run");
    }
  };

  const openRunPredictions = async (run: Run) => {
    setActiveRun(run);
    const res = await api.listRunItems(run.id);
    setRunItems(res.items);
    setSelectedItemId(res.items[0]?.id ?? null);
  };

  if (loadingAuth) {
    return <div className="container">Loading…</div>;
  }

  if (!user) {
    return (
      <div className="container" style={{ maxWidth: 440 }}>
        <h1>Annotation Wizard</h1>
        {error && <div className="error-banner">{error}</div>}
        <form className="card" onSubmit={handleAuth}>
          <h2>{authMode === "login" ? "Sign In" : "Create Account"}</h2>
          {authMode === "register" && (
            <div className="field">
              <label>Display name</label>
              <input
                required
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
              />
            </div>
          )}
          <div className="field">
            <label>Email</label>
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>
          <div className="field">
            <label>Password (min 10 chars)</label>
            <input
              type="password"
              required
              minLength={10}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>
          <div style={{ display: "flex", gap: "0.75rem" }}>
            <button type="submit">{authMode === "login" ? "Sign In" : "Register"}</button>
            <button
              type="button"
              className="secondary"
              onClick={() => setAuthMode(authMode === "login" ? "register" : "login")}
            >
              {authMode === "login" ? "Need an account?" : "Already have an account?"}
            </button>
          </div>
        </form>
      </div>
    );
  }

  const selectedItem = runItems.find((i) => i.id === selectedItemId) ?? runItems[0] ?? null;

  return (
    <div className="container">
      <header className="header">
        <div>
          <strong>Annotation Wizard</strong> · Phase 1
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: "0.75rem" }}>
          <span>
            {user.display_name} <span className="badge">{user.role}</span>
          </span>
          <button
            className="secondary"
            onClick={() => api.logout().then(() => setUser(null))}
          >
            Sign Out
          </button>
        </div>
      </header>

      {error && <div className="error-banner">{error}</div>}

      <div className="grid">
        <form className="card" onSubmit={handleUpload}>
          <h2>1. Upload Image ZIP</h2>
          <div className="field">
            <label>Dataset name (optional)</label>
            <input
              value={datasetName}
              onChange={(e) => setDatasetName(e.target.value)}
              placeholder="Road survey batch"
            />
          </div>
          <div className="field">
            <label>ZIP archive (JPEG, PNG, WebP)</label>
            <input
              type="file"
              accept=".zip"
              required
              onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
            />
          </div>
          <button type="submit" disabled={!selectedFile}>
            Upload Dataset
          </button>

          <div style={{ marginTop: "1rem" }}>
            {datasets.map((ds) => (
              <div key={ds.id} className="list-item">
                <div>
                  <strong>{ds.name}</strong> ({ds.item_count} items)
                </div>
                <span className={`badge ${ds.status}`}>{ds.status}</span>
              </div>
            ))}
          </div>
        </form>

        <form className="card" onSubmit={handleStartRun}>
          <h2>2. Run Model</h2>
          <div className="field">
            <label>Ready dataset</label>
            <select
              value={selectedDatasetId}
              onChange={(e) => setSelectedDatasetId(e.target.value)}
              required
            >
              <option value="">Select dataset…</option>
              {datasets
                .filter((d) => d.status === "ready")
                .map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} ({d.item_count} images)
                  </option>
                ))}
            </select>
          </div>
          <div className="field">
            <label>Model version</label>
            <select
              value={selectedVersionId}
              onChange={(e) => setSelectedVersionId(e.target.value)}
              required
            >
              {models.flatMap((m) =>
                m.versions.map((v) => (
                  <option key={v.id} value={v.id}>
                    {m.name} v{v.version}
                  </option>
                ))
              )}
            </select>
          </div>
          <button type="submit" disabled={!selectedDatasetId || !selectedVersionId}>
            Start Run
          </button>

          <div style={{ marginTop: "1rem" }}>
            {runs.map((r) => (
              <div key={r.id} className="list-item">
                <div>
                  <strong>{r.model_version.model}</strong> · {r.items_done}/{r.items_total}
                </div>
                <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                  <span className={`badge ${r.status}`}>{r.status}</span>
                  {(r.status === "completed" || r.status === "completed_with_errors") && (
                    <button
                      type="button"
                      className="secondary"
                      onClick={() => openRunPredictions(r)}
                    >
                      View
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </form>
      </div>

      {activeRun && runItems.length > 0 && (
        <div className="card" style={{ marginTop: "1.25rem" }}>
          <h2>
            3. Predictions — {activeRun.model_version.model} v{activeRun.model_version.version}
          </h2>
          <div className="viewer-layout">
            <div className="thumb-list">
              {runItems.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className={`thumb-btn ${selectedItem?.id === item.id ? "active" : ""}`}
                  onClick={() => setSelectedItemId(item.id)}
                >
                  {item.thumb_url && <img src={item.thumb_url} alt={`Item ${item.ordinal}`} />}
                  <div>
                    <div>#{item.ordinal + 1}</div>
                    <small>{item.annotations.length} box(es)</small>
                  </div>
                </button>
              ))}
            </div>
            <div>
              {selectedItem && <PredictionViewer item={selectedItem} />}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
