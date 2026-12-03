import { FormEvent, useEffect, useState } from "react";
import {
  api,
  type Dataset,
  type ExportRecord,
  type ModelInfo,
  type Run,
  type RunEvent,
  type RunItem,
  type User,
} from "./api/client";
import { AdminConsole } from "./components/AdminConsole";
import { BoxEditor } from "./components/BoxEditor";
import { LabelTable } from "./components/LabelTable";
import { RunTimeline } from "./components/RunTimeline";

type AuthMode = "login" | "register" | "forgot" | "reset";

export default function App() {
  const [user, setUser] = useState<User | null>(null);
  const [viewMode, setViewMode] = useState<"workspace" | "admin">("workspace");
  const [loadingAuth, setLoadingAuth] = useState(true);
  const initialResetToken = new URLSearchParams(window.location.hash.replace(/^#/, "")).get(
    "reset_token"
  );
  const [authMode, setAuthMode] = useState<AuthMode>(initialResetToken ? "reset" : "login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [resetToken, setResetToken] = useState(initialResetToken ?? "");
  const [authNotice, setAuthNotice] = useState<string | null>(null);
  const [displayName, setDisplayName] = useState("");
  const [error, setError] = useState<string | null>(null);

  const [models, setModels] = useState<ModelInfo[]>([]);
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [runs, setRuns] = useState<Run[]>([]);

  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [uploadDataType, setUploadDataType] = useState<"image" | "text">("image");
  const [textColumnInput, setTextColumnInput] = useState("");
  const [datasetName, setDatasetName] = useState("");
  const [selectedDatasetId, setSelectedDatasetId] = useState("");
  const [selectedVersionId, setSelectedVersionId] = useState("");

  const [activeRun, setActiveRun] = useState<Run | null>(null);
  const [runItems, setRunItems] = useState<RunItem[]>([]);
  const [runEvents, setRunEvents] = useState<RunEvent[]>([]);
  const [runEventsCursor, setRunEventsCursor] = useState<string | null>(null);
  const [runEventsHasMore, setRunEventsHasMore] = useState(false);
  const [runEventsLoading, setRunEventsLoading] = useState(false);
  const [selectedItemId, setSelectedItemId] = useState<string | null>(null);

  // Filters
  const [filterReviewStatus, setFilterReviewStatus] = useState<string>("");
  const [filterEdited, setFilterEdited] = useState<string>("");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [sortOrder, setSortOrder] = useState<"ordinal" | "confidence">("ordinal");

  // Exports
  const [exportsList, setExportsList] = useState<ExportRecord[]>([]);
  const [exportFormat, setExportFormat] = useState("yolo");
  const [exportScope, setExportScope] = useState("all");
  const [includeFiles, setIncludeFiles] = useState(false);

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

  const loadRunEvents = async (runId: string, cursor?: string, reset = false) => {
    setRunEventsLoading(true);
    try {
      const page = await api.listRunEvents(runId, cursor);
      setRunEvents((current) => {
        const merged = new Map<number, RunEvent>();
        if (!reset) current.forEach((event) => merged.set(event.id, event));
        page.items.forEach((event) => merged.set(event.id, event));
        return [...merged.values()].sort((left, right) => left.id - right.id);
      });
      if (reset || cursor !== undefined) {
        setRunEventsCursor(page.next_cursor);
        setRunEventsHasMore(page.has_more);
      }
    } finally {
      setRunEventsLoading(false);
    }
  };

  const loadRunWorkspace = async (run: Run) => {
    const isNewRun = activeRun?.id !== run.id;
    setActiveRun(run);
    const isText = run.model_version.task_type === "text_classification";
    setExportFormat(isText ? "csv" : "yolo");
    const [itemsRes, expRes] = await Promise.all([
      api.listRunItems(run.id, {
        review_status: filterReviewStatus || undefined,
        edited: filterEdited === "" ? undefined : filterEdited === "true",
        search: searchQuery || undefined,
        sort: sortOrder,
      }),
      api.listExports(run.id),
    ]);
    setRunItems(itemsRes.items);
    setExportsList(expRes);
    await loadRunEvents(run.id, undefined, isNewRun);
    if (itemsRes.items[0] && !itemsRes.items.some((i) => i.id === selectedItemId)) {
      setSelectedItemId(itemsRes.items[0].id);
    }
  };

  useEffect(() => {
    if (user) {
      refreshData().catch((e: Error) => setError(e.message));
    }
  }, [user]);

  useEffect(() => {
    if (activeRun) {
      loadRunWorkspace(activeRun).catch((e: Error) => setError(e.message));
    }
  }, [filterReviewStatus, filterEdited, searchQuery, sortOrder]);

  useEffect(() => {
    if (!user) return;
    const hasPendingDataset = datasets.some((d) => d.status === "validating");
    const hasPendingRun = runs.some((r) => r.status === "queued" || r.status === "running");
    const hasPendingExport = exportsList.some((x) => x.status === "queued" || x.status === "running");
    if (!hasPendingDataset && !hasPendingRun && !hasPendingExport) return;

    const timer = window.setInterval(() => {
      refreshData().catch(() => {});
      if (activeRun) {
        loadRunEvents(activeRun.id).catch(() => {});
        api.getRun(activeRun.id).then((updated) => {
          setActiveRun(updated);
          if (
            (updated.status === "completed" || updated.status === "completed_with_errors") &&
            runItems.length === 0
          ) {
            loadRunWorkspace(updated);
          }
        });
        if (hasPendingExport) {
          api.listExports(activeRun.id).then(setExportsList).catch(() => {});
        }
      }
    }, 1500);
    return () => window.clearInterval(timer);
  }, [user, datasets, runs, exportsList, activeRun, runItems.length]);

  const handleAuth = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setAuthNotice(null);
    try {
      if (authMode === "forgot") {
        const result = await api.requestPasswordReset(email);
        if (result.development_token) {
          setResetToken(result.development_token);
          setAuthMode("reset");
          setAuthNotice("Development reset token received. Choose a new password to continue.");
        } else {
          setAuthNotice(result.message);
        }
        return;
      }
      if (authMode === "reset") {
        if (newPassword !== confirmPassword) {
          setError("Passwords do not match.");
          return;
        }
        const result = await api.confirmPasswordReset(resetToken, newPassword);
        setPassword("");
        setNewPassword("");
        setConfirmPassword("");
        setAuthMode("login");
        setAuthNotice(result.message);
        window.history.replaceState({}, "", window.location.pathname);
        return;
      }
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
      const ds = await api.uploadDataset(
        selectedFile,
        datasetName || undefined,
        uploadDataType,
        uploadDataType === "text" ? textColumnInput || undefined : undefined
      );
      setDatasets((prev) => [ds, ...prev]);
      setSelectedFile(null);
      setDatasetName("");
      setTextColumnInput("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed");
    }
  };

  const extendDatasetExpiry = async (datasetId: string) => {
    try {
      const updated = await api.patchDataset(datasetId, { extend_by_days: 30 });
      setDatasets((current) => current.map((item) => (item.id === datasetId ? updated : item)));
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not extend dataset retention");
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
      setRunEvents([]);
      void loadRunEvents(run.id, undefined, true).catch((e: Error) => setError(e.message));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start run");
    }
  };

  const handleExport = async (e: FormEvent) => {
    e.preventDefault();
    if (!activeRun) return;
    setError(null);
    try {
      const exp = await api.createExport(activeRun.id, exportFormat, exportScope, includeFiles);
      setExportsList((prev) => [exp, ...prev]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to request export");
    }
  };

  if (loadingAuth) return <div className="container">Loading…</div>;

  if (!user) {
    return (
      <div className="container" style={{ maxWidth: 440 }}>
        <h1>Annotation Wizard</h1>
        {error && <div className="error-banner">{error}</div>}
        {authNotice && <div className="success-banner">{authNotice}</div>}
        <form className="card" onSubmit={handleAuth}>
          <h2>
            {authMode === "login" && "Sign In"}
            {authMode === "register" && "Create Account"}
            {authMode === "forgot" && "Reset Password"}
            {authMode === "reset" && "Choose a New Password"}
          </h2>
          {authMode === "register" && (
            <div className="field">
              <label>Display name</label>
              <input required value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
            </div>
          )}
          {authMode !== "reset" && (
            <div className="field">
              <label>Email</label>
              <input
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
          )}
          {(authMode === "login" || authMode === "register") && (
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
          )}
          {authMode === "reset" && (
            <>
              <div className="field">
                <label>New password (min 10 chars)</label>
                <input
                  type="password"
                  required
                  minLength={10}
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                />
              </div>
              <div className="field">
                <label>Confirm new password</label>
                <input
                  type="password"
                  required
                  minLength={10}
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                />
              </div>
            </>
          )}
          <div style={{ display: "flex", gap: "0.75rem", flexWrap: "wrap" }}>
            <button type="submit">
              {authMode === "login" && "Sign In"}
              {authMode === "register" && "Register"}
              {authMode === "forgot" && "Send Reset Instructions"}
              {authMode === "reset" && "Reset Password"}
            </button>
            {(authMode === "login" || authMode === "register") && (
              <button
                type="button"
                className="secondary"
                onClick={() => {
                  setAuthNotice(null);
                  setAuthMode(authMode === "login" ? "register" : "login");
                }}
              >
                {authMode === "login" ? "Need an account?" : "Already have an account?"}
              </button>
            )}
            {authMode === "login" && (
              <button
                type="button"
                className="secondary"
                onClick={() => {
                  setAuthNotice(null);
                  setAuthMode("forgot");
                }}
              >
                Forgot password?
              </button>
            )}
            {(authMode === "forgot" || authMode === "reset") && (
              <button
                type="button"
                className="secondary"
                onClick={() => {
                  setAuthNotice(null);
                  setAuthMode("login");
                  window.history.replaceState({}, "", window.location.pathname);
                }}
              >
                Back to sign in
              </button>
            )}
          </div>
        </form>
      </div>
    );
  }

  const selectedIndex = runItems.findIndex((i) => i.id === selectedItemId);
  const selectedItem = selectedIndex >= 0 ? runItems[selectedIndex] : runItems[0] ?? null;

  return (
    <div className="container">
      <header className="header">
        <div>
          <strong>Annotation Wizard</strong>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: "0.75rem" }}>
          {user.role === "admin" && (
            <>
              <button
                type="button"
                className={viewMode === "workspace" ? "" : "secondary"}
                onClick={() => setViewMode("workspace")}
              >
                Workspace
              </button>
              <button
                type="button"
                className={viewMode === "admin" ? "" : "secondary"}
                onClick={() => setViewMode("admin")}
              >
                Admin
              </button>
            </>
          )}
          <span>
            {user.display_name} <span className="badge">{user.role}</span>
          </span>
          <button className="secondary" onClick={() => api.logout().then(() => setUser(null))}>
            Sign Out
          </button>
        </div>
      </header>

      {error && <div className="error-banner">{error}</div>}

      {viewMode === "admin" && user.role === "admin" ? (
        <AdminConsole onError={setError} />
      ) : (
        <>

      <div className="grid">
        <form className="card" onSubmit={handleUpload}>
          <h2>1. Upload Dataset</h2>
          <div className="field">
            <label>Data type</label>
            <select
              value={uploadDataType}
              onChange={(e) => setUploadDataType(e.target.value as "image" | "text")}
            >
              <option value="image">Image (ZIP)</option>
              <option value="text">Text (CSV)</option>
            </select>
          </div>
          <div className="field">
            <label>Dataset name (optional)</label>
            <input
              value={datasetName}
              onChange={(e) => setDatasetName(e.target.value)}
              placeholder={uploadDataType === "image" ? "Road survey batch" : "Customer feedback"}
            />
          </div>
          {uploadDataType === "text" && (
            <div className="field">
              <label>Text column name (optional, defaults to 'text' or 1st column)</label>
              <input
                value={textColumnInput}
                onChange={(e) => setTextColumnInput(e.target.value)}
                placeholder="text"
              />
            </div>
          )}
          <div className="field">
            <label>
              {uploadDataType === "image" ? "ZIP archive (JPEG, PNG, WebP)" : "CSV file (UTF-8)"}
            </label>
            <input
              type="file"
              accept={uploadDataType === "image" ? ".zip" : ".csv"}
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
                  <small className="muted block">
                    Expires {ds.expires_at ? new Date(ds.expires_at).toLocaleDateString() : "never"}
                  </small>
                </div>
                <div className="dataset-actions">
                  <span className={`badge ${ds.status}`}>{ds.status}</span>
                  {user.role !== "demo" && ds.status !== "deleted" && (
                    <button
                      type="button"
                      className="secondary small-button"
                      onClick={() => extendDatasetExpiry(ds.id)}
                    >
                      +30 days
                    </button>
                  )}
                </div>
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
                <div style={{ display: "flex", gap: "0.4rem", alignItems: "center" }}>
                  <span className={`badge ${r.status}`}>{r.status}</span>
                  {(r.status === "queued" || r.status === "running") && (
                    <button
                      type="button"
                      className="secondary"
                      onClick={() => api.cancelRun(r.id).then(() => refreshData())}
                    >
                      Cancel
                    </button>
                  )}
                  {r.status === "completed_with_errors" && (
                    <button
                      type="button"
                      className="secondary"
                      onClick={() => api.retryFailed(r.id).then(() => refreshData())}
                    >
                      Retry Failed
                    </button>
                  )}
                  {(r.status === "completed" || r.status === "completed_with_errors") && (
                    <button type="button" className="secondary" onClick={() => loadRunWorkspace(r)}>
                      Review
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </form>
      </div>

      {activeRun && (
        <div className="card" style={{ marginTop: "1.25rem" }}>
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              flexWrap: "wrap",
              gap: "0.75rem",
              alignItems: "center",
            }}
          >
            <h2 style={{ margin: 0 }}>
              3. Review — {activeRun.model_version.model} v{activeRun.model_version.version}{" "}
              <span className="badge">{activeRun.review_status}</span>
            </h2>
            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
              <select
                value={filterReviewStatus}
                onChange={(e) => setFilterReviewStatus(e.target.value)}
              >
                <option value="">All review statuses</option>
                <option value="pending">Pending</option>
                <option value="reviewed">Reviewed</option>
              </select>
              <select value={filterEdited} onChange={(e) => setFilterEdited(e.target.value)}>
                <option value="">Edited & unedited</option>
                <option value="true">Edited only</option>
                <option value="false">Unedited only</option>
              </select>
              <select
                value={sortOrder}
                onChange={(e) => setSortOrder(e.target.value as "ordinal" | "confidence")}
              >
                <option value="ordinal">Sort: Ordinal</option>
                <option value="confidence">Sort: Lowest confidence</option>
              </select>
              <button
                type="button"
                onClick={() =>
                  api
                    .markRunReviewed(activeRun.id)
                    .then((updated) => {
                      setActiveRun(updated);
                      refreshData();
                    })
                    .catch((e: Error) => setError(e.message))
                }
              >
                Mark Run Reviewed
              </button>
            </div>
          </div>

          <RunTimeline
            events={runEvents}
            hasMore={runEventsHasMore}
            loading={runEventsLoading}
            onLoadMore={() => {
              if (runEventsCursor) {
                void loadRunEvents(activeRun.id, runEventsCursor).catch((e: Error) =>
                  setError(e.message)
                );
              }
            }}
          />

          {activeRun.model_version.task_type === "text_classification" ? (
            <LabelTable
              runId={activeRun.id}
              items={runItems}
              labelMap={activeRun.model_version.label_map}
              searchQuery={searchQuery}
              onSearchChange={setSearchQuery}
              onItemsReload={() => loadRunWorkspace(activeRun)}
              onError={setError}
            />
          ) : runItems.length > 0 && selectedItem ? (
            <div className="viewer-layout">
              <div className="thumb-list">
                {runItems.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    className={`thumb-btn ${selectedItem.id === item.id ? "active" : ""}`}
                    onClick={() => setSelectedItemId(item.id)}
                  >
                    {item.thumb_url && <img src={item.thumb_url} alt={`Item ${item.ordinal}`} />}
                    <div>
                      <div>
                        #{item.ordinal + 1}{" "}
                        <span className="badge">{item.review_status}</span>
                      </div>
                      <small>
                        {item.annotations.filter((a) => a.status !== "deleted").length} box(es)
                      </small>
                    </div>
                  </button>
                ))}
              </div>
              <BoxEditor
                runId={activeRun.id}
                item={selectedItem}
                labelMap={activeRun.model_version.label_map}
                onItemChanged={(updated) =>
                  setRunItems((prev) => prev.map((it) => (it.id === updated.id ? updated : it)))
                }
                onNavigate={(delta) => {
                  const idx = runItems.findIndex((i) => i.id === selectedItem.id);
                  const next = runItems[idx + delta];
                  if (next) setSelectedItemId(next.id);
                }}
                onError={setError}
              />
            </div>
          ) : (
            <p style={{ color: "var(--muted)" }}>No items match the current filter.</p>
          )}

          <hr style={{ borderColor: "var(--border)", margin: "1.25rem 0" }} />
          <h3>4. Export Annotations</h3>
          <form
            onSubmit={handleExport}
            style={{ display: "flex", gap: "0.75rem", flexWrap: "wrap", alignItems: "center" }}
          >
            <select value={exportFormat} onChange={(e) => setExportFormat(e.target.value)}>
              {activeRun.model_version.task_type === "text_classification" ? (
                <>
                  <option value="csv">CSV (with original columns)</option>
                  <option value="json">Canonical JSON</option>
                </>
              ) : (
                <>
                  <option value="yolo">YOLO (.txt + data.yaml)</option>
                  <option value="coco">COCO (annotations.json)</option>
                  <option value="json">Canonical JSON</option>
                </>
              )}
            </select>
            <select value={exportScope} onChange={(e) => setExportScope(e.target.value)}>
              <option value="all">All succeeded items</option>
              <option value="reviewed_only">Reviewed items only</option>
            </select>
            {activeRun.model_version.task_type === "image_detection" && (
              <label style={{ display: "flex", alignItems: "center", gap: "0.35rem" }}>
                <input
                  type="checkbox"
                  checked={includeFiles}
                  onChange={(e) => setIncludeFiles(e.target.checked)}
                />
                Include image files
              </label>
            )}
            <button type="submit">Request Export</button>
          </form>

          <div style={{ marginTop: "0.75rem" }}>
            {exportsList.map((exp) => (
              <div key={exp.id} className="list-item">
                <div>
                  <strong>{exp.format.toUpperCase()}</strong> ({exp.scope}) ·{" "}
                  {exp.item_count ?? 0} item(s)
                </div>
                <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                  <span className={`badge ${exp.status}`}>{exp.status}</span>
                  {exp.status === "ready" && (
                    <a
                      href={api.exportDownloadUrl(exp.id)}
                      style={{ color: "var(--accent)", fontWeight: 600 }}
                    >
                      Download ZIP
                    </a>
                  )}
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
        </>
      )}
    </div>
  );
}
