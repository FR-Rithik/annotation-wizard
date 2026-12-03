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
  text_column: string | null;
  validation_report: Record<string, unknown> | null;
  created_at: string;
  expires_at: string | null;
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

export interface BBox {
  x_min: number;
  y_min: number;
  x_max: number;
  y_max: number;
}

export interface BBoxPayload {
  label_id: number;
  label: string;
  box: BBox;
  score?: number;
}

export interface LabelPayload {
  label_id: number;
  label: string;
  score?: number;
  scores?: Record<string, number>;
}

export type AnnotationPayload = BBoxPayload & Partial<LabelPayload>;

export interface Annotation {
  id: string;
  kind: string;
  original: AnnotationPayload | null;
  current: AnnotationPayload | null;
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
  text_content: string | null;
  annotations: Annotation[];
}

export interface ExportRecord {
  id: string;
  run_id: string;
  format: string;
  scope: string;
  include_files: boolean;
  status: string;
  file_sha256: string | null;
  size_bytes: number | null;
  item_count: number | null;
  error_message: string | null;
  created_at: string;
  completed_at?: string | null;
  expires_at?: string | null;
}

export interface PasswordResetResponse {
  message: string;
  development_token: string | null;
}

export interface RunEvent {
  id: number;
  event_type: string;
  message: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface AuditLog {
  id: number;
  occurred_at: string;
  actor_id: string | null;
  actor_role: string | null;
  action: string;
  entity_type: string;
  entity_id: string;
  outcome: string;
  ip_address: string | null;
  user_agent: string | null;
  details: Record<string, unknown>;
}

export interface AdminAdapter {
  adapter_key: string;
  task_type: string;
  data_type: string;
  annotation_kind: string;
  export_formats: string[];
  config_schema: Record<string, unknown>;
}

export interface AdminUser {
  id: string;
  email: string;
  display_name: string;
  role: string;
  is_active: boolean;
  created_at: string;
}

export interface AdminModelVersion {
  id: string;
  model_id: string;
  version: string;
  artifact_sha256: string;
  label_map: Record<string, string>;
  config: Record<string, unknown>;
  status: string;
  created_at: string;
}

export interface AdminModel {
  id: string;
  slug: string;
  name: string;
  description: string;
  task_type: string;
  adapter_key: string;
  is_active: boolean;
  versions: AdminModelVersion[];
}

export interface AdminStats {
  users_count: number;
  models_count: number;
  datasets_count: number;
  storage_bytes: number;
  runs_by_status: Record<string, number>;
}

export interface AdminMetrics {
  measured_at: string;
  window_hours: number;
  queue_depth: number;
  runs_by_status: Record<string, number>;
  storage_bytes: number;
  uploads_24h: { count: number; bytes: number; max_bytes: number };
  inference_ms: { p50: number | null; p95: number | null };
  failure_rate_by_adapter: Record<string, number>;
  export_build_ms: { p50: number | null; p95: number | null };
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
    const err = new Error(msg) as Error & { status?: number; code?: string };
    err.status = res.status;
    err.code = data?.error?.code;
    throw err;
  }
  return data as T;
}

export interface RunItemFilters {
  review_status?: string;
  label?: string;
  min_confidence?: number;
  edited?: boolean;
  search?: string;
  sort?: "ordinal" | "confidence";
  limit?: number;
  cursor?: number;
}

export interface AuditLogFilters {
  actor_id?: string;
  action?: string;
  entity_type?: string;
  entity_id?: string;
  outcome?: string;
  from?: string;
  to?: string;
  limit?: number;
  cursor?: string;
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
  requestPasswordReset: (email: string) =>
    apiFetch<PasswordResetResponse>("/auth/password-reset/request", {
      method: "POST",
      body: JSON.stringify({ email }),
    }),
  confirmPasswordReset: (token: string, new_password: string) =>
    apiFetch<{ message: string }>("/auth/password-reset/confirm", {
      method: "POST",
      body: JSON.stringify({ token, new_password }),
    }),
  logout: () => apiFetch<void>("/auth/logout", { method: "POST" }),
  listModels: () => apiFetch<ModelInfo[]>("/models"),
  listDatasets: () => apiFetch<CursorPage<Dataset>>("/datasets"),
  uploadDataset: (
    file: File,
    name?: string,
    dataType: "image" | "text" = "image",
    textColumn?: string
  ) => {
    const fd = new FormData();
    fd.append("file", file);
    if (name) fd.append("name", name);
    fd.append("data_type", dataType);
    if (textColumn) fd.append("text_column", textColumn);
    return apiFetch<Dataset>("/datasets", { method: "POST", body: fd });
  },
  patchDataset: (
    id: string,
    body: { name?: string; text_column?: string; extend_by_days?: number }
  ) =>
    apiFetch<Dataset>(`/datasets/${id}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  listRuns: () => apiFetch<CursorPage<Run>>("/runs"),
  createRun: (dataset_id: string, model_version_id: string) =>
    apiFetch<Run>("/runs", {
      method: "POST",
      body: JSON.stringify({ dataset_id, model_version_id, params: {} }),
    }),
  getRun: (id: string) => apiFetch<Run>(`/runs/${id}`),
  listRunEvents: (runId: string, cursor?: string, limit = 50) => {
    const qs = new URLSearchParams({ limit: String(limit) });
    if (cursor) qs.set("cursor", cursor);
    return apiFetch<CursorPage<RunEvent>>(`/runs/${runId}/events?${qs.toString()}`);
  },
  cancelRun: (id: string) => apiFetch<Run>(`/runs/${id}/cancel`, { method: "POST" }),
  retryFailed: (id: string) => apiFetch<Run>(`/runs/${id}/retry-failed`, { method: "POST" }),
  listRunItems: (runId: string, filters: RunItemFilters = {}) => {
    const qs = new URLSearchParams();
    if (filters.review_status) qs.set("review_status", filters.review_status);
    if (filters.label) qs.set("label", filters.label);
    if (filters.min_confidence !== undefined)
      qs.set("min_confidence", String(filters.min_confidence));
    if (filters.edited !== undefined) qs.set("edited", String(filters.edited));
    if (filters.search) qs.set("search", filters.search);
    if (filters.sort) qs.set("sort", filters.sort);
    if (filters.limit !== undefined) qs.set("limit", String(filters.limit));
    if (filters.cursor !== undefined) qs.set("cursor", String(filters.cursor));
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiFetch<CursorPage<RunItem>>(`/runs/${runId}/items${suffix}`);
  },
  getRunItem: (runId: string, itemId: string) =>
    apiFetch<RunItem>(`/runs/${runId}/items/${itemId}`),
  addAnnotation: (runId: string, itemId: string, current: BBoxPayload) =>
    apiFetch<Annotation>(`/runs/${runId}/items/${itemId}/annotations`, {
      method: "POST",
      body: JSON.stringify({ kind: "bbox", current }),
    }),
  patchAnnotation: (
    annotationId: string,
    expected_updated_at: string,
    current: BBoxPayload | LabelPayload
  ) =>
    apiFetch<Annotation>(`/annotations/${annotationId}`, {
      method: "PATCH",
      body: JSON.stringify({ expected_updated_at, current }),
    }),
  bulkAccept: (runId: string, min_confidence: number) =>
    apiFetch<{ accepted_count: number }>(`/runs/${runId}/bulk-accept`, {
      method: "POST",
      body: JSON.stringify({ min_confidence }),
    }),
  deleteAnnotation: (annotationId: string) =>
    apiFetch<void>(`/annotations/${annotationId}`, { method: "DELETE" }),
  resetAnnotation: (annotationId: string) =>
    apiFetch<Annotation>(`/annotations/${annotationId}/reset`, { method: "POST" }),
  resetItem: (runId: string, itemId: string) =>
    apiFetch<void>(`/runs/${runId}/items/${itemId}/reset`, { method: "POST" }),
  reviewItem: (runId: string, itemId: string, review_status: "reviewed" | "pending") =>
    apiFetch<{ id: string; review_status: string }>(
      `/runs/${runId}/items/${itemId}/review`,
      { method: "POST", body: JSON.stringify({ review_status }) }
    ),
  markRunReviewed: (runId: string) =>
    apiFetch<Run>(`/runs/${runId}/mark-reviewed`, { method: "POST" }),
  createExport: (
    runId: string,
    format: string,
    scope: string,
    include_files: boolean
  ) =>
    apiFetch<ExportRecord>(`/runs/${runId}/exports`, {
      method: "POST",
      body: JSON.stringify({ format, scope, include_files }),
    }),
  listExports: (runId: string) => apiFetch<ExportRecord[]>(`/runs/${runId}/exports`),
  exportDownloadUrl: (exportId: string) => `/api/v1/exports/${exportId}/download`,

  // Admin
  adminAdapters: () => apiFetch<AdminAdapter[]>("/admin/adapters"),
  adminModels: () => apiFetch<AdminModel[]>("/admin/models"),
  adminCreateModel: (body: {
    slug: string;
    name: string;
    description: string;
    task_type: string;
    adapter_key: string;
  }) => apiFetch<AdminModel>("/admin/models", { method: "POST", body: JSON.stringify(body) }),
  adminUploadVersion: (
    modelId: string,
    version: string,
    labelMapJson: string,
    configJson: string,
    file: File,
    tokenizer?: File
  ) => {
    const fd = new FormData();
    fd.append("version", version);
    fd.append("label_map", labelMapJson);
    fd.append("config", configJson);
    fd.append("file", file);
    if (tokenizer) fd.append("tokenizer", tokenizer);
    return apiFetch<AdminModelVersion>(`/admin/models/${modelId}/versions`, {
      method: "POST",
      body: fd,
    });
  },
  adminActivateVersion: (versionId: string) =>
    apiFetch<AdminModelVersion>(`/admin/model-versions/${versionId}/activate`, { method: "POST" }),
  adminRetireVersion: (versionId: string) =>
    apiFetch<AdminModelVersion>(`/admin/model-versions/${versionId}/retire`, { method: "POST" }),
  adminUsers: () => apiFetch<AdminUser[]>("/admin/users"),
  adminCreateUser: (body: {
    email: string;
    password: string;
    display_name: string;
    role: string;
  }) => apiFetch<AdminUser>("/admin/users", { method: "POST", body: JSON.stringify(body) }),
  adminPatchUser: (userId: string, body: { role?: string; is_active?: boolean }) =>
    apiFetch<AdminUser>(`/admin/users/${userId}`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),
  adminRuns: () => apiFetch<CursorPage<Run>>("/admin/runs"),
  adminStats: () => apiFetch<AdminStats>("/admin/stats"),
  adminMetrics: () => apiFetch<AdminMetrics>("/admin/metrics"),
  adminAuditLogs: (filters: AuditLogFilters = {}) => {
    const qs = new URLSearchParams();
    for (const key of [
      "actor_id",
      "action",
      "entity_type",
      "entity_id",
      "outcome",
      "from",
      "to",
      "limit",
      "cursor",
    ] as const) {
      const value = filters[key];
      if (value !== undefined && value !== "") qs.set(key, String(value));
    }
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return apiFetch<CursorPage<AuditLog>>(`/admin/audit-logs${suffix}`);
  },
};
