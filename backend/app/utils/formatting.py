"""Formatting and small numeric helpers."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def parse_iso(timestamp: Optional[str]) -> Optional[datetime]:
    """Parse ISO-8601 timestamps, tolerating a trailing 'Z'."""
    if not timestamp:
        return None
    value = str(timestamp).strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def safe_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    if result != result:  # NaN
        return default
    return result


def safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def format_usd(amount: float) -> str:
    amount = safe_float(amount)
    if amount >= 1_000_000:
        return f"${amount / 1_000_000:.2f}M"
    if amount >= 1_000:
        return f"${amount / 1_000:.1f}K"
    return f"${amount:,.2f}"


def short_address(address: str, head: int = 8, tail: int = 6) -> str:
    if not address or len(address) <= head + tail + 3:
        return address or ""
    return f"{address[:head]}...{address[-tail:]}"


def band(value: float, bands: tuple, default: str) -> str:
    """Map a numeric score to a label using descending (threshold, label) pairs."""
    for threshold, label in bands:
        if value >= threshold:
            return label
    return default
