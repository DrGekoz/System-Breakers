"""Shared review-gate timeout configuration for all System Breakers pipelines."""
from __future__ import annotations

import math
import os
import time

DEFAULT_REVIEW_TIMEOUT_SECONDS = 120.0


def review_timeout_seconds() -> float:
    """Return the configured unattended review timeout.

    The default is two minutes. Invalid, zero, or negative values deliberately
    fall back to the safe default rather than creating an immediate skip.
    """
    raw = os.environ.get("SYSTEM_BREAKERS_REVIEW_TIMEOUT_SECONDS", "120")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_REVIEW_TIMEOUT_SECONDS
    if not math.isfinite(value) or value <= 0:
        return DEFAULT_REVIEW_TIMEOUT_SECONDS
    return value


def review_deadline(started_at: float | None = None) -> float:
    """Return an epoch deadline using the current configured timeout."""
    return float(started_at if started_at is not None else time.time()) + review_timeout_seconds()
