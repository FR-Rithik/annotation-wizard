"""Phase 1 unit tests for yolo_detection adapter, road_damage_best.onnx, and LocalStorageBackend."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import numpy as np
import pytest

from app.adapters.base import AnnotationKind, DataType, Item, ItemError
from app.adapters.yolo_detection import YoloDetectionAdapter
from app.core.contracts import BBoxPayload
from app.storage.local import LocalStorageBackend

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures"
ROAD_LABELS = {0: "D00", 1: "D10", 2: "D20", 3: "D40"}


def test_yolo_validate_and_smoke_test_real_onnx() -> None:
    onnx_path = FIXTURES_DIR / "road_damage_best.onnx"
    adapter = YoloDetectionAdapter()
    adapter.validate_artifact(onnx_path, ROAD_LABELS, {"input_size": 640})


def test_yolo_validate_and_ingest_sample_zip_and_infer() -> None:
    zip_path = FIXTURES_DIR / "sample_dataset.zip"
    onnx_path = FIXTURES_DIR / "road_damage_best.onnx"
    adapter = YoloDetectionAdapter()

    report = adapter.validate_upload(zip_path, {"max_images": 500})
    assert report.is_valid is True
    assert report.accepted_count > 0

    items = list(adapter.ingest(zip_path, {"max_images": 500}))
    assert len(items) == report.accepted_count
    first = items[0]
    assert first.content_bytes is not None
    assert first.thumbnail_bytes is not None
    assert first.metadata["width"] > 0
    assert first.metadata["height"] > 0

    session = adapter.load(onnx_path, ROAD_LABELS, {"input_size": 640})
    tmp_img = FIXTURES_DIR / "_tmp_test_img.jpg"
    try:
        tmp_img.write_bytes(first.content_bytes)
        item = Item(
            id="item-0",
            ordinal=0,
            data_type=DataType.IMAGE,
            file_path=tmp_img,
            metadata=first.metadata,
        )
        prep = adapter.preprocess(item, session)
        raw = adapter.infer(prep, session)
        candidates = adapter.postprocess(raw, item, session, {"conf_threshold": 0.25})
        for cand in candidates:
            assert cand.kind == AnnotationKind.BBOX
            parsed = BBoxPayload.model_validate(cand.payload)
            assert parsed.box.x_max <= first.metadata["width"]
            assert parsed.box.y_max <= first.metadata["height"]
    finally:
        if tmp_img.exists():
            tmp_img.unlink()


def test_yolo_rejects_nested_zip_and_corrupt_image(tmp_path: Path) -> None:
    bad_zip = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("nested.zip", b"PK\x03\x04fake")
        zf.writestr("broken.jpg", b"not-a-jpeg")

    adapter = YoloDetectionAdapter()
    report = adapter.validate_upload(bad_zip, {})
    assert report.is_valid is False
    assert report.accepted_count == 0
    assert report.rejected_count == 2

    corrupt_path = tmp_path / "corrupt.jpg"
    corrupt_path.write_bytes(b"corrupt")
    session = adapter.load(FIXTURES_DIR / "road_damage_best.onnx", ROAD_LABELS, {})
    with pytest.raises(ItemError):
        adapter.preprocess(
            Item(id="1", ordinal=0, data_type=DataType.IMAGE, file_path=corrupt_path), session
        )


def test_yolo_unletterbox_math(tmp_path: Path) -> None:
    # 800x400 image letterboxed into 640x640 -> scale=0.8, resized=640x320, pad_left=0, pad_top=160
    adapter = YoloDetectionAdapter()
    session = adapter.load(FIXTURES_DIR / "road_damage_best.onnx", ROAD_LABELS, {"input_size": 640})

    from PIL import Image

    img_path = tmp_path / "wide.png"
    buf = io.BytesIO()
    Image.new("RGB", (800, 400), (10, 20, 30)).save(buf, format="PNG")
    img_path.write_bytes(buf.getvalue())

    item = Item(id="w", ordinal=0, data_type=DataType.IMAGE, file_path=img_path)
    prep = adapter.preprocess(item, session)
    assert prep.scale == pytest.approx(0.8)
    assert prep.pad_left == 0
    assert prep.pad_top == 160

    # Synthetic NMS row in 640x640 input coords: [80, 240, 240, 400, 0.9, 2]
    # Expected original coords: x=(80-0)/0.8=100, y=(240-160)/0.8=100, x2=300, y2=300
    fake_output = np.array([[[80.0, 240.0, 240.0, 400.0, 0.9, 2.0]]], dtype=np.float32)
    cands = adapter.postprocess((fake_output, prep), item, session, {})
    assert len(cands) == 1
    assert cands[0].payload["label"] == "D20"
    assert cands[0].payload["box"] == {
        "x_min": pytest.approx(100.0),
        "y_min": pytest.approx(100.0),
        "x_max": pytest.approx(300.0),
        "y_max": pytest.approx(300.0),
    }


def test_local_storage_roundtrip(tmp_path: Path) -> None:
    storage = LocalStorageBackend(tmp_path)
    storage.put_bytes("datasets/abc/items/0.jpg", b"hello")
    assert storage.exists("datasets/abc/items/0.jpg")
    with storage.open_read("datasets/abc/items/0.jpg") as f:
        assert f.read() == b"hello"
    assert storage.delete_prefix("datasets/abc") == 1
    assert not storage.exists("datasets/abc/items/0.jpg")
