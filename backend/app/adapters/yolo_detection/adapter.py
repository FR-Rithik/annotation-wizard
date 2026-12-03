"""YOLO image object detection adapter (SPEC.md §5.3 & ported from road-damage-api-main)."""

from __future__ import annotations

import hashlib
import io
import json
import posixpath
import shutil
import stat
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

import numpy as np
import onnxruntime as ort
from PIL import Image, ImageOps, UnidentifiedImageError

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

ALLOWED_IMAGE_FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
NESTED_ARCHIVE_EXTS = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar"}


@dataclass(slots=True)
class YoloPreprocessed:
    tensor: np.ndarray
    scale: float
    pad_left: int
    pad_top: int
    orig_width: int
    orig_height: int


def _sanitize_member_name(raw_name: str) -> str:
    """Flatten directory separators and strip unsafe characters."""
    base = posixpath.basename(raw_name.replace("\\", "/"))
    cleaned = "".join(c if (c.isalnum() or c in "._-") else "_" for c in base).strip("._")
    return cleaned or "image"


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = info.external_attr >> 16
    return stat.S_ISLNK(mode)


def _decode_image_bytes(
    raw_bytes: bytes,
    *,
    max_image_bytes: int,
    max_image_pixels: int,
) -> tuple[Image.Image, str, int, int]:
    if len(raw_bytes) > max_image_bytes:
        raise ValueError(f"Image exceeds max size ({len(raw_bytes)} > {max_image_bytes} bytes)")
    previous_limit = Image.MAX_IMAGE_PIXELS
    Image.MAX_IMAGE_PIXELS = max_image_pixels
    try:
        with Image.open(io.BytesIO(raw_bytes)) as opened:
            fmt = opened.format or ""
            if fmt not in ALLOWED_IMAGE_FORMATS:
                raise ValueError(f"Unsupported image format: {fmt or 'unknown'}")
            width, height = opened.size
            if width <= 0 or height <= 0:
                raise ValueError("Image has invalid dimensions")
            if width * height > max_image_pixels:
                raise ValueError(
                    f"Image pixels ({width * height}) exceed limit ({max_image_pixels})"
                )
            opened.load()
            transposed = ImageOps.exif_transpose(opened)
            rgb = transposed.convert("RGB")
            return rgb, ALLOWED_IMAGE_FORMATS[fmt], rgb.width, rgb.height
    except Image.DecompressionBombError as exc:
        raise ValueError("Image dimensions exceed decompression limit") from exc
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("File is not a valid image") from exc
    finally:
        Image.MAX_IMAGE_PIXELS = previous_limit


def _make_thumbnail(image: Image.Image, max_dim: int = 320) -> bytes:
    thumb = image.copy()
    thumb.thumbnail((max_dim, max_dim), Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    thumb.save(buf, format="WEBP", quality=80)
    return buf.getvalue()


def _nms(boxes: np.ndarray, scores: np.ndarray, iou_threshold: float) -> list[int]:
    if len(boxes) == 0:
        return []
    x1, y1, x2, y2 = boxes.T
    areas = np.maximum(0.0, x2 - x1) * np.maximum(0.0, y2 - y1)
    order = np.argsort(scores)[::-1]
    kept: list[int] = []
    while order.size:
        current = int(order[0])
        kept.append(current)
        if order.size == 1:
            break
        rest = order[1:]
        xx1 = np.maximum(x1[current], x1[rest])
        yy1 = np.maximum(y1[current], y1[rest])
        xx2 = np.minimum(x2[current], x2[rest])
        yy2 = np.minimum(y2[current], y2[rest])
        inter = np.maximum(0.0, xx2 - xx1) * np.maximum(0.0, yy2 - yy1)
        union = areas[current] + areas[rest] - inter
        iou = np.divide(inter, union, out=np.zeros_like(inter), where=union > 0)
        order = rest[iou <= iou_threshold]
    return kept


def _decode_yolo_output(
    output: np.ndarray,
    *,
    num_classes: int,
    conf_threshold: float,
    output_layout: str,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, bool]:
    prediction = np.asarray(output)
    if prediction.ndim == 3:
        if prediction.shape[0] != 1:
            raise AdapterError(f"Expected batch size 1, got {prediction.shape}")
        prediction = prediction[0]
    if prediction.ndim != 2:
        raise AdapterError(f"Unexpected ONNX output shape: {prediction.shape}")
    prediction = prediction.astype(np.float32, copy=False)
    if not np.isfinite(prediction).all():
        raise AdapterError("ONNX output contains NaN or infinite values")

    use_nms_rows = output_layout == "nms_xyxy_conf_cls" or (
        output_layout == "auto" and prediction.shape[1] == 6
    )
    if use_nms_rows:
        if prediction.shape[1] != 6:
            raise AdapterError(f"Expected Nx6 output for nms_xyxy_conf_cls, got {prediction.shape}")
        boxes = prediction[:, :4]
        scores = prediction[:, 4]
        raw_class_ids = prediction[:, 5]
        rounded_ids = np.rint(raw_class_ids)
        valid = (
            (scores >= conf_threshold)
            & (np.abs(raw_class_ids - rounded_ids) < 1e-3)
            & (rounded_ids >= 0)
            & (rounded_ids < num_classes)
            & (boxes[:, 2] > boxes[:, 0])
            & (boxes[:, 3] > boxes[:, 1])
        )
        return boxes[valid], scores[valid], rounded_ids[valid].astype(np.int64), True

    feature_count = 4 + num_classes
    if prediction.shape[0] == feature_count:
        prediction = prediction.T
    elif prediction.shape[1] != feature_count:
        raise AdapterError(
            f"Unsupported ONNX output shape {prediction.shape}; expected Nx6 or {feature_count} "
            f"features."
        )

    boxes_xywh = prediction[:, :4]
    class_scores = prediction[:, 4:]
    class_ids = np.argmax(class_scores, axis=1)
    scores = class_scores[np.arange(len(class_scores)), class_ids]
    valid = scores >= conf_threshold
    boxes_xywh = boxes_xywh[valid]
    scores = scores[valid]
    class_ids = class_ids[valid]
    boxes = np.empty_like(boxes_xywh, dtype=np.float32)
    boxes[:, 0] = boxes_xywh[:, 0] - boxes_xywh[:, 2] / 2
    boxes[:, 1] = boxes_xywh[:, 1] - boxes_xywh[:, 3] / 2
    boxes[:, 2] = boxes_xywh[:, 0] + boxes_xywh[:, 2] / 2
    boxes[:, 3] = boxes_xywh[:, 1] + boxes_xywh[:, 3] / 2
    return boxes, scores, class_ids.astype(np.int64), False


class YoloDetectionAdapter:
    """Adapter for YOLO-style ONNX object detectors."""

    adapter_key: str = "yolo_detection"
    task_type: TaskType = TaskType.IMAGE_DETECTION
    data_type: DataType = DataType.IMAGE
    annotation_kind: AnnotationKind = AnnotationKind.BBOX
    export_formats: tuple[str, ...] = ("yolo", "coco", "json")

    def config_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "input_size": {"type": "integer", "default": 640, "minimum": 64, "maximum": 2048},
                "conf_threshold": {
                    "type": "number",
                    "default": 0.25,
                    "minimum": 0.0,
                    "maximum": 1.0,
                },
                "iou_threshold": {
                    "type": "number",
                    "default": 0.45,
                    "minimum": 0.0,
                    "maximum": 1.0,
                },
                "max_detections": {
                    "type": "integer",
                    "default": 300,
                    "minimum": 1,
                    "maximum": 1000,
                },
                "pad_value": {"type": "integer", "default": 114, "minimum": 0, "maximum": 255},
                "output_layout": {
                    "type": "string",
                    "enum": ["auto", "nms_xyxy_conf_cls", "raw_yolov8"],
                    "default": "auto",
                },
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
        input_size = int(session.config.get("input_size", 640))
        blank = Image.new("RGB", (input_size, input_size), (114, 114, 114))
        item = Item(id="smoke", ordinal=0, data_type=DataType.IMAGE)
        tensor = self._preprocess_pil(blank, input_size, int(session.config.get("pad_value", 114)))
        raw = self.infer(tensor, session)
        self.postprocess(raw, item, session, {})

    def _scan_zip(
        self,
        upload: Path | BinaryIO,
        options: dict[str, Any],
        *,
        yield_items: bool,
    ) -> tuple[ValidationReport, list[NewItem]]:
        max_images = int(options.get("max_images", 500))
        max_members = int(options.get("max_zip_members", 1000))
        max_upload_bytes = int(options.get("max_upload_mb", 100)) * 1024 * 1024
        max_image_bytes = int(options.get("max_image_mb", 10)) * 1024 * 1024
        max_image_pixels = int(options.get("max_image_pixels", 40_000_000))
        max_ratio = float(options.get("max_zip_ratio", 20.0))

        issues: list[ValidationIssue] = []
        items: list[NewItem] = []
        total_uncompressed = 0
        accepted = 0
        rejected = 0

        try:
            zf = zipfile.ZipFile(upload, "r")
        except (zipfile.BadZipFile, OSError) as exc:
            report = ValidationReport(
                is_valid=False,
                accepted_count=0,
                rejected_count=1,
                issues=[ValidationIssue(item_ref="<archive>", reason=f"Invalid ZIP file: {exc}")],
            )
            return report, []

        with zf:
            members = zf.infolist()
            if len(members) > max_members:
                return (
                    ValidationReport(
                        is_valid=False,
                        accepted_count=0,
                        rejected_count=len(members),
                        issues=[
                            ValidationIssue(
                                item_ref="<archive>",
                                reason=f"Archive exceeds the {max_members} member limit",
                            )
                        ],
                    ),
                    [],
                )
            for info in members:
                if info.is_dir():
                    continue
                if info.filename.startswith("__MACOSX/"):
                    continue
                if _is_symlink(info):
                    rejected += 1
                    issues.append(
                        ValidationIssue(
                            item_ref=info.filename, reason="Symbolic links are rejected"
                        )
                    )
                    continue
                ext = Path(info.filename).suffix.lower()
                if ext in NESTED_ARCHIVE_EXTS:
                    rejected += 1
                    issues.append(
                        ValidationIssue(
                            item_ref=info.filename, reason="Nested archives are rejected"
                        )
                    )
                    continue
                if info.file_size > max_image_bytes:
                    rejected += 1
                    issues.append(
                        ValidationIssue(
                            item_ref=info.filename,
                            reason=f"File exceeds {max_image_bytes // (1024 * 1024)} MB limit",
                        )
                    )
                    continue
                if info.compress_size > 0 and (info.file_size / info.compress_size) > max_ratio:
                    rejected += 1
                    issues.append(
                        ValidationIssue(
                            item_ref=info.filename, reason="Compression ratio exceeds limit"
                        )
                    )
                    continue

                total_uncompressed += info.file_size
                if total_uncompressed > max_upload_bytes:
                    issues.append(
                        ValidationIssue(
                            item_ref=info.filename,
                            reason="Total uncompressed size exceeds upload limit",
                        )
                    )
                    return (
                        ValidationReport(
                            is_valid=False,
                            accepted_count=0,
                            rejected_count=rejected + 1,
                            issues=issues,
                        ),
                        [],
                    )

                if accepted >= max_images:
                    rejected += 1
                    issues.append(
                        ValidationIssue(
                            item_ref=info.filename,
                            reason=f"Exceeds maximum of {max_images} images",
                        )
                    )
                    continue

                with zf.open(info, "r") as member:
                    raw_bytes = member.read(max_image_bytes + 1)
                try:
                    rgb, norm_ext, width, height = _decode_image_bytes(
                        raw_bytes,
                        max_image_bytes=max_image_bytes,
                        max_image_pixels=max_image_pixels,
                    )
                except ValueError as exc:
                    rejected += 1
                    issues.append(ValidationIssue(item_ref=info.filename, reason=str(exc)))
                    continue

                ordinal = accepted
                accepted += 1
                if yield_items:
                    thumb_bytes = _make_thumbnail(rgb)
                    items.append(
                        NewItem(
                            ordinal=ordinal,
                            data_type=DataType.IMAGE,
                            source_name=_sanitize_member_name(info.filename),
                            sha256=hashlib.sha256(raw_bytes).hexdigest(),
                            content_bytes=raw_bytes,
                            content_ext=norm_ext,
                            thumbnail_bytes=thumb_bytes,
                            metadata={
                                "original_filename": _sanitize_member_name(info.filename),
                                "width": width,
                                "height": height,
                            },
                        )
                    )

        report = ValidationReport(
            is_valid=accepted > 0,
            accepted_count=accepted,
            rejected_count=rejected,
            issues=issues,
        )
        return report, items

    def validate_upload(
        self,
        upload: Path | BinaryIO,
        options: dict[str, Any],
    ) -> ValidationReport:
        report, _ = self._scan_zip(upload, options, yield_items=False)
        return report

    def ingest(
        self,
        upload: Path | BinaryIO,
        options: dict[str, Any],
    ) -> Iterable[NewItem]:
        report, items = self._scan_zip(upload, options, yield_items=True)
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
            raise AdapterError(f"Failed to load ONNX artifact: {exc}") from exc

        inputs = onnx_session.get_inputs()
        if len(inputs) != 1:
            raise AdapterError(f"Expected 1 ONNX input, found {len(inputs)}")
        norm_labels = {int(k): str(v) for k, v in label_map.items()}
        return ModelSession(
            onnx_session=onnx_session,
            label_map=norm_labels,
            config=dict(config),
            extra={
                "input_name": inputs[0].name,
                "output_names": [o.name for o in onnx_session.get_outputs()],
            },
        )

    def _preprocess_pil(
        self,
        image: Image.Image,
        input_size: int,
        pad_value: int,
    ) -> YoloPreprocessed:
        orig_width, orig_height = image.size
        if orig_width <= 0 or orig_height <= 0:
            raise ItemError("Image has invalid dimensions")
        scale = min(input_size / orig_width, input_size / orig_height)
        resized_w = max(1, int(round(orig_width * scale)))
        resized_h = max(1, int(round(orig_height * scale)))
        resized = image.resize((resized_w, resized_h), Image.Resampling.BILINEAR)
        pad_left = (input_size - resized_w) // 2
        pad_top = (input_size - resized_h) // 2
        canvas = Image.new("RGB", (input_size, input_size), (pad_value, pad_value, pad_value))
        canvas.paste(resized, (pad_left, pad_top))
        array = np.asarray(canvas, dtype=np.float32) / 255.0
        tensor = np.ascontiguousarray(np.transpose(array, (2, 0, 1))[None, ...])
        return YoloPreprocessed(
            tensor=tensor,
            scale=scale,
            pad_left=pad_left,
            pad_top=pad_top,
            orig_width=orig_width,
            orig_height=orig_height,
        )

    def preprocess(self, item: Item, session: ModelSession) -> YoloPreprocessed:
        if item.file_path is None or not item.file_path.is_file():
            raise ItemError("Image file is missing")
        try:
            with Image.open(item.file_path) as opened:
                opened.load()
                rgb = ImageOps.exif_transpose(opened).convert("RGB")
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise ItemError(f"Failed to decode image: {exc}") from exc

        input_size = int(session.config.get("input_size", 640))
        pad_value = int(session.config.get("pad_value", 114))
        return self._preprocess_pil(rgb, input_size, pad_value)

    def infer(self, batch: Any, session: ModelSession) -> tuple[np.ndarray, YoloPreprocessed]:
        if not isinstance(batch, YoloPreprocessed):
            raise AdapterError("Invalid batch type for YoloDetectionAdapter.infer")
        input_name: str = session.extra["input_name"]
        output_names: list[str] = session.extra["output_names"]
        outputs = session.onnx_session.run(output_names, {input_name: batch.tensor})
        if not outputs:
            raise AdapterError("ONNX model returned no outputs")
        return np.asarray(outputs[0]), batch

    def postprocess(
        self,
        raw: Any,
        item: Item,
        session: ModelSession,
        params: dict[str, Any],
    ) -> list[AnnotationCandidate]:
        output_array, prep = raw
        conf_threshold = float(
            params.get("conf_threshold", session.config.get("conf_threshold", 0.25))
        )
        iou_threshold = float(
            params.get("iou_threshold", session.config.get("iou_threshold", 0.45))
        )
        max_detections = int(session.config.get("max_detections", 300))
        output_layout = str(session.config.get("output_layout", "auto"))

        boxes, scores, class_ids, has_nms = _decode_yolo_output(
            output_array,
            num_classes=len(session.label_map),
            conf_threshold=conf_threshold,
            output_layout=output_layout,
        )
        if len(boxes) == 0:
            return []

        if not has_nms:
            keep: list[int] = []
            for cid in np.unique(class_ids):
                idx = np.flatnonzero(class_ids == cid)
                keep.extend(idx[_nms(boxes[idx], scores[idx], iou_threshold)].tolist())
            keep.sort(key=lambda i: float(scores[i]), reverse=True)
            boxes, scores, class_ids = boxes[keep], scores[keep], class_ids[keep]

        if len(boxes) > max_detections:
            boxes = boxes[:max_detections]
            scores = scores[:max_detections]
            class_ids = class_ids[:max_detections]

        candidates: list[AnnotationCandidate] = []
        for box, score_val, cid_val in zip(boxes, scores, class_ids, strict=True):
            x1, y1, x2, y2 = box.astype(np.float32)
            ox1 = float(np.clip((x1 - prep.pad_left) / prep.scale, 0.0, prep.orig_width))
            oy1 = float(np.clip((y1 - prep.pad_top) / prep.scale, 0.0, prep.orig_height))
            ox2 = float(np.clip((x2 - prep.pad_left) / prep.scale, 0.0, prep.orig_width))
            oy2 = float(np.clip((y2 - prep.pad_top) / prep.scale, 0.0, prep.orig_height))
            if ox2 <= ox1 or oy2 <= oy1:
                continue
            cid = int(cid_val)
            label_name = session.label_map.get(cid)
            if label_name is None:
                raise AdapterError(f"Model predicted unknown class_id {cid}")
            score_float = round(float(score_val), 5)
            candidates.append(
                AnnotationCandidate(
                    kind=AnnotationKind.BBOX,
                    confidence=score_float,
                    payload={
                        "label_id": cid,
                        "label": label_name,
                        "box": {
                            "x_min": round(ox1, 2),
                            "y_min": round(oy1, 2),
                            "x_max": round(ox2, 2),
                            "y_max": round(oy2, 2),
                        },
                        "score": score_float,
                    },
                )
            )
        return candidates

    def export(
        self,
        fmt: str,
        run: ExportRunContext,
        items: Iterable[ItemWithAnnotations],
        out_dir: Path,
    ) -> ExportResult:
        if fmt not in self.export_formats:
            raise AdapterError(f"Unsupported image export format: {fmt}")

        out_dir.mkdir(parents=True, exist_ok=True)
        items_list = list(items)
        written: list[Path] = []
        sorted_labels = sorted(run.label_map.items(), key=lambda kv: kv[0])

        images_dir = out_dir / "images"
        if run.include_files:
            images_dir.mkdir(parents=True, exist_ok=True)

        def _item_stem(it: ItemWithAnnotations) -> str:
            base = Path(it.source_name).stem or f"item_{it.ordinal}"
            return f"{it.ordinal:05d}_{base}"

        if fmt == "yolo":
            labels_dir = out_dir / "labels"
            labels_dir.mkdir(parents=True, exist_ok=True)
            for it in items_list:
                stem = _item_stem(it)
                img_w = float(it.metadata.get("width") or 0)
                img_h = float(it.metadata.get("height") or 0)
                lines: list[str] = []
                for ann in it.annotations:
                    if ann.status == "deleted" or ann.current is None or ann.kind != "bbox":
                        continue
                    if img_w <= 0 or img_h <= 0:
                        continue
                    box = ann.current["box"]
                    cx = ((float(box["x_min"]) + float(box["x_max"])) / 2.0) / img_w
                    cy = ((float(box["y_min"]) + float(box["y_max"])) / 2.0) / img_h
                    bw = (float(box["x_max"]) - float(box["x_min"])) / img_w
                    bh = (float(box["y_max"]) - float(box["y_min"])) / img_h
                    cx = min(max(cx, 0.0), 1.0)
                    cy = min(max(cy, 0.0), 1.0)
                    bw = min(max(bw, 0.0), 1.0)
                    bh = min(max(bh, 0.0), 1.0)
                    cid = int(ann.current["label_id"])
                    lines.append(f"{cid} {cx:.6f} {cy:.6f} {bw:.6f} {bh:.6f}")

                lbl_path = labels_dir / f"{stem}.txt"
                lbl_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
                written.append(lbl_path)

                if run.include_files and it.file_path and it.file_path.is_file():
                    dest_img = images_dir / f"{stem}{it.file_path.suffix}"
                    shutil.copy2(it.file_path, dest_img)
                    written.append(dest_img)

            yaml_lines = [
                "path: .",
                "train: images" if run.include_files else "train: .",
                "val: images" if run.include_files else "val: .",
                f"nc: {len(sorted_labels)}",
                "names:",
            ]
            for cid, name in sorted_labels:
                yaml_lines.append(f"  {cid}: {name}")
            yaml_path = out_dir / "data.yaml"
            yaml_path.write_text("\n".join(yaml_lines) + "\n", encoding="utf-8")
            written.append(yaml_path)

        elif fmt == "coco":
            coco_images: list[dict[str, Any]] = []
            coco_annotations: list[dict[str, Any]] = []
            coco_categories = [
                {"id": cid + 1, "name": name, "supercategory": "object"}
                for cid, name in sorted_labels
            ]
            ann_id = 1
            for idx, it in enumerate(items_list, start=1):
                stem = _item_stem(it)
                ext = it.file_path.suffix if it.file_path else ".jpg"
                file_name = f"images/{stem}{ext}" if run.include_files else f"{stem}{ext}"
                coco_images.append(
                    {
                        "id": idx,
                        "file_name": file_name,
                        "width": int(it.metadata.get("width") or 0),
                        "height": int(it.metadata.get("height") or 0),
                    }
                )
                if run.include_files and it.file_path and it.file_path.is_file():
                    dest_img = images_dir / f"{stem}{ext}"
                    shutil.copy2(it.file_path, dest_img)
                    written.append(dest_img)

                for ann in it.annotations:
                    if ann.status == "deleted" or ann.current is None or ann.kind != "bbox":
                        continue
                    box = ann.current["box"]
                    x = float(box["x_min"])
                    y = float(box["y_min"])
                    w = float(box["x_max"]) - x
                    h = float(box["y_max"]) - y
                    coco_annotations.append(
                        {
                            "id": ann_id,
                            "image_id": idx,
                            "category_id": int(ann.current["label_id"]) + 1,
                            "bbox": [round(x, 2), round(y, 2), round(w, 2), round(h, 2)],
                            "area": round(w * h, 2),
                            "iscrowd": 0,
                        }
                    )
                    ann_id += 1

            coco_path = out_dir / "annotations.json"
            coco_path.write_text(
                json.dumps(
                    {
                        "images": coco_images,
                        "annotations": coco_annotations,
                        "categories": coco_categories,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            written.append(coco_path)

        elif fmt == "json":
            json_items: list[dict[str, Any]] = []
            for it in items_list:
                stem = _item_stem(it)
                if run.include_files and it.file_path and it.file_path.is_file():
                    dest_img = images_dir / f"{stem}{it.file_path.suffix}"
                    shutil.copy2(it.file_path, dest_img)
                    written.append(dest_img)
                json_items.append(
                    {
                        "ordinal": it.ordinal,
                        "source_name": it.source_name,
                        "review_status": it.review_status,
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
                )
            json_path = out_dir / "annotations.json"
            json_path.write_text(json.dumps({"items": json_items}, indent=2), encoding="utf-8")
            written.append(json_path)

        return ExportResult(files_written=written, item_count=len(items_list))
