export interface User {
  id: string;
  email: string;
  display_name: string;
  role: string;
}

export interface ModelVersion {
  id: string;
  version: string;
  label_map: Record<string, string>;
  config: Record<string, unknown>;
  status: string;
}

export interface ModelInfo {
  id: string;
  slug: string;
  name: string;
  description: string;
  task_type: string;
  adapter_key: string;
  versions: ModelVersion[];
}

export interface Dataset {
  id: string;
  name: string;
  data_type: string;
  status: string;
  source_filename: string;
  item_count: number;
  size_bytes: number;
  validation_report: Record<string, unknown> | null;
  created_at: string;
}

export interface Run {
  id: string;
  dataset_id: string;
  model_version_id: string;
  status: string;
  review_status: string;
  items_total: number;
  items_done: number;
  items_failed: number;
  error_summary: string | null;
  model_version: {
    model: string;
    version: string;
    task_type: string;
    label_map: Record<string, string>;
  };
}

export interface BBoxPayload {
  label_id: number;
  label: string;
  box: { x_min: number; y_min: number; x_max: number; y_max: number };
  score?: number;
}

export interface Annotation {
  id: string;
  kind: string;
  original: BBoxPayload | null;
  current: BBoxPayload | null;
  status: string;
  confidence: number | null;
  updated_at: string;
}

export interface RunItem {
  id: string;
  dataset_item_id: string;
  ordinal: number;
  status: string;
  error_message: string | null;
  inference_ms: number | null;
  review_status: string;
  metadata: Record<string, unknown>;
  file_url: string | null;
  thumb_url: string | null;
  annotations: Annotation[];
}

export interface CursorPage<T> {
  items: T[];
  next_cursor: string | null;
  has_more: boolean;
}

function getCsrfToken(): string | null {
  const match = document.cookie.match(/(?:^|;\s*)aw_csrf=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : null;
}

async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const method = (init.method ?? "GET").toUpperCase();
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    const csrf = getCsrfToken();
    if (csrf) headers.set("X-CSRF-Token", csrf);
  }
  if (!(init.body instanceof FormData) && !headers.has("Content-Type") && init.body) {
    headers.set("Content-Type", "application/json");
  }

  const res = await fetch(`/api/v1${path}`, {
    ...init,
    headers,
    credentials: "include",
  });

  if (res.status === 204) {
    return undefined as T;
  }

  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const msg = data?.error?.message ?? `Request failed (${res.status})`;
    throw new Error(msg);
  }
  return data as T;
}

export const api = {
  me: () => apiFetch<User>("/auth/me"),
  login: (email: string, password: string) =>
    apiFetch<User>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  register: (email: string, password: string, display_name: string) =>
    apiFetch<User>("/auth/register", {
      method: "POST",
      body: JSON.stringify({ email, password, display_name }),
    }),
  logout: () => apiFetch<void>("/auth/logout", { method: "POST" }),
  listModels: () => apiFetch<ModelInfo[]>("/models"),
  listDatasets: () => apiFetch<CursorPage<Dataset>>("/datasets"),
  uploadDataset: (file: File, name?: string) => {
    const fd = new FormData();
    fd.append("file", file);
    if (name) fd.append("name", name);
    fd.append("data_type", "image");
    return apiFetch<Dataset>("/datasets", { method: "POST", body: fd });
  },
  getDataset: (id: string) => apiFetch<Dataset>(`/datasets/${id}`),
  listRuns: () => apiFetch<CursorPage<Run>>("/runs"),
  createRun: (dataset_id: string, model_version_id: string) =>
    apiFetch<Run>("/runs", {
      method: "POST",
      body: JSON.stringify({ dataset_id, model_version_id, params: {} }),
    }),
  getRun: (id: string) => apiFetch<Run>(`/runs/${id}`),
  listRunItems: (runId: string) => apiFetch<CursorPage<RunItem>>(`/runs/${runId}/items`),
};
