import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, type Annotation, type BBox, type BBoxPayload, type RunItem } from "../api/client";

const PALETTE = ["#38bdf8", "#facc15", "#4ade80", "#fb7185", "#c084fc"];

interface Props {
  runId: string;
  item: RunItem;
  labelMap: Record<string, string>;
  onItemChanged: (updated: RunItem) => void;
  onNavigate: (delta: -1 | 1) => void;
  onError: (msg: string) => void;
}

type DragMode =
  | { kind: "none" }
  | { kind: "draw"; startX: number; startY: number; curX: number; curY: number }
  | { kind: "move"; annId: string; startX: number; startY: number; origBox: BBox }
  | { kind: "resize"; annId: string; corner: "nw" | "ne" | "sw" | "se"; origBox: BBox };

export function BoxEditor({
  runId,
  item,
  labelMap,
  onItemChanged,
  onNavigate,
  onError,
}: Props) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);
  const [imgSize, setImgSize] = useState<{ w: number; h: number }>({ w: 0, h: 0 });

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [drawMode, setDrawMode] = useState(false);
  const [showOriginal, setShowOriginal] = useState(false);
  const [confFilter, setConfFilter] = useState(0);
  const [drag, setDrag] = useState<DragMode>({ kind: "none" });
  const [draftBox, setDraftBox] = useState<{ annId: string; box: BBox } | null>(null);

  const labelEntries = useMemo(
    () =>
      Object.entries(labelMap)
        .map(([k, v]) => ({ id: Number(k), name: v }))
        .sort((a, b) => a.id - b.id),
    [labelMap]
  );
  const [activeClassId, setActiveClassId] = useState<number>(labelEntries[0]?.id ?? 0);

  const visibleAnnotations = useMemo(
    () =>
      item.annotations.filter((a) => {
        if (a.status === "deleted" || !a.current || a.kind !== "bbox") return false;
        if (a.confidence !== null && a.confidence < confFilter) return false;
        return true;
      }),
    [item.annotations, confFilter]
  );

  const reloadItem = useCallback(async () => {
    const fresh = await api.getRunItem(runId, item.id);
    onItemChanged(fresh);
  }, [runId, item.id, onItemChanged]);

  useEffect(() => {
    setSelectedId(null);
    setDraftBox(null);
    if (!item.file_url) return;
    const img = new Image();
    img.crossOrigin = "use-credentials";
    img.onload = () => {
      imgRef.current = img;
      setImgSize({ w: img.naturalWidth, h: img.naturalHeight });
    };
    img.src = item.file_url;
  }, [item.id, item.file_url]);

  // Render canvas
  useEffect(() => {
    const canvas = canvasRef.current;
    const img = imgRef.current;
    if (!canvas || !img || imgSize.w === 0) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    canvas.width = imgSize.w;
    canvas.height = imgSize.h;
    ctx.drawImage(img, 0, 0);

    const lineW = Math.max(2, Math.round(imgSize.w / 320));
    const fontSize = Math.max(14, Math.round(imgSize.w / 45));
    ctx.font = `600 ${fontSize}px Inter, system-ui, sans-serif`;

    // Optional original dashed overlay
    if (showOriginal) {
      ctx.save();
      ctx.setLineDash([8, 6]);
      ctx.lineWidth = lineW;
      ctx.strokeStyle = "#cbd5e1";
      for (const ann of item.annotations) {
        if (!ann.original || ann.kind !== "bbox") continue;
        const b = ann.original.box;
        ctx.strokeRect(b.x_min, b.y_min, b.x_max - b.x_min, b.y_max - b.y_min);
      }
      ctx.restore();
    }

    // Current boxes
    for (const ann of visibleAnnotations) {
      const val = ann.current!;
      const b = draftBox && draftBox.annId === ann.id ? draftBox.box : val.box;
      const color = PALETTE[val.label_id % PALETTE.length];
      const isSelected = ann.id === selectedId;

      ctx.strokeStyle = isSelected ? "#ffffff" : color;
      ctx.lineWidth = isSelected ? lineW + 2 : lineW;
      ctx.strokeRect(b.x_min, b.y_min, b.x_max - b.x_min, b.y_max - b.y_min);

      const text =
        ann.confidence !== null
          ? `${val.label} (${Math.round(ann.confidence * 100)}%)`
          : val.label;
      const metrics = ctx.measureText(text);
      const pad = 4;
      const boxH = fontSize + pad * 2;
      const labelY = Math.max(0, b.y_min - boxH);
      ctx.fillStyle = color;
      ctx.fillRect(b.x_min, labelY, metrics.width + pad * 2, boxH);
      ctx.fillStyle = "#0f172a";
      ctx.fillText(text, b.x_min + pad, labelY + fontSize);

      if (isSelected) {
        const hs = Math.max(8, Math.round(imgSize.w / 100));
        ctx.fillStyle = "#ffffff";
        for (const [hx, hy] of [
          [b.x_min, b.y_min],
          [b.x_max, b.y_min],
          [b.x_min, b.y_max],
          [b.x_max, b.y_max],
        ]) {
          ctx.fillRect(hx - hs / 2, hy - hs / 2, hs, hs);
        }
      }
    }

    if (drag.kind === "draw") {
      const x = Math.min(drag.startX, drag.curX);
      const y = Math.min(drag.startY, drag.curY);
      const w = Math.abs(drag.curX - drag.startX);
      const h = Math.abs(drag.curY - drag.startY);
      ctx.strokeStyle = "#38bdf8";
      ctx.lineWidth = lineW;
      ctx.strokeRect(x, y, w, h);
    }
  }, [imgSize, visibleAnnotations, item.annotations, selectedId, showOriginal, drag, draftBox]);

  const toImageCoords = (e: React.MouseEvent<HTMLCanvasElement>): { x: number; y: number } => {
    const canvas = canvasRef.current!;
    const rect = canvas.getBoundingClientRect();
    const x = ((e.clientX - rect.left) / rect.width) * canvas.width;
    const y = ((e.clientY - rect.top) / rect.height) * canvas.height;
    return {
      x: Math.max(0, Math.min(canvas.width, x)),
      y: Math.max(0, Math.min(canvas.height, y)),
    };
  };

  const commitPatch = useCallback(
    async (ann: Annotation, payload: BBoxPayload) => {
      try {
        await api.patchAnnotation(ann.id, ann.updated_at, payload);
        await reloadItem();
      } catch (err) {
        onError(err instanceof Error ? err.message : "Failed to save edit");
        await reloadItem();
      }
    },
    [reloadItem, onError]
  );

  const handleDeleteSelected = useCallback(async () => {
    if (!selectedId) return;
    try {
      await api.deleteAnnotation(selectedId);
      setSelectedId(null);
      await reloadItem();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Delete failed");
    }
  }, [selectedId, reloadItem, onError]);

  const handleClassChange = useCallback(
    async (classId: number) => {
      setActiveClassId(classId);
      if (!selectedId) return;
      const ann = item.annotations.find((a) => a.id === selectedId);
      const labelName = labelMap[String(classId)];
      if (!ann || !ann.current || !labelName) return;
      await commitPatch(ann, {
        label_id: classId,
        label: labelName,
        box: ann.current.box,
      });
    },
    [selectedId, item.annotations, labelMap, commitPatch]
  );

  const handleMarkReviewedAndNext = useCallback(async () => {
    try {
      await api.reviewItem(runId, item.id, "reviewed");
      await reloadItem();
      onNavigate(1);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Failed to mark reviewed");
    }
  }, [runId, item.id, reloadItem, onNavigate, onError]);

  const handleResetItem = useCallback(async () => {
    try {
      await api.resetItem(runId, item.id);
      await reloadItem();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Reset failed");
    }
  }, [runId, item.id, reloadItem, onError]);

  // Keyboard shortcuts (SPEC.md §7.3)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement) return;
      if (e.key === "j" || e.key === "J" || e.key === "ArrowRight") {
        onNavigate(1);
      } else if (e.key === "k" || e.key === "K" || e.key === "ArrowLeft") {
        onNavigate(-1);
      } else if (e.key === "b" || e.key === "B") {
        setDrawMode((d) => !d);
      } else if (e.key === "o" || e.key === "O") {
        setShowOriginal((s) => !s);
      } else if (e.key === "r" || e.key === "R") {
        handleResetItem();
      } else if (e.key === "Enter") {
        handleMarkReviewedAndNext();
      } else if (e.key === "Delete" || e.key === "Backspace") {
        handleDeleteSelected();
      } else if (/^[1-9]$/.test(e.key)) {
        const idx = Number(e.key) - 1;
        if (labelEntries[idx]) {
          handleClassChange(labelEntries[idx].id);
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    onNavigate,
    handleResetItem,
    handleMarkReviewedAndNext,
    handleDeleteSelected,
    handleClassChange,
    labelEntries,
  ]);

  const onMouseDown = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const { x, y } = toImageCoords(e);
    if (drawMode) {
      setDrag({ kind: "draw", startX: x, startY: y, curX: x, curY: y });
      return;
    }

    const hitTol = Math.max(10, imgSize.w / 80);
    if (selectedId) {
      const sel = visibleAnnotations.find((a) => a.id === selectedId);
      if (sel?.current) {
        const b = sel.current.box;
        const corners: Array<["nw" | "ne" | "sw" | "se", number, number]> = [
          ["nw", b.x_min, b.y_min],
          ["ne", b.x_max, b.y_min],
          ["sw", b.x_min, b.y_max],
          ["se", b.x_max, b.y_max],
        ];
        for (const [corner, cx, cy] of corners) {
          if (Math.abs(x - cx) <= hitTol && Math.abs(y - cy) <= hitTol) {
            setDrag({ kind: "resize", annId: sel.id, corner, origBox: { ...b } });
            return;
          }
        }
      }
    }

    // Hit test boxes (topmost last in render, search reverse)
    for (let i = visibleAnnotations.length - 1; i >= 0; i--) {
      const ann = visibleAnnotations[i];
      const b = ann.current!.box;
      if (x >= b.x_min && x <= b.x_max && y >= b.y_min && y <= b.y_max) {
        setSelectedId(ann.id);
        setActiveClassId(ann.current!.label_id);
        setDrag({ kind: "move", annId: ann.id, startX: x, startY: y, origBox: { ...b } });
        return;
      }
    }
    setSelectedId(null);
  };

  const onMouseMove = (e: React.MouseEvent<HTMLCanvasElement>) => {
    if (drag.kind === "none") return;
    const { x, y } = toImageCoords(e);
    if (drag.kind === "draw") {
      setDrag({ ...drag, curX: x, curY: y });
    } else if (drag.kind === "move") {
      const dx = x - drag.startX;
      const dy = y - drag.startY;
      const w = drag.origBox.x_max - drag.origBox.x_min;
      const h = drag.origBox.y_max - drag.origBox.y_min;
      const nx = Math.max(0, Math.min(imgSize.w - w, drag.origBox.x_min + dx));
      const ny = Math.max(0, Math.min(imgSize.h - h, drag.origBox.y_min + dy));
      setDraftBox({
        annId: drag.annId,
        box: { x_min: nx, y_min: ny, x_max: nx + w, y_max: ny + h },
      });
    } else if (drag.kind === "resize") {
      const b = { ...drag.origBox };
      if (drag.corner.includes("w")) b.x_min = Math.min(x, b.x_max - 4);
      if (drag.corner.includes("e")) b.x_max = Math.max(x, b.x_min + 4);
      if (drag.corner.includes("n")) b.y_min = Math.min(y, b.y_max - 4);
      if (drag.corner.includes("s")) b.y_max = Math.max(y, b.y_min + 4);
      setDraftBox({ annId: drag.annId, box: b });
    }
  };

  const onMouseUp = async () => {
    if (drag.kind === "draw") {
      const x_min = Math.round(Math.min(drag.startX, drag.curX) * 100) / 100;
      const y_min = Math.round(Math.min(drag.startY, drag.curY) * 100) / 100;
      const x_max = Math.round(Math.max(drag.startX, drag.curX) * 100) / 100;
      const y_max = Math.round(Math.max(drag.startY, drag.curY) * 100) / 100;
      setDrag({ kind: "none" });
      setDrawMode(false);
      if (x_max - x_min >= 4 && y_max - y_min >= 4) {
        const lbl = labelMap[String(activeClassId)] ?? labelEntries[0]?.name ?? "unknown";
        try {
          const created = await api.addAnnotation(runId, item.id, {
            label_id: activeClassId,
            label: lbl,
            box: { x_min, y_min, x_max, y_max },
          });
          setSelectedId(created.id);
          await reloadItem();
        } catch (err) {
          onError(err instanceof Error ? err.message : "Failed to add box");
        }
      }
      return;
    }

    if ((drag.kind === "move" || drag.kind === "resize") && draftBox) {
      const ann = item.annotations.find((a) => a.id === draftBox.annId);
      const box = {
        x_min: Math.round(draftBox.box.x_min * 100) / 100,
        y_min: Math.round(draftBox.box.y_min * 100) / 100,
        x_max: Math.round(draftBox.box.x_max * 100) / 100,
        y_max: Math.round(draftBox.box.y_max * 100) / 100,
      };
      setDrag({ kind: "none" });
      setDraftBox(null);
      if (ann?.current) {
        await commitPatch(ann, {
          label_id: ann.current.label_id,
          label: ann.current.label,
          box,
        });
      }
      return;
    }

    setDrag({ kind: "none" });
  };

  return (
    <div>
      <div
        style={{
          display: "flex",
          flexWrap: "wrap",
          gap: "0.5rem",
          alignItems: "center",
          marginBottom: "0.75rem",
        }}
      >
        <button
          type="button"
          className={drawMode ? "" : "secondary"}
          onClick={() => setDrawMode((d) => !d)}
        >
          {drawMode ? "Drawing (click-drag)" : "Draw Box (B)"}
        </button>
        <select
          value={activeClassId}
          onChange={(e) => handleClassChange(Number(e.target.value))}
          title="Class (keys 1-9)"
        >
          {labelEntries.map((c) => (
            <option key={c.id} value={c.id}>
              {c.id + 1}: {c.name}
            </option>
          ))}
        </select>
        <button
          type="button"
          className="secondary"
          disabled={!selectedId}
          onClick={handleDeleteSelected}
        >
          Delete Box (Del)
        </button>
        <button
          type="button"
          className={showOriginal ? "" : "secondary"}
          onClick={() => setShowOriginal((s) => !s)}
        >
          Original Overlay (O)
        </button>
        <label style={{ fontSize: "0.85rem", display: "flex", alignItems: "center", gap: "0.35rem" }}>
          Min conf: {Math.round(confFilter * 100)}%
          <input
            type="range"
            min={0}
            max={0.95}
            step={0.05}
            value={confFilter}
            onChange={(e) => setConfFilter(Number(e.target.value))}
          />
        </label>
        <button type="button" className="secondary" onClick={handleResetItem}>
          Reset Item (R)
        </button>
        <button type="button" onClick={handleMarkReviewedAndNext}>
          Mark Reviewed & Next (Enter)
        </button>
      </div>

      <div className="canvas-wrap">
        {item.file_url ? (
          <canvas
            ref={canvasRef}
            style={{ cursor: drawMode ? "crosshair" : "default" }}
            onMouseDown={onMouseDown}
            onMouseMove={onMouseMove}
            onMouseUp={onMouseUp}
          />
        ) : (
          <p>No image available.</p>
        )}
      </div>
    </div>
  );
}
