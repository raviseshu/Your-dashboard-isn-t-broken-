"""Infer a data contract from a known-good CSV, Excel, or Parquet file."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
import pandas as pd

from .contract import normalize_contract


def read_source(path: str | Path) -> pd.DataFrame:
    """Read a CSV, Excel, or Parquet file into a DataFrame."""
    source = Path(path)
    suffix = source.suffix.lower()
    try:
        if suffix in (".csv", ".txt"):
            return pd.read_csv(source)
        if suffix in (".xlsx", ".xls", ".xlsm"):
            return pd.read_excel(source)
        if suffix == ".parquet":
            return pd.read_parquet(source)
    except ImportError as exc:
        raise RuntimeError(
            f"Reading {source.suffix or 'this'} files requires an optional dependency. "
            "Install with: pip install 'csv-contract-guard[excel]' or "
            "pip install 'csv-contract-guard[parquet]'."
        ) from exc
    except Exception as exc:
        raise RuntimeError(f"Could not read {source}: {exc}") from exc
    raise ValueError(
        f"Unsupported file type {suffix!r} for {source}. "
        "Use .csv/.txt, .xlsx/.xls, or .parquet."
    )


def _infer_dtype(series: pd.Series) -> str:
    if pd.api.types.is_bool_dtype(series):
        return "bool"
    if pd.api.types.is_integer_dtype(series):
        return "int64"
    if pd.api.types.is_float_dtype(series):
        return "float64"
    return "object"


def _to_python(value: Any) -> Any:
    if isinstance(value, np.generic):
        return value.item()
    return value


def infer_contract(
    df: pd.DataFrame,
    key_columns: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Infer a normalized contract from ``df``.

    Duplicate keys default to the single column that is unique and null-free.
    When the file has several unique columns, no key is inferred and duplicate
    checks stay disabled; pass ``key_columns`` to enable them explicitly.
    """
    if df.empty:
        raise ValueError("Cannot infer a contract from an empty file")

    columns: dict[str, dict[str, Any]] = {}
    for name in df.columns:
        series = df[name]
        dtype = _infer_dtype(series)
        nullable = bool(series.isna().any())
        unique = bool(series.is_unique and not nullable)

        null_rate = float(series.isna().mean()) if len(series) else 0.0
        if nullable and null_rate > 0.0:
            null_threshold: float | None = max(0.01, min(0.99, null_rate))
        else:
            null_threshold = 0.0

        rng = {"min": None, "max": None}
        if dtype in ("int64", "float64"):
            clean = series.dropna()
            if not clean.empty:
                rng = {
                    "min": _to_python(clean.min()),
                    "max": _to_python(clean.max()),
                }

        columns[str(name)] = {
            "dtype": dtype,
            "nullable": nullable,
            "unique": unique,
            "range": rng,
            "null_threshold": null_threshold,
        }

    if key_columns is None:
        candidates = [name for name, spec in columns.items() if spec["unique"]]
        key_columns = candidates if len(candidates) == 1 else []
    else:
        missing = [c for c in key_columns if c not in columns]
        if missing:
            raise ValueError(f"Key columns not found in file: {', '.join(missing)}")
        key_columns = list(key_columns)

    # Key columns are identifiers, not bounded measurements: drop inferred ranges.
    for name in key_columns:
        columns[name]["range"] = {"min": None, "max": None}

    return normalize_contract(
        {
            "version": 1,
            "columns": columns,
            "global": {
                "null_threshold": 0.0,
                "duplicate_key_columns": list(key_columns),
            },
        }
    )


def infer_from_path(
    path: str | Path,
    key_columns: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Read ``path`` and infer a normalized contract."""
    return infer_contract(read_source(path), key_columns=key_columns)