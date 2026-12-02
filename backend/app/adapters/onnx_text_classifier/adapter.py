"""ONNX single-label text classification adapter (SPEC.md §5.4)."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any, BinaryIO

import numpy as np
import onnxruntime as ort

from app.adapters.base import (
    AdapterError,
    AnnotationCandidate,
    AnnotationKind,
    DataType,
    ExportResult,
    ExportRunContext,
    Item,
    ItemError,
    ItemWithAnnotations,
    ModelSession,
    NewItem,
    TaskType,
    ValidationIssue,
    ValidationReport,
)

FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value: str) -> str:
    """Prefix spreadsheet formula triggers with an apostrophe (SPEC.md §10.3)."""
    if value and value[0] in FORMULA_PREFIXES:
        return "'" + value
    return value


def _detect_delimiter(sample: str) -> str:
    candidates = [",", ";", "\t"]
    counts = {d: sample.count(d) for d in candidates}
    best = max(counts, key=lambda k: counts[k])
    return best if counts[best] > 0 else ","


def _softmax(logits: np.ndarray) -> np.ndarray:
    x = logits.astype(np.float64)
    if x.ndim == 2:
        x = x[0]
    if x.ndim != 1 or x.size == 0:
        raise AdapterError(f"Unexpected classifier output shape: {logits.shape}")
    # If already valid probabilities summing to ~1, return as-is
    if np.all(x >= 0.0) and np.all(x <= 1.0) and abs(float(np.sum(x)) - 1.0) < 1e-3:
        return x
    shifted = x - np.max(x)
    exp_x = np.exp(shifted)
    return np.asarray(exp_x / np.sum(exp_x), dtype=np.float64)


def _read_utf8_text(upload: Path | BinaryIO) -> str:
    if isinstance(upload, Path):
        raw = upload.read_bytes()
    else:
        raw = upload.read()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV file must be valid UTF-8") from exc


class OnnxTextClassifierAdapter:
    """Adapter for single-label ONNX text classifiers."""

    adapter_key: str = "onnx_text_classifier"
    task_type: TaskType = TaskType.TEXT_CLASSIFICATION
    data_type: DataType = DataType.TEXT
    annotation_kind: AnnotationKind = AnnotationKind.LABEL
    export_formats: tuple[str, ...] = ("csv", "json")

    def config_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "max_length": {"type": "integer", "default": 256, "minimum": 8, "maximum": 4096},
                "input_names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "default": ["input"],
                },
                "low_confidence_threshold": {
                    "type": "number",
                    "default": 0.6,
                    "minimum": 0.0,
                    "maximum": 1.0,
                },
                "top_k": {"type": "integer", "default": 1, "minimum": 1, "maximum": 1},
            },
            "additionalProperties": False,
        }

    def validate_artifact(
        self,
        path: Path,
        label_map: dict[int, str],
        config: dict[str, Any],
    ) -> None:
        if not path.is_file() or path.suffix.lower() != ".onnx":
            raise AdapterError("Model artifact must be an existing .onnx file")
        if not label_map:
            raise AdapterError("label_map must not be empty")
        session = self.load(path, label_map, config)
        self.smoke_test(session)

    def smoke_test(self, session: ModelSession) -> None:
        item = Item(
            id="smoke",
            ordinal=0,
            data_type=DataType.TEXT,
            text_content="sample road condition report",
        )
        prep = self.preprocess(item, session)
        raw = self.infer(prep, session)
        self.postprocess(raw, item, session, {})

    def _parse_csv(
        self,
        upload: Path | BinaryIO,
        options: dict[str, Any],
        *,
        yield_items: bool,
    ) -> tuple[ValidationReport, list[NewItem]]:
        max_rows = int(options.get("max_rows", 5000))
        max_text_chars = int(options.get("max_text_chars", 5000))
        requested_col: str | None = options.get("text_column")

        try:
            text_data = _read_utf8_text(upload)
        except ValueError as exc:
            return (
                ValidationReport(
                    is_valid=False,
                    accepted_count=0,
                    rejected_count=1,
                    issues=[ValidationIssue(item_ref="<csv>", reason=str(exc))],
                ),
                [],
            )

        lines = text_data.splitlines()
        if not lines:
            return (
                ValidationReport(
                    is_valid=False,
                    accepted_count=0,
                    rejected_count=1,
                    issues=[ValidationIssue(item_ref="<csv>", reason="CSV file is empty")],
                ),
                [],
            )

        delimiter = _detect_delimiter("\n".join(lines[:10]))
        reader = csv.DictReader(io.StringIO(text_data), delimiter=delimiter)
        columns = list(reader.fieldnames or [])
        if not columns:
            return (
                ValidationReport(
                    is_valid=False,
                    accepted_count=0,
                    rejected_count=1,
                    issues=[ValidationIssue(item_ref="<csv>", reason="CSV has no header row")],
                ),
                [],
            )

        if requested_col and requested_col in columns:
            text_col = requested_col
        elif requested_col and requested_col not in columns:
            return (
                ValidationReport(
                    is_valid=False,
                    accepted_count=0,
                    rejected_count=1,
                    detected_columns=columns,
                    detected_delimiter=delimiter,
                    issues=[
                        ValidationIssue(
                            item_ref="<csv>",
                            reason=f"Selected text column '{requested_col}' not found in CSV",
                        )
                    ],
                ),
                [],
            )
        elif "text" in columns:
            text_col = "text"
        else:
            text_col = columns[0]

        issues: list[ValidationIssue] = []
        items: list[NewItem] = []
        accepted = 0
        rejected = 0

        for row_idx, row in enumerate(reader, start=1):
            if row_idx > max_rows:
                rejected += 1
                issues.append(
                    ValidationIssue(
                        item_ref=f"row:{row_idx}",
                        reason=f"Exceeds maximum of {max_rows} rows",
                    )
                )
                break

            raw_val = (row.get(text_col) or "").strip()
            if not raw_val:
                rejected += 1
                issues.append(
                    ValidationIssue(
                        item_ref=f"row:{row_idx}",
                        reason="Empty text cell skipped",
                        severity="warning",
                    )
                )
                continue

            if len(raw_val) > max_text_chars:
                rejected += 1
                issues.append(
                    ValidationIssue(
                        item_ref=f"row:{row_idx}",
                        reason=f"Text exceeds {max_text_chars} characters",
                    )
                )
                continue

            ordinal = accepted
            accepted += 1
            if yield_items:
                clean_cols = {k: (v or "") for k, v in row.items() if k is not None}
                items.append(
                    NewItem(
                        ordinal=ordinal,
                        data_type=DataType.TEXT,
                        source_name=f"row_{row_idx}",
                        sha256=hashlib.sha256(raw_val.encode("utf-8")).hexdigest(),
                        text_content=raw_val,
                        metadata={
                            "row_index": row_idx,
                            "text_column": text_col,
                            "columns": clean_cols,
                        },
                    )
                )

        report = ValidationReport(
            is_valid=accepted > 0,
            accepted_count=accepted,
            rejected_count=rejected,
            issues=issues,
            detected_columns=columns,
            detected_delimiter=delimiter,
            summary={"text_column": text_col},
        )
        return report, items

    def validate_upload(
        self,
        upload: Path | BinaryIO,
        options: dict[str, Any],
    ) -> ValidationReport:
        report, _ = self._parse_csv(upload, options, yield_items=False)
        return report

    def ingest(
        self,
        upload: Path | BinaryIO,
        options: dict[str, Any],
    ) -> Iterable[NewItem]:
        report, items = self._parse_csv(upload, options, yield_items=True)
        if not report.is_valid:
            return []
        return items

    def load(
        self,
        artifact_path: Path,
        label_map: dict[int, str],
        config: dict[str, Any],
    ) -> ModelSession:
        try:
            sess_options = ort.SessionOptions()
            sess_options.intra_op_num_threads = 1
            sess_options.inter_op_num_threads = 1
            sess_options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            onnx_session = ort.InferenceSession(
                str(artifact_path),
                sess_options=sess_options,
                providers=["CPUExecutionProvider"],
            )
        except Exception as exc:
            raise AdapterError(f"Failed to load ONNX text artifact: {exc}") from exc

        inputs = onnx_session.get_inputs()
        if not inputs:
            raise AdapterError("ONNX text model has no inputs")

        tokenizer_data: dict[str, Any] | None = None
        tok_path = artifact_path.parent / "tokenizer.json"
        if tok_path.is_file():
            try:
                tokenizer_data = json.loads(tok_path.read_text(encoding="utf-8"))
            except Exception as exc:
                raise AdapterError(f"Failed to parse tokenizer.json: {exc}") from exc

        norm_labels = {int(k): str(v) for k, v in label_map.items()}
        return ModelSession(
            onnx_session=onnx_session,
            label_map=norm_labels,
            config=dict(config),
            tokenizer=tokenizer_data,
            extra={
                "inputs": [(inp.name, inp.type) for inp in inputs],
                "output_names": [o.name for o in onnx_session.get_outputs()],
            },
        )

    def preprocess(self, item: Item, session: ModelSession) -> dict[str, np.ndarray]:
        text = " ".join((item.text_content or "").split())
        if not text:
            raise ItemError("Item has empty text content")

        max_length = int(session.config.get("max_length", 256))
        tokens = text.split(" ")[:max_length]
        truncated = " ".join(tokens)

        model_inputs: list[tuple[str, str]] = session.extra["inputs"]
        first_name, first_type = model_inputs[0]

        if "string" in first_type.lower():
            return {first_name: np.array([[truncated]], dtype=object)}

        # Fallback simple token-id encoding if a vocab dict is in tokenizer.json
        vocab: dict[str, int] = (
            (session.tokenizer or {}).get("model", {}).get("vocab", {})
            if isinstance(session.tokenizer, dict)
            else {}
        )
        unk_id = vocab.get("[UNK]", vocab.get("<unk>", 1))
        ids = [vocab.get(tok.lower(), unk_id) for tok in tokens] or [unk_id]
        feed: dict[str, np.ndarray] = {
            first_name: np.array([ids], dtype=np.int64),
        }
        for name, _dtype in model_inputs[1:]:
            if "mask" in name.lower():
                feed[name] = np.ones((1, len(ids)), dtype=np.int64)
            else:
                feed[name] = np.zeros((1, len(ids)), dtype=np.int64)
        return feed

    def infer(self, batch: Any, session: ModelSession) -> np.ndarray:
        if not isinstance(batch, dict):
            raise AdapterError("Invalid batch type for OnnxTextClassifierAdapter.infer")
        output_names: list[str] = session.extra["output_names"]
        outputs = session.onnx_session.run(output_names, batch)
        if not outputs:
            raise AdapterError("ONNX text model returned no outputs")
        # If multiple outputs (e.g. sklearn-onnx [label, probabilities]), prefer last float array
        for out in reversed(outputs):
            arr = np.asarray(out)
            if np.issubdtype(arr.dtype, np.floating):
                return arr
        return np.asarray(outputs[0])

    def postprocess(
        self,
        raw: Any,
        item: Item,
        session: ModelSession,
        params: dict[str, Any],
    ) -> list[AnnotationCandidate]:
        _ = (item, params)
        probs = _softmax(np.asarray(raw))
        if len(probs) != len(session.label_map):
            raise AdapterError(
                f"Model output class count ({len(probs)}) does not match "
                f"label_map size ({len(session.label_map)})"
            )

        top_id = int(np.argmax(probs))
        label_name = session.label_map.get(top_id)
        if label_name is None:
            raise AdapterError(f"Unknown predicted class_id {top_id}")

        scores_dict = {
            session.label_map[idx]: round(float(probs[idx]), 5) for idx in sorted(session.label_map)
        }
        top_score = round(float(probs[top_id]), 5)
        return [
            AnnotationCandidate(
                kind=AnnotationKind.LABEL,
                confidence=top_score,
                payload={
                    "label_id": top_id,
                    "label": label_name,
                    "score": top_score,
                    "scores": scores_dict,
                },
            )
        ]

    def export(
        self,
        fmt: str,
        run: ExportRunContext,
        items: Iterable[ItemWithAnnotations],
        out_dir: Path,
    ) -> ExportResult:
        if fmt not in self.export_formats:
            raise AdapterError(f"Unsupported text export format: {fmt}")

        out_dir.mkdir(parents=True, exist_ok=True)
        items_list = list(items)
        written: list[Path] = []

        if fmt == "csv":
            extra_cols: list[str] = []
            seen_cols: set[str] = set()
            for it in items_list:
                cols = it.metadata.get("columns")
                if isinstance(cols, dict):
                    for k in cols:
                        if k not in seen_cols:
                            seen_cols.add(k)
                            extra_cols.append(k)

            added_cols = [
                "predicted_label",
                "final_label",
                "confidence",
                "review_status",
                "changed",
            ]
            csv_path = out_dir / "annotations.csv"
            with csv_path.open("w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow([*extra_cols, *added_cols])
                for it in items_list:
                    raw_cols = it.metadata.get("columns")
                    col_map = raw_cols if isinstance(raw_cols, dict) else {}
                    active = next(
                        (a for a in it.annotations if a.status != "deleted" and a.kind == "label"),
                        None,
                    )
                    predicted = (
                        str(active.original.get("label", "")) if active and active.original else ""
                    )
                    final = (
                        str(active.current.get("label", ""))
                        if active and active.current
                        else predicted
                    )
                    conf = (
                        f"{active.confidence:.5f}"
                        if active and active.confidence is not None
                        else ""
                    )
                    changed = "true" if (active and active.status == "edited") else "false"
                    row_vals = [sanitize_csv_cell(str(col_map.get(c, ""))) for c in extra_cols]
                    row_vals.extend(
                        [
                            sanitize_csv_cell(predicted),
                            sanitize_csv_cell(final),
                            conf,
                            it.review_status,
                            changed,
                        ]
                    )
                    writer.writerow(row_vals)
            written.append(csv_path)

        elif fmt == "json":
            json_items = [
                {
                    "ordinal": it.ordinal,
                    "source_name": it.source_name,
                    "review_status": it.review_status,
                    "text_content": it.text_content,
                    "metadata": it.metadata,
                    "annotations": [
                        {
                            "kind": ann.kind,
                            "status": ann.status,
                            "original": ann.original,
                            "current": ann.current,
                            "confidence": ann.confidence,
                        }
                        for ann in it.annotations
                    ],
                }
                for it in items_list
            ]
            json_path = out_dir / "annotations.json"
            json_path.write_text(json.dumps({"items": json_items}, indent=2), encoding="utf-8")
            written.append(json_path)

        return ExportResult(files_written=written, item_count=len(items_list))
