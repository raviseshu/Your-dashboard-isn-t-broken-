"""Contract loading, normalization, and serialization."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

CONTRACT_VERSION = 1
DTYPES = ("int64", "float64", "bool", "object")


class ContractError(ValueError):
    """Raised when a contract file is missing, malformed, or inconsistent."""


def normalize_contract(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate and fill defaults for a contract mapping.

    Raises ContractError for structural problems such as unknown dtypes,
    inverted ranges, or key columns that do not exist in ``columns``.
    """
    if not isinstance(raw, dict):
        raise ContractError("Contract must be a mapping (YAML/JSON object)")

    columns = raw.get("columns")
    if not isinstance(columns, dict) or not columns:
        raise ContractError("Contract must contain a non-empty 'columns' mapping")

    normalized_columns: dict[str, dict[str, Any]] = {}
    for name, spec in columns.items():
        if not isinstance(spec, dict):
            raise ContractError(f"Column {name!r} must be a mapping")

        dtype = spec.get("dtype", "object")
        if dtype not in DTYPES:
            raise ContractError(
                f"Column {name!r} has unsupported dtype {dtype!r}; "
                f"expected one of: {', '.join(DTYPES)}"
            )

        nullable = bool(spec.get("nullable", True))
        unique = bool(spec.get("unique", False))

        rng = spec.get("range") or {}
        if not isinstance(rng, dict):
            raise ContractError(f"Column {name!r} 'range' must be a mapping")
        min_v = rng.get("min")
        max_v = rng.get("max")
        if (min_v is not None or max_v is not None) and dtype not in ("int64", "float64"):
            raise ContractError(
                f"Column {name!r} has a range but dtype {dtype!r} is not numeric"
            )
        if min_v is not None and max_v is not None and min_v > max_v:
            raise ContractError(f"Column {name!r} range min is greater than max")

        null_threshold = spec.get("null_threshold")
        if null_threshold is not None:
            null_threshold = float(null_threshold)
            if not 0.0 <= null_threshold <= 1.0:
                raise ContractError(
                    f"Column {name!r} null_threshold must be between 0 and 1"
                )

        normalized_columns[str(name)] = {
            "dtype": dtype,
            "nullable": nullable,
            "unique": unique,
            "range": {"min": min_v, "max": max_v},
            "null_threshold": null_threshold,
        }

    glob = raw.get("global") or {}
    if not isinstance(glob, dict):
        raise ContractError("Contract 'global' section must be a mapping")

    keys = glob.get("duplicate_key_columns") or []
    if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
        raise ContractError("global.duplicate_key_columns must be a list of column names")
    if len(set(keys)) != len(keys):
        raise ContractError("global.duplicate_key_columns contains duplicates")

    missing_keys = [k for k in keys if k not in normalized_columns]
    if missing_keys:
        raise ContractError(
            "duplicate_key_columns not found in columns: " + ", ".join(missing_keys)
        )

    null_threshold = glob.get("null_threshold", 0.0)
    try:
        null_threshold = float(null_threshold)
    except (TypeError, ValueError) as exc:
        raise ContractError("global.null_threshold must be a number") from exc
    if not 0.0 <= null_threshold <= 1.0:
        raise ContractError("global.null_threshold must be between 0 and 1")

    return {
        "version": CONTRACT_VERSION,
        "columns": normalized_columns,
        "global": {
            "null_threshold": null_threshold,
            "duplicate_key_columns": list(keys),
        },
    }


def load_contract(path: str | Path) -> dict[str, Any]:
    """Load and normalize a contract from a YAML (or JSON) file."""
    contract_path = Path(path)
    try:
        text = contract_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ContractError(f"Cannot read contract {contract_path}: {exc}") from exc

    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ContractError(f"Invalid YAML in contract {contract_path}: {exc}") from exc

    if raw is None:
        raise ContractError(f"Contract {contract_path} is empty")
    return normalize_contract(raw)


def save_contract(contract: dict[str, Any], path: str | Path) -> None:
    """Write a normalized contract to ``path`` as YAML."""
    normalized = normalize_contract(contract)
    target = Path(path)
    if target.parent and not target.parent.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(normalized, sort_keys=False, default_flow_style=False)
    target.write_text(text, encoding="utf-8")