"""Validate a data file against a contract and split rows into clean/quarantine."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from . import __version__
from .contract import load_contract
from .infer import read_source


@dataclass
class Violation:
    kind: str
    rows: list[int] = field(default_factory=list)
    column: str | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "column": self.column,
            "rows": self.rows,
            "detail": self.detail,
        }


@dataclass
class ValidationResult:
    df: pd.DataFrame
    contract: dict[str, Any]
    input_path: Path
    violations: list[Violation]
    clean: pd.DataFrame
    quarantine: pd.DataFrame
    missing_columns: list[str]
    extra_columns: list[str]
    allow_extra_columns: bool


def _coerce_series(series: pd.Series, dtype: str) -> tuple[pd.Series, pd.Series]:
    """Coerce ``series`` to ``dtype`` and return (values, invalid_mask)."""
    index = series.index
    if dtype == "object":
        return series.astype(object), pd.Series(False, index=index)

    if dtype == "bool":
        if pd.api.types.is_bool_dtype(series) and not series.isna().any():
            return series.astype(bool), pd.Series(False, index=index)
        mapped = (
            series.astype("string")
            .str.strip()
            .str.lower()
            .map(
                {
                    "true": True,
                    "false": False,
                    "1": True,
                    "0": False,
                    "yes": True,
                    "no": False,
                    "y": True,
                    "n": False,
                }
            )
        )
        invalid = series.notna() & mapped.isna()
        return mapped, invalid

    numeric = pd.to_numeric(series, errors="coerce")
    invalid = series.notna() & numeric.isna()
    if dtype == "int64":
        invalid |= numeric.notna() & (numeric % 1 != 0)
    return numeric, invalid


def _retype(values: pd.Series, dtype: str) -> pd.Series:
    if dtype == "int64":
        return values.astype("Int64")
    if dtype == "float64":
        return values.astype("float64")
    if dtype == "bool":
        return values.astype("boolean")
    return values.astype(object)


def _row_numbers(index: pd.Index, mask: pd.Series) -> list[int]:
    return [int(i) + 1 for i in index[mask]]


def validate(
    df: pd.DataFrame,
    contract: dict[str, Any],
    allow_extra_columns: bool = False,
) -> ValidationResult:
    """Check ``df`` against ``contract`` and partition rows by validity."""
    n = len(df)
    missing = [c for c in contract["columns"] if c not in df.columns]
    extra = [c for c in df.columns if c not in contract["columns"]]

    violations: list[Violation] = []
    reasons: dict[Any, list[str]] = {}
    flagged = pd.Series(False, index=df.index)

    def record(mask: pd.Series, reason: str) -> None:
        if not mask.any():
            return
        flagged.loc[mask] = True
        for idx in df.index[mask]:
            reasons.setdefault(idx, []).append(reason)

    if missing:
        violations.append(
            Violation(
                "missing_columns",
                rows=list(range(1, n + 1)),
                detail="missing columns: " + ", ".join(missing),
            )
        )
        record(pd.Series(True, index=df.index), "missing_columns")
    if extra and not allow_extra_columns:
        violations.append(
            Violation(
                "extra_columns",
                rows=[],
                detail="unexpected columns: " + ", ".join(extra),
            )
        )

    coerced: dict[str, pd.Series] = {}
    for name, spec in contract["columns"].items():
        if name in missing:
            continue
        values, invalid = _coerce_series(df[name], spec["dtype"])
        coerced[name] = values
        if invalid.any():
            violations.append(
                Violation(
                    "dtype",
                    rows=_row_numbers(df.index, invalid),
                    column=name,
                    detail=f"values cannot be cast to {spec['dtype']}",
                )
            )
            record(invalid, f"dtype:{name}")

        nulls = df[name].isna()
        allowed = (
            spec["null_threshold"]
            if spec["null_threshold"] is not None
            else contract["global"]["null_threshold"]
        )
        if not spec["nullable"]:
            col_nulls = nulls
        else:
            rate = float(nulls.mean()) if n else 0.0
            col_nulls = nulls if rate > allowed else pd.Series(False, index=df.index)
        if col_nulls.any():
            violations.append(
                Violation(
                    "null",
                    rows=_row_numbers(df.index, col_nulls),
                    column=name,
                    detail=(
                        f"{int(col_nulls.sum())} null value(s) exceed the allowed "
                        f"threshold of {allowed:.4f}"
                    ),
                )
            )
            record(col_nulls, f"null:{name}")

        lo = spec["range"]["min"]
        hi = spec["range"]["max"]
        if lo is not None or hi is not None:
            bad = pd.Series(False, index=df.index)
            if lo is not None:
                bad |= values.notna() & (values < lo)
            if hi is not None:
                bad |= values.notna() & (values > hi)
            if bad.any():
                violations.append(
                    Violation(
                        "range",
                        rows=_row_numbers(df.index, bad),
                        column=name,
                        detail=(
                            f"value(s) outside allowed range "
                            f"[{lo}, {hi}]"
                        ),
                    )
                )
                record(bad, f"range:{name}")

    key_columns = contract["global"]["duplicate_key_columns"]
    if key_columns and not missing:
        duplicated = df.duplicated(subset=key_columns, keep="first")
        if duplicated.any():
            violations.append(
                Violation(
                    "duplicate_keys",
                    rows=_row_numbers(df.index, duplicated),
                    column=None,
                    detail=(
                        "duplicate on key column(s): "
                        + ", ".join(key_columns)
                    ),
                )
            )
            record(duplicated, "duplicate_keys:" + "|".join(key_columns))

    quarantine_mask = flagged
    clean_mask = ~flagged

    clean = pd.DataFrame(index=df.index[clean_mask])
    for name, spec in contract["columns"].items():
        if name in missing:
            clean[name] = _retype(pd.Series(pd.NA, index=clean.index), spec["dtype"])
            continue
        clean[name] = _retype(coerced[name].loc[clean.index], spec["dtype"])

    quarantine = df.loc[quarantine_mask].copy()
    quarantine.insert(
        0,
        "quarantine_reasons",
        ["; ".join(reasons[idx]) for idx in quarantine.index],
    )

    return ValidationResult(
        df=df,
        contract=contract,
        input_path=Path(""),
        violations=violations,
        clean=clean,
        quarantine=quarantine,
        missing_columns=missing,
        extra_columns=extra,
        allow_extra_columns=allow_extra_columns,
    )


def validate_file(
    path: str | Path,
    contract_path: str | Path,
    allow_extra_columns: bool = False,
) -> ValidationResult:
    """Read ``path``, load ``contract_path``, and validate."""
    contract = load_contract(contract_path)
    df = read_source(path)
    result = validate(df, contract, allow_extra_columns=allow_extra_columns)
    result.input_path = Path(path)
    return result


def build_report(
    result: ValidationResult,
    contract_path: str | Path,
    outputs: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build the JSON-serializable validation report."""
    counts: dict[str, int] = {}
    for violation in result.violations:
        counts[violation.kind] = counts.get(violation.kind, 0) + 1

    return {
        "tool": "csv-contract-guard",
        "version": __version__,
        "status": "pass" if not result.violations else "fail",
        "input": str(result.input_path),
        "contract": str(contract_path),
        "row_count": len(result.df),
        "column_count": len(result.df.columns),
        "missing_columns": result.missing_columns,
        "extra_columns": result.extra_columns,
        "allow_extra_columns": result.allow_extra_columns,
        "violations": [v.to_dict() for v in result.violations],
        "summary": {
            "clean_rows": len(result.clean),
            "quarantined_rows": len(result.quarantine),
            "violation_counts": counts,
        },
        "outputs": outputs or {},
    }


def write_outputs(
    result: ValidationResult,
    clean_path: str | Path,
    quarantine_path: str | Path,
    report_path: str | Path,
    contract_path: str | Path,
) -> dict[str, Any]:
    """Write clean/quarantine CSVs and the JSON report, returning the report."""
    clean_path = Path(clean_path)
    quarantine_path = Path(quarantine_path)
    report_path = Path(report_path)

    for path in (clean_path, quarantine_path, report_path):
        if path.parent and not path.parent.exists():
            path.parent.mkdir(parents=True, exist_ok=True)

    result.clean.to_csv(clean_path, index=False)
    result.quarantine.to_csv(quarantine_path, index=False)

    report = build_report(
        result,
        contract_path,
        outputs={
            "clean": str(clean_path),
            "quarantine": str(quarantine_path),
            "report": str(report_path),
        },
    )
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report