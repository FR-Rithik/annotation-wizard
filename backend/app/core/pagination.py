"""Opaque, stable cursors for append-only tables ordered by numeric ids."""

from __future__ import annotations

import base64
import binascii

from fastapi import status

from app.core.errors import AppError


def encode_id_cursor(row_id: int) -> str:
    if row_id < 1:
        raise ValueError("Cursor ids must be positive")
    encoded = base64.urlsafe_b64encode(str(row_id).encode("ascii"))
    return encoded.decode("ascii").rstrip("=")


def decode_id_cursor(cursor: str | None) -> int | None:
    if cursor is None:
        return None
    try:
        encoded = cursor.encode("ascii")
        padded = encoded + b"=" * (-len(encoded) % 4)
        decoded = base64.b64decode(padded, altchars=b"-_", validate=True).decode("ascii")
        row_id = int(decoded)
        if row_id < 1 or str(row_id) != decoded:
            raise ValueError("Invalid cursor id")
    except (UnicodeEncodeError, UnicodeDecodeError, binascii.Error, ValueError) as exc:
        raise AppError(
            "invalid_cursor",
            "Cursor is invalid",
            status.HTTP_400_BAD_REQUEST,
        ) from exc
    return row_id
