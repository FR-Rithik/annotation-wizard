"""Unit tests for the opaque id cursors used by audit and run-event feeds."""

from __future__ import annotations

import pytest

from app.core.errors import AppError
from app.core.pagination import decode_id_cursor, encode_id_cursor


def test_id_cursor_roundtrip() -> None:
    cursor = encode_id_cursor(123456)

    assert cursor != "123456"
    assert decode_id_cursor(cursor) == 123456
    assert decode_id_cursor(None) is None


@pytest.mark.parametrize("cursor", ["", "!", "MA", "-MQ", "0", "-1", "1.5"])
def test_invalid_id_cursor_is_rejected(cursor: str) -> None:
    with pytest.raises(AppError) as exc_info:
        decode_id_cursor(cursor)

    assert exc_info.value.code == "invalid_cursor"
    assert exc_info.value.status_code == 400
