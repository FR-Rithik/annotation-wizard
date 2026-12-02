import { useEffect, useRef } from "react";
import type { RunItem } from "../api/client";

const PALETTE = ["#38bdf8", "#facc15", "#4ade80", "#fb7185", "#c084fc"];

interface Props {
  item: RunItem;
}

export function PredictionViewer({ item }: Props) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !item.file_url) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const img = new Image();
    img.crossOrigin = "use-credentials";
    img.onload = () => {
      canvas.width = img.naturalWidth;
      canvas.height = img.naturalHeight;
      ctx.drawImage(img, 0, 0);

      const lineW = Math.max(2, Math.round(img.naturalWidth / 320));
      const fontSize = Math.max(14, Math.round(img.naturalWidth / 45));
      ctx.font = `600 ${fontSize}px Inter, system-ui, sans-serif`;

      for (const ann of item.annotations) {
        const val = ann.current ?? ann.original;
        if (!val || ann.kind !== "bbox") continue;
        const { x_min, y_min, x_max, y_max } = val.box;
        const color = PALETTE[val.label_id % PALETTE.length];

        ctx.strokeStyle = color;
        ctx.lineWidth = lineW;
        ctx.strokeRect(x_min, y_min, x_max - x_min, y_max - y_min);

        const text =
          ann.confidence != null
            ? `${val.label} (${Math.round(ann.confidence * 100)}%)`
            : val.label;
        const metrics = ctx.measureText(text);
        const pad = 4;
        const boxH = fontSize + pad * 2;
        const labelY = Math.max(0, y_min - boxH);

        ctx.fillStyle = color;
        ctx.fillRect(x_min, labelY, metrics.width + pad * 2, boxH);
        ctx.fillStyle = "#0f172a";
        ctx.fillText(text, x_min + pad, labelY + fontSize);
      }
    };
    img.src = item.file_url;
  }, [item]);

  return (
    <div className="canvas-wrap">
      {item.file_url ? (
        <canvas ref={canvasRef} />
      ) : (
        <p>No image preview available for this item.</p>
      )}
    </div>
  );
}
