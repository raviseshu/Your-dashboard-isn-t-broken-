"""Tests for contract inference."""

from pathlib import Path

import pandas as pd
import pytest

from csv_contract_guard.contract import ContractError, load_contract, normalize_contract
from csv_contract_guard.infer import infer_contract, infer_from_path, read_source


def make_dataframe() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "order_id": pd.Series([1001, 1002, 1003, 1004], dtype="Int64"),
            "amount": pd.Series([250.5, None, 89.99, 310.0]),
            "status": pd.Series(["open", "closed", "open", None], dtype=object),
            "active": pd.Series([True, False, True, False]),
        }
    )


def test_infer_detects_dtypes_and_metadata():
    contract = infer_contract(make_dataframe())
    cols = contract["columns"]
    assert cols["order_id"]["dtype"] == "int64"
    assert cols["order_id"]["nullable"] is False
    assert cols["order_id"]["unique"] is True
    # key columns drop inferred ranges
    assert cols["order_id"]["range"] == {"min": None, "max": None}
    assert cols["order_id"]["null_threshold"] == 0.0

    assert cols["amount"]["dtype"] == "float64"
    assert cols["amount"]["nullable"] is True
    assert cols["amount"]["unique"] is False
    assert cols["amount"]["range"] == {"min": 89.99, "max": 310.0}

    assert cols["status"]["dtype"] == "object"
    assert cols["status"]["nullable"] is True
    assert cols["status"]["range"] == {"min": None, "max": None}

    assert cols["active"]["dtype"] == "bool"
    assert cols["active"]["nullable"] is False
    assert cols["active"]["unique"] is False
    assert cols["active"]["range"] == {"min": None, "max": None}

    # order_id is the single unique, null-free column -> default duplicate key
    assert contract["global"]["duplicate_key_columns"] == ["order_id"]
    assert contract["version"] == 1


def test_infer_nullable_columns_get_null_tolerance():
    contract = infer_contract(make_dataframe())
    cols = contract["columns"]
    assert cols["amount"]["null_threshold"] == pytest.approx(0.25)
    assert cols["status"]["null_threshold"] == pytest.approx(0.25)
    assert cols["order_id"]["null_threshold"] == 0.0


def test_infer_multiple_unique_columns_disables_keys():
    df = pd.DataFrame({"a": [1, 2, 3], "b": ["x", "y", "z"]})
    contract = infer_contract(df)
    assert contract["global"]["duplicate_key_columns"] == []


def test_infer_explicit_key_columns():
    df = pd.DataFrame({"a": [1, 2, 3], "b": [4, 5, 6]})
    contract = infer_contract(df, key_columns=["b"])
    assert contract["global"]["duplicate_key_columns"] == ["b"]


def test_infer_invalid_key_column_raises():
    df = pd.DataFrame({"a": [1, 2]})
    with pytest.raises(ValueError, match="not found in file"):
        infer_contract(df, key_columns=["missing"])


def test_infer_empty_dataframe_raises():
    with pytest.raises(ValueError, match="empty"):
        infer_contract(pd.DataFrame())


def test_contract_yaml_roundtrip(tmp_path: Path):
    contract = infer_contract(make_dataframe())
    target = tmp_path / "contract.yaml"
    from csv_contract_guard.contract import save_contract

    save_contract(contract, target)
    loaded = load_contract(target)
    assert loaded == contract


def test_infer_from_csv_file(tmp_path: Path):
    csv_path = tmp_path / "sample.csv"
    csv_path.write_text("order_id,amount\n1,10.5\n2,20.0\n", encoding="utf-8")
    contract = infer_from_path(csv_path)
    assert contract["columns"]["order_id"]["dtype"] == "int64"
    assert contract["columns"]["amount"]["dtype"] == "float64"


def test_unsupported_file_type_raises(tmp_path: Path):
    bad = tmp_path / "sample.xml"
    bad.write_text("<a/>", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported"):
        read_source(bad)


def test_normalize_rejects_unknown_dtype():
    with pytest.raises(ContractError, match="unsupported dtype"):
        normalize_contract(
            {
                "columns": {"x": {"dtype": "datetime64"}},
                "global": {"null_threshold": 0.0, "duplicate_key_columns": []},
            }
        )


def test_normalize_rejects_range_on_non_numeric():
    with pytest.raises(ContractError, match="not numeric"):
        normalize_contract(
            {
                "columns": {"x": {"dtype": "object", "range": {"min": 0, "max": 1}}},
                "global": {"null_threshold": 0.0, "duplicate_key_columns": []},
            }
        )


def test_normalize_rejects_unknown_key_column():
    with pytest.raises(ContractError, match="not found in columns"):
        normalize_contract(
            {
                "columns": {"x": {"dtype": "int64"}},
                "global": {
                    "null_threshold": 0.0,
                    "duplicate_key_columns": ["y"],
                },
            }
        )