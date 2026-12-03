import type { RunEvent } from "../api/client";

interface Props {
  events: RunEvent[];
  hasMore: boolean;
  loading: boolean;
  onLoadMore: () => void;
}

export function RunTimeline({ events, hasMore, loading, onLoadMore }: Props) {
  return (
    <section className="card" aria-label="Run timeline">
      <h3>Run Timeline</h3>
      {events.length === 0 ? (
        <p style={{ color: "var(--muted)" }}>No run events yet.</p>
      ) : (
        <ol className="timeline-list">
          {events.map((event) => (
            <li key={event.id} className="timeline-event">
              <time dateTime={event.created_at}>
                {new Date(event.created_at).toLocaleString()}
              </time>
              <span className="badge">{event.event_type.replaceAll("_", " ")}</span>
              <span>{event.message}</span>
            </li>
          ))}
        </ol>
      )}
      {hasMore && (
        <button type="button" className="secondary" disabled={loading} onClick={onLoadMore}>
          {loading ? "Loading…" : "Load Older Events"}
        </button>
      )}
    </section>
  );
}
