"""CSV export safety for free-text values opened in spreadsheet software."""

from __future__ import annotations

import pandas as pd


def _spreadsheet_safe(value: object) -> object:
    # Quoting CSV fields alone does not prevent spreadsheet formula evaluation.
    # Preserve numeric values (including negative changes) unchanged.
    if isinstance(value, str):
        stripped = value.lstrip().lstrip("\ufeff").lstrip()
        if value.startswith(("\t", "\r", "\n")) or stripped.startswith(
            ("=", "+", "-", "@", "＝", "＋", "－", "＠")
        ):
            return "'" + value
    return value


def spreadsheet_safe_csv(frame: pd.DataFrame) -> str:
    """Protect text cells on export only; the analytical records stay untouched."""
    safe = frame.copy()
    for column in safe.columns:
        if pd.api.types.is_string_dtype(safe[column]) or pd.api.types.is_object_dtype(safe[column]):
            safe[column] = safe[column].map(_spreadsheet_safe)
    return safe.to_csv(index=False)
