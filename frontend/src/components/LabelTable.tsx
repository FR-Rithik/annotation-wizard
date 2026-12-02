import { useCallback, useEffect, useMemo, useState } from "react";
import { api, type RunItem } from "../api/client";

interface Props {
  runId: string;
  items: RunItem[];
  labelMap: Record<string, string>;
  lowConfidenceThreshold?: number;
  searchQuery: string;
  onSearchChange: (q: string) => void;
  onItemsReload: () => Promise<void>;
  onError: (msg: string) => void;
}

export function LabelTable({
  runId,
  items,
  labelMap,
  lowConfidenceThreshold = 0.6,
  searchQuery,
  onSearchChange,
  onItemsReload,
  onError,
}: Props) {
  const [activeIdx, setActiveIdx] = useState(0);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [bulkThreshold, setBulkThreshold] = useState(0.8);

  const labelEntries = useMemo(
    () =>
      Object.entries(labelMap)
        .map(([k, v]) => ({ id: Number(k), name: v }))
        .sort((a, b) => a.id - b.id),
    [labelMap]
  );

  const handleLabelChange = useCallback(
    async (item: RunItem, newLabelId: number) => {
      const ann = item.annotations.find((a) => a.kind === "label" && a.status !== "deleted");
      const labelName = labelMap[String(newLabelId)];
      if (!ann || !labelName) return;
      try {
        await api.patchAnnotation(ann.id, ann.updated_at, {
          label_id: newLabelId,
          label: labelName,
        });
        await onItemsReload();
      } catch (err) {
        onError(err instanceof Error ? err.message : "Failed to update label");
        await onItemsReload();
      }
    },
    [labelMap, onItemsReload, onError]
  );

  const handleAcceptRow = useCallback(
    async (item: RunItem) => {
      try {
        await api.reviewItem(runId, item.id, "reviewed");
        await onItemsReload();
      } catch (err) {
        onError(err instanceof Error ? err.message : "Failed to accept row");
      }
    },
    [runId, onItemsReload, onError]
  );

  const handleBulkAccept = async () => {
    try {
      await api.bulkAccept(runId, bulkThreshold);
      await onItemsReload();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Bulk accept failed");
    }
  };

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement) return;
      if (items.length === 0) return;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setActiveIdx((i) => Math.min(items.length - 1, i + 1));
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setActiveIdx((i) => Math.max(0, i - 1));
      } else if (e.key === "Enter") {
        const current = items[activeIdx];
        if (current) handleAcceptRow(current);
      } else if (/^[1-9]$/.test(e.key)) {
        const current = items[activeIdx];
        const entry = labelEntries[Number(e.key) - 1];
        if (current && entry) handleLabelChange(current, entry.id);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [items, activeIdx, labelEntries, handleAcceptRow, handleLabelChange]);

  return (
    <div style={{ marginTop: "1rem" }}>
      <div
        style={{
          display: "flex",
          gap: "0.75rem",
          flexWrap: "wrap",
          alignItems: "center",
          marginBottom: "0.75rem",
        }}
      >
        <input
          placeholder="Search text…"
          value={searchQuery}
          onChange={(e) => onSearchChange(e.target.value)}
          style={{ minWidth: 220 }}
        />
        <label style={{ display: "flex", alignItems: "center", gap: "0.35rem", fontSize: "0.9rem" }}>
          Bulk accept ≥ {Math.round(bulkThreshold * 100)}%
          <input
            type="range"
            min={0.5}
            max={0.99}
            step={0.05}
            value={bulkThreshold}
            onChange={(e) => setBulkThreshold(Number(e.target.value))}
          />
        </label>
        <button type="button" onClick={handleBulkAccept}>
          Bulk Accept
        </button>
      </div>

      <div style={{ overflowX: "auto" }}>
        <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.92rem" }}>
          <thead>
            <tr style={{ borderBottom: "1px solid var(--border)", textAlign: "left" }}>
              <th style={{ padding: "0.5rem" }}>#</th>
              <th style={{ padding: "0.5rem" }}>Text</th>
              <th style={{ padding: "0.5rem" }}>Predicted</th>
              <th style={{ padding: "0.5rem" }}>Confidence</th>
              <th style={{ padding: "0.5rem" }}>Final Label</th>
              <th style={{ padding: "0.5rem" }}>Status</th>
              <th style={{ padding: "0.5rem" }}>Action</th>
            </tr>
          </thead>
          <tbody>
            {items.map((it, idx) => {
              const ann = it.annotations.find((a) => a.kind === "label" && a.status !== "deleted");
              const conf = ann?.confidence ?? 0;
              const isLow = conf < lowConfidenceThreshold;
              const isActive = idx === activeIdx;
              const isExpanded = expandedId === it.id;
              const text = it.text_content ?? "";
              const displayText =
                isExpanded || text.length <= 120 ? text : `${text.slice(0, 120)}…`;

              return (
                <tr
                  key={it.id}
                  onClick={() => setActiveIdx(idx)}
                  style={{
                    borderBottom: "1px solid var(--border)",
                    background: isActive
                      ? "rgba(56, 189, 248, 0.12)"
                      : isLow
                      ? "rgba(250, 204, 21, 0.08)"
                      : "transparent",
                  }}
                >
                  <td style={{ padding: "0.5rem" }}>{it.ordinal + 1}</td>
                  <td
                    style={{ padding: "0.5rem", maxWidth: 420, cursor: "pointer" }}
                    onClick={() => setExpandedId(isExpanded ? null : it.id)}
                  >
                    {displayText}
                  </td>
                  <td style={{ padding: "0.5rem" }}>{ann?.original?.label ?? "—"}</td>
                  <td style={{ padding: "0.5rem" }}>{Math.round(conf * 100)}%</td>
                  <td style={{ padding: "0.5rem" }}>
                    {ann && (
                      <select
                        value={ann.current?.label_id ?? ann.original?.label_id ?? 0}
                        onChange={(e) => handleLabelChange(it, Number(e.target.value))}
                      >
                        {labelEntries.map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.name}
                          </option>
                        ))}
                      </select>
                    )}
                  </td>
                  <td style={{ padding: "0.5rem" }}>
                    <span className="badge">{it.review_status}</span>
                  </td>
                  <td style={{ padding: "0.5rem" }}>
                    <button
                      type="button"
                      className="secondary"
                      onClick={() => handleAcceptRow(it)}
                    >
                      Accept
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
