"""Arrays of numbers as text a view can read back: little-endian bytes in base64."""

from __future__ import annotations

import base64

import numpy as np


def pack(values, dtype: str) -> str:
    """One number after another, or an error if one of them does not fit."""
    values = np.asarray(values)
    out = values.astype(dtype)
    if not np.array_equal(out, values):
        raise ValueError(f"a value does not fit in {dtype}")
    return base64.b64encode(out.tobytes()).decode("ascii")


def halves(values) -> str:
    """Two bytes a number, all the low ones first: the high ones repeat, and compress well side by side."""
    out = np.asarray(values).astype("int64")
    if out.size and (out.min() < -32768 or out.max() > 65535):
        raise ValueError("a value does not fit in two bytes")
    out &= 0xFFFF
    return base64.b64encode((out & 255).astype("u1").tobytes() + (out >> 8).astype("u1").tobytes()).decode("ascii")


def steps(values) -> np.ndarray:
    """Each number less the one before it."""
    return np.diff(np.asarray(values), prepend=0)


def swings(values) -> str:
    """The steps between numbers that wander: 0, -1, 1, -2, 2 become 0 to 4, so a small step is a small number."""
    by = steps(values).astype("int64")
    return halves(np.where(by < 0, -2 * by - 1, 2 * by))


def lasted(minutes) -> str:
    """How long rides took, a letter each: fifths of a doubling from one minute up to four hours, from "#" on."""
    fifths = np.rint(np.log2(np.clip(np.asarray(minutes, float), 1, 240)) * 5).astype("u1")
    return (fifths + ord("#")).tobytes().decode("ascii")
