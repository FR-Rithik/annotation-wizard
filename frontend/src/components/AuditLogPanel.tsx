import { FormEvent, useState } from "react";
import { api, type AuditLog, type CursorPage } from "../api/client";

interface Props {
  onError: (message: string) => void;
}

function asUtc(value: string): string | undefined {
  return value ? new Date(value).toISOString() : undefined;
}

export function AuditLogPanel({ onError }: Props) {
  const [actorId, setActorId] = useState("");
  const [action, setAction] = useState("");
  const [entityType, setEntityType] = useState("");
  const [entityId, setEntityId] = useState("");
  const [outcome, setOutcome] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [logs, setLogs] = useState<AuditLog[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [hasLoaded, setHasLoaded] = useState(false);

  const load = async (cursor?: string) => {
    setLoading(true);
    try {
      const page: CursorPage<AuditLog> = await api.adminAuditLogs({
        actor_id: actorId || undefined,
        action: action || undefined,
        entity_type: entityType || undefined,
        entity_id: entityId || undefined,
        outcome: outcome || undefined,
        from: asUtc(from),
        to: asUtc(to),
        limit: 50,
        cursor,
      });
      setLogs((current) => (cursor ? [...current, ...page.items] : page.items));
      setNextCursor(page.next_cursor);
      setHasMore(page.has_more);
      setHasLoaded(true);
    } catch (error) {
      onError(error instanceof Error ? error.message : "Could not load audit logs");
    } finally {
      setLoading(false);
    }
  };

  const submit = (event: FormEvent) => {
    event.preventDefault();
    void load();
  };

  return (
    <section className="card">
      <h2>Audit Log</h2>
      <form className="audit-filter-grid" onSubmit={submit}>
        <label className="field">
          Actor ID
          <input value={actorId} onChange={(event) => setActorId(event.target.value)} />
        </label>
        <label className="field">
          Action
          <input value={action} onChange={(event) => setAction(event.target.value)} />
        </label>
        <label className="field">
          Entity type
          <input value={entityType} onChange={(event) => setEntityType(event.target.value)} />
        </label>
        <label className="field">
          Entity ID
          <input value={entityId} onChange={(event) => setEntityId(event.target.value)} />
        </label>
        <label className="field">
          Outcome
          <select value={outcome} onChange={(event) => setOutcome(event.target.value)}>
            <option value="">Any outcome</option>
            <option value="success">Success</option>
            <option value="denied">Denied</option>
            <option value="error">Error</option>
          </select>
        </label>
        <label className="field">
          From
          <input
            type="datetime-local"
            value={from}
            onChange={(event) => setFrom(event.target.value)}
          />
        </label>
        <label className="field">
          To
          <input
            type="datetime-local"
            value={to}
            onChange={(event) => setTo(event.target.value)}
          />
        </label>
        <div className="audit-filter-action">
          <button type="submit" disabled={loading}>
            Apply Filters
          </button>
        </div>
      </form>

      {!hasLoaded ? (
        <p style={{ color: "var(--muted)" }}>Apply filters to load audit entries.</p>
      ) : logs.length === 0 ? (
        <p style={{ color: "var(--muted)" }}>No audit entries match these filters.</p>
      ) : (
        <div className="audit-log-list">
          {logs.map((log) => (
            <article className="audit-log-entry" key={log.id}>
              <div className="audit-log-heading">
                <strong>{log.action}</strong>
                <span className={`badge ${log.outcome}`}>{log.outcome}</span>
                <time dateTime={log.occurred_at}>{new Date(log.occurred_at).toLocaleString()}</time>
              </div>
              <div className="audit-log-meta">
                <span>
                  {log.entity_type}: {log.entity_id}
                </span>
                <span>Actor: {log.actor_id ?? "anonymous"} ({log.actor_role ?? "unknown"})</span>
                {log.ip_address && <span>IP: {log.ip_address}</span>}
                {log.user_agent && <span>Client: {log.user_agent}</span>}
              </div>
              {Object.keys(log.details).length > 0 && (
                <pre className="audit-log-details">{JSON.stringify(log.details, null, 2)}</pre>
              )}
            </article>
          ))}
        </div>
      )}
      {hasMore && nextCursor && (
        <button
          type="button"
          className="secondary"
          disabled={loading}
          onClick={() => void load(nextCursor)}
        >
          {loading ? "Loading…" : "Load Older Entries"}
        </button>
      )}
    </section>
  );
}
