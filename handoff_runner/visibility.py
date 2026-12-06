"""User-selected detail level for live agent output."""
from __future__ import annotations

DETAIL_LEVELS = ("quiet", "normal", "verbose")
DEFAULT_DETAIL_LEVEL = "normal"


def detail_level(options: dict | None) -> str:
    """Return a valid detail level, falling back to ``normal``."""
    value = str((options or {}).get("live_output_detail") or "").strip().lower()
    return value if value in DETAIL_LEVELS else DEFAULT_DETAIL_LEVEL
