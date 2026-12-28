"""Tests for contract validation."""

import json
from pathlib import Path

import pandas as pd
import pytest

from csv_contract_guard.contract import normalize_contract
from csv_contract_guard.infer import infer_contract
from csv_contract_guard.validate import validate, validate_file, write_outputs


def make_contract():
    return normalize_contract(
        {
            "columns": {
                "id": {
                    "dtype": "int64",
                    "nullable": False,
                    "unique": True,
                    "range": {"min": None, "max": None},
                    "null_threshold": None,
                },
                "amount": {
                    "dtype": "float64",
                    "nullable": True,
                    "unique": False,
                    "range": {"min": 0.0, "max": None},
                    "null_threshold": None,
                },
                "tag": {
                    "dtype": "object",
                    "nullable": True,
                    "unique": False,
                    "range": {"min": None, "max": None},
                    "null_threshold": None,
                },
            },
            "global": {
                "null_threshold": 0.0,
                "duplicate_key_columns": ["id"],
            },
        }
    )


def clean_df() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "id": pd.Series([1, 2, 3], dtype="Int64"),
            "amount": pd.Series([10.0, 20.0, 30.0]),
            "tag": pd.Series(["a", "b", "c"], dtype=object),
        }
    )


def test_clean_file_passes():
    contract = make_contract()
    result = validate(clean_df(), contract)
    assert result.violations == []
    assert len(result.clean) == 3
    assert len(result.quarantine) == 0


def test_dtype_violation_quarantines_row():
    contract = make_contract()
    df = pd.DataFrame(
        {
            "id": pd.Series([1, 2, 3], dtype="Int64"),
            "amount": pd.Series([10.0, "not-a-number", 30.0], dtype=object),
            "tag": pd.Series(["a", "b", "c"], dtype=object),
        }
    )
    result = validate(df, contract)
    kinds = [v.kind for v in result.violations]
    assert "dtype" in kinds
    dtype_v = next(v for v in result.violations if v.kind == "dtype")
    assert dtype_v.column == "amount"
    assert dtype_v.rows == [2]
    assert len(result.clean) == 2
    assert len(result.quarantine) == 1


def test_null_in_non_nullable_column_quarantines():
    contract = make_contract()
    df = clean_df().copy()
    df.loc[0, "id"] = None
    result = validate(df, contract)
    null_v = next(v for v in result.violations if v.kind == "null")
    assert null_v.column == "id"
    assert null_v.rows == [1]
    assert len(result.clean) == 2


def test_null_in_nullable_column_within_threshold_passes():
    contract = make_contract()
    df = pd.DataFrame(
        {
            "id": pd.Series([1, 2, 3], dtype="Int64"),
            "amount": pd.Series([10.0, 20.0, 30.0]),
            "tag": pd.Series(["a", None, "c"], dtype=object),
        }
    )
    result = validate(df, contract)
    null_v = next(v for v in result.violations if v.kind == "null")
    assert null_v.column == "tag"
    assert null_v.rows == [2]
    contract["global"]["null_threshold"] = 0.5
    result2 = validate(df, contract)
    assert [v.kind for v in result2.violations] == []


def test_range_violation_quarantines_row():
    contract = make_contract()
    df = clean_df().copy()
    df.loc[1, "amount"] = -5.0
    result = validate(df, contract)
    range_v = next(v for v in result.violations if v.kind == "range")
    assert range_v.column == "amount"
    assert range_v.rows == [2]
    assert len(result.quarantine) == 1


def test_duplicate_keys_quarantine_keeps_first():
    contract = make_contract()
    df = pd.DataFrame(
        {
            "id": pd.Series([1, 2, 1, 4], dtype="Int64"),
            "amount": pd.Series([10.0, 20.0, 30.0, 40.0]),
            "tag": pd.Series(["a", "b", "c", "d"], dtype=object),
        }
    )
    result = validate(df, contract)
    dup_v = next(v for v in result.violations if v.kind == "duplicate_keys")
    assert dup_v.rows == [3]
    clean_ids = result.clean["id"].tolist()
    assert clean_ids == [1, 2, 4]
    assert len(result.quarantine) == 1


def test_missing_column_quarantines_all_rows():
    contract = make_contract()
    df = clean_df()[["id", "amount"]].copy()
    result = validate(df, contract)
    assert result.missing_columns == ["tag"]
    assert any(v.kind == "missing_columns" for v in result.violations)
    assert len(result.clean) == 0
    assert len(result.quarantine) == 3


def test_extra_column_fails_but_rows_stay_clean():
    contract = make_contract()
    df = clean_df().copy()
    df["extra"] = ["x", "y", "z"]
    result = validate(df, contract)
    assert result.extra_columns == ["extra"]
    assert any(v.kind == "extra_columns" for v in result.violations)
    assert len(result.clean) == 3
    assert len(result.quarantine) == 0

    result2 = validate(df, contract, allow_extra_columns=True)
    assert not result2.violations


def test_write_outputs_produces_files(tmp_path: Path):
    contract = make_contract()
    result = validate(clean_df(), contract)
    clean_p = tmp_path / "clean.csv"
    quar_p = tmp_path / "quarantine.csv"
    rep_p = tmp_path / "report.json"
    report = write_outputs(result, clean_p, quar_p, rep_p, contract)

    assert clean_p.exists() and quar_p.exists() and rep_p.exists()
    assert report["status"] == "pass"
    assert report["row_count"] == 3
    assert report["summary"]["clean_rows"] == 3

    loaded = json.loads(rep_p.read_text(encoding="utf-8"))
    assert loaded["status"] == "pass"
    assert loaded["outputs"]["clean"] == str(clean_p)


def test_validate_file_end_to_end(tmp_path: Path):
    csv_path = tmp_path / "data.csv"
    csv_path.write_text("id,amount,tag\n1,10.0,a\n2,bad,c\n", encoding="utf-8")
    contract_path = tmp_path / "contract.yaml"
    from csv_contract_guard.contract import save_contract

    save_contract(make_contract(), contract_path)
    result = validate_file(csv_path, contract_path)
    assert result.violations[0].kind == "dtype"
    assert len(result.clean) == 1


def test_report_violation_rows_are_one_based():
    contract = make_contract()
    df = clean_df().copy()
    df.loc[0, "amount"] = -1.0
    result = validate(df, contract)
    range_v = next(v for v in result.violations if v.kind == "range")
    assert range_v.rows == [1]


def _bool_contract():
    return normalize_contract(
        {
            "columns": {
                "flag": {
                    "dtype": "bool",
                    "nullable": True,
                    "unique": False,
                    "range": {"min": None, "max": None},
                    "null_threshold": 1.0,
                },
            },
            "global": {
                "null_threshold": 0.0,
                "duplicate_key_columns": [],
            },
        }
    )


def test_nullable_bool_na_stays_na():
    contract = _bool_contract()
    df = pd.DataFrame(
        {"flag": pd.Series([True, None, False], dtype="boolean")}
    )
    result = validate(df, contract)
    assert result.violations == []
    assert len(result.clean) == 3
    assert pd.isna(result.clean["flag"].iloc[1])


def test_nullable_bool_bad_value_flagged():
    contract = _bool_contract()
    df = pd.DataFrame(
        {"flag": pd.Series(["yes", "no", "maybe"], dtype=object)}
    )
    result = validate(df, contract)
    dtype_v = next(v for v in result.violations if v.kind == "dtype")
    assert dtype_v.column == "flag"
    assert dtype_v.rows == [3]
    assert len(result.clean) == 2


def test_missing_column_clean_keeps_contract_header():
    contract = make_contract()
    df = clean_df()[["id", "amount"]].copy()
    result = validate(df, contract)
    assert result.missing_columns == ["tag"]
    assert len(result.clean) == 0
    assert list(result.clean.columns) == ["id", "amount", "tag"]