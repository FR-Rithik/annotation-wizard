import { FormEvent, useEffect, useState } from "react";
import {
  api,
  type AdminAdapter,
  type AdminModel,
  type AdminMetrics,
  type AdminStats,
  type AdminUser,
  type Run,
} from "../api/client";
import { AuditLogPanel } from "./AuditLogPanel";

interface Props {
  onError: (msg: string) => void;
}

export function AdminConsole({ onError }: Props) {
  const [activeTab, setActiveTab] = useState<"overview" | "audit">("overview");
  const [adapters, setAdapters] = useState<AdminAdapter[]>([]);
  const [models, setModels] = useState<AdminModel[]>([]);
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [runs, setRuns] = useState<Run[]>([]);
  const [stats, setStats] = useState<AdminStats | null>(null);
  const [metrics, setMetrics] = useState<AdminMetrics | null>(null);

  // Create model form
  const [slug, setSlug] = useState("");
  const [name, setName] = useState("");
  const [adapterKey, setAdapterKey] = useState("yolo_detection");

  // Upload version form
  const [targetModelId, setTargetModelId] = useState("");
  const [versionStr, setVersionStr] = useState("1.0.0");
  const [labelMapJson, setLabelMapJson] = useState('{"0": "D00", "1": "D10"}');
  const [configJson, setConfigJson] = useState("{}");
  const [onnxFile, setOnnxFile] = useState<File | null>(null);

  // Create user form
  const [uEmail, setUEmail] = useState("");
  const [uPassword, setUPassword] = useState("");
  const [uName, setUName] = useState("");
  const [uRole, setURole] = useState("user");

  const reload = async () => {
    const [a, m, u, r, s, metricsSnapshot] = await Promise.all([
      api.adminAdapters(),
      api.adminModels(),
      api.adminUsers(),
      api.adminRuns(),
      api.adminStats(),
      api.adminMetrics(),
    ]);
    setAdapters(a);
    setModels(m);
    setUsers(u);
    setRuns(r.items);
    setStats(s);
    setMetrics(metricsSnapshot);
    if (!targetModelId && m[0]) setTargetModelId(m[0].id);
  };

  useEffect(() => {
    reload().catch((e: Error) => onError(e.message));
  }, []);

  const handleCreateModel = async (e: FormEvent) => {
    e.preventDefault();
    const adapter = adapters.find((a) => a.adapter_key === adapterKey);
    if (!adapter) return;
    try {
      await api.adminCreateModel({
        slug,
        name,
        description: "",
        task_type: adapter.task_type,
        adapter_key: adapterKey,
      });
      setSlug("");
      setName("");
      await reload();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to create model");
    }
  };

  const handleUploadVersion = async (e: FormEvent) => {
    e.preventDefault();
    if (!targetModelId || !onnxFile) return;
    try {
      await api.adminUploadVersion(targetModelId, versionStr, labelMapJson, configJson, onnxFile);
      setOnnxFile(null);
      await reload();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to upload version");
    }
  };

  const handleCreateUser = async (e: FormEvent) => {
    e.preventDefault();
    try {
      await api.adminCreateUser({
        email: uEmail,
        password: uPassword,
        display_name: uName,
        role: uRole,
      });
      setUEmail("");
      setUPassword("");
      setUName("");
      await reload();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to create user");
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "1.25rem" }}>
      <nav className="admin-tabs" aria-label="Admin sections">
        <button
          type="button"
          className={activeTab === "overview" ? "" : "secondary"}
          onClick={() => setActiveTab("overview")}
        >
          Overview
        </button>
        <button
          type="button"
          className={activeTab === "audit" ? "" : "secondary"}
          onClick={() => setActiveTab("audit")}
        >
          Audit Log
        </button>
      </nav>
      {activeTab === "audit" ? (
        <AuditLogPanel onError={onError} />
      ) : (
        <>
      {stats && (
        <div className="card">
          <h2>System Overview</h2>
          <div style={{ display: "flex", gap: "1.5rem", flexWrap: "wrap" }}>
            <div>Users: <strong>{stats.users_count}</strong></div>
            <div>Models: <strong>{stats.models_count}</strong></div>
            <div>Datasets: <strong>{stats.datasets_count}</strong></div>
            <div>Storage: <strong>{(stats.storage_bytes / (1024 * 1024)).toFixed(2)} MB</strong></div>
          </div>
        </div>
      )}

      {metrics && (
        <div className="card">
          <h2>Operations (last 24 hours)</h2>
          <div className="metrics-grid">
            <div>Queued runs: <strong>{metrics.queue_depth}</strong></div>
            <div>Uploads: <strong>{metrics.uploads_24h.count}</strong></div>
            <div>
              Upload volume: <strong>{(metrics.uploads_24h.bytes / (1024 * 1024)).toFixed(2)} MB</strong>
            </div>
            <div>Inference p95: <strong>{metrics.inference_ms.p95 ?? "—"} ms</strong></div>
            <div>Export build p95: <strong>{metrics.export_build_ms.p95 ?? "—"} ms</strong></div>
          </div>
          <div className="metrics-adapters">
            {Object.entries(metrics.failure_rate_by_adapter).map(([adapter, rate]) => (
              <span key={adapter} className="badge">
                {adapter}: {(rate * 100).toFixed(1)}% failed
              </span>
            ))}
          </div>
        </div>
      )}

      <div className="grid">
        <form className="card" onSubmit={handleCreateModel}>
          <h2>Register Model</h2>
          <div className="field">
            <label>Slug (a-z, 0-9, -)</label>
            <input required value={slug} onChange={(e) => setSlug(e.target.value)} />
          </div>
          <div className="field">
            <label>Name</label>
            <input required value={name} onChange={(e) => setName(e.target.value)} />
          </div>
          <div className="field">
            <label>Adapter</label>
            <select value={adapterKey} onChange={(e) => setAdapterKey(e.target.value)}>
              {adapters.map((a) => (
                <option key={a.adapter_key} value={a.adapter_key}>
                  {a.adapter_key} ({a.task_type})
                </option>
              ))}
            </select>
          </div>
          <button type="submit">Create Model</button>
        </form>

        <form className="card" onSubmit={handleUploadVersion}>
          <h2>Upload Model Version (.onnx)</h2>
          <div className="field">
            <label>Model</label>
            <select
              value={targetModelId}
              onChange={(e) => setTargetModelId(e.target.value)}
              required
            >
              {models.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name} ({m.adapter_key})
                </option>
              ))}
            </select>
          </div>
          <div className="field">
            <label>Version</label>
            <input required value={versionStr} onChange={(e) => setVersionStr(e.target.value)} />
          </div>
          <div className="field">
            <label>Label Map JSON</label>
            <input required value={labelMapJson} onChange={(e) => setLabelMapJson(e.target.value)} />
          </div>
          <div className="field">
            <label>Config JSON</label>
            <input required value={configJson} onChange={(e) => setConfigJson(e.target.value)} />
          </div>
          <div className="field">
            <label>ONNX Artifact</label>
            <input
              type="file"
              accept=".onnx"
              required
              onChange={(e) => setOnnxFile(e.target.files?.[0] ?? null)}
            />
          </div>
          <button type="submit" disabled={!onnxFile || !targetModelId}>
            Upload Version
          </button>
        </form>
      </div>

      <div className="card">
        <h2>Model Registry</h2>
        {models.map((m) => (
          <div key={m.id} style={{ marginBottom: "1rem" }}>
            <strong>{m.name}</strong> ({m.slug} · {m.adapter_key})
            {m.versions.map((v) => (
              <div key={v.id} className="list-item">
                <div>
                  v{v.version} · <span className="badge">{v.status}</span> ·{" "}
                  <small>{v.artifact_sha256.slice(0, 12)}…</small>
                </div>
                <div style={{ display: "flex", gap: "0.5rem" }}>
                  {v.status === "draft" && (
                    <button
                      type="button"
                      onClick={() =>
                        api
                          .adminActivateVersion(v.id)
                          .then(reload)
                          .catch((e: Error) => onError(e.message))
                      }
                    >
                      Activate
                    </button>
                  )}
                  {v.status === "active" && (
                    <button
                      type="button"
                      className="secondary"
                      onClick={() =>
                        api
                          .adminRetireVersion(v.id)
                          .then(reload)
                          .catch((e: Error) => onError(e.message))
                      }
                    >
                      Retire
                    </button>
                  )}
                </div>
              </div>
            ))}
          </div>
        ))}
      </div>

      <div className="grid">
        <form className="card" onSubmit={handleCreateUser}>
          <h2>Create User</h2>
          <div className="field">
            <label>Email</label>
            <input type="email" required value={uEmail} onChange={(e) => setUEmail(e.target.value)} />
          </div>
          <div className="field">
            <label>Display name</label>
            <input required value={uName} onChange={(e) => setUName(e.target.value)} />
          </div>
          <div className="field">
            <label>Password (min 10 chars)</label>
            <input
              type="password"
              required
              minLength={10}
              value={uPassword}
              onChange={(e) => setUPassword(e.target.value)}
            />
          </div>
          <div className="field">
            <label>Role</label>
            <select value={uRole} onChange={(e) => setURole(e.target.value)}>
              <option value="user">user</option>
              <option value="demo">demo</option>
              <option value="admin">admin</option>
            </select>
          </div>
          <button type="submit">Create User</button>
        </form>

        <div className="card">
          <h2>Users & Roles</h2>
          {users.map((u) => (
            <div key={u.id} className="list-item">
              <div>
                <strong>{u.display_name}</strong> ({u.email})
              </div>
              <div style={{ display: "flex", gap: "0.4rem", alignItems: "center" }}>
                <select
                  value={u.role}
                  onChange={(e) =>
                    api.adminPatchUser(u.id, { role: e.target.value }).then(reload)
                  }
                >
                  <option value="user">user</option>
                  <option value="demo">demo</option>
                  <option value="admin">admin</option>
                </select>
                <button
                  type="button"
                  className="secondary"
                  onClick={() =>
                    api.adminPatchUser(u.id, { is_active: !u.is_active }).then(reload)
                  }
                >
                  {u.is_active ? "Deactivate" : "Activate"}
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>

      <div className="card">
        <h2>All Runs (Read-Only)</h2>
        {runs.map((r) => (
          <div key={r.id} className="list-item">
            <div>
              <strong>{r.model_version.model} v{r.model_version.version}</strong> · {r.items_done}/
              {r.items_total}
            </div>
            <span className={`badge ${r.status}`}>{r.status}</span>
          </div>
        ))}
      </div>
        </>
      )}
    </div>
  );
}
