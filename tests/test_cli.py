"""Tests for the command-line interface."""

import json
from pathlib import Path

import pytest

from csv_contract_guard.cli import main


def _write_baseline(tmp_path: Path) -> Path:
    csv_path = tmp_path / "orders.csv"
    csv_path.write_text(
        "order_id,customer_id,amount,status\n"
        "1001,C-501,250.50,open\n"
        "1002,C-502,120.00,closed\n"
        "1003,C-501,120.00,open\n",
        encoding="utf-8",
    )
    return csv_path


def test_cli_infer(tmp_path: Path):
    csv_path = _write_baseline(tmp_path)
    contract_path = tmp_path / "contract.yaml"
    rc = main(["infer", str(csv_path), "-o", str(contract_path)])
    assert rc == 0
    assert contract_path.exists()
    from csv_contract_guard.contract import load_contract

    contract = load_contract(contract_path)
    assert contract["columns"]["order_id"]["dtype"] == "int64"
    assert contract["global"]["duplicate_key_columns"] == ["order_id"]


def test_cli_validate_pass(tmp_path: Path):
    csv_path = _write_baseline(tmp_path)
    contract_path = tmp_path / "contract.yaml"
    main(["infer", str(csv_path), "-o", str(contract_path)])

    clean = tmp_path / "clean.csv"
    quarantine = tmp_path / "quarantine.csv"
    report = tmp_path / "report.json"
    rc = main(
        [
            "validate",
            str(csv_path),
            "-c",
            str(contract_path),
            "--clean",
            str(clean),
            "--quarantine",
            str(quarantine),
            "--report",
            str(report),
        ]
    )
    assert rc == 0
    assert report.exists()
    assert json.loads(report.read_text(encoding="utf-8"))["status"] == "pass"
    assert len(Path(quarantine).read_text(encoding="utf-8").splitlines()) == 1  # header only


def test_cli_validate_fail(tmp_path: Path):
    csv_path = _write_baseline(tmp_path)
    contract_path = tmp_path / "contract.yaml"
    main(["infer", str(csv_path), "-o", str(contract_path)])

    bad = tmp_path / "bad.csv"
    bad.write_text(
        'order_id,customer_id,amount,status\n'
        '1001,C-503,"₹1,200.00",closed\n',
        encoding="utf-8",
    )
    clean = tmp_path / "clean.csv"
    quarantine = tmp_path / "quarantine.csv"
    report = tmp_path / "report.json"
    rc = main(
        [
            "validate",
            str(bad),
            "-c",
            str(contract_path),
            "--clean",
            str(clean),
            "--quarantine",
            str(quarantine),
            "--report",
            str(report),
        ]
    )
    assert rc == 1
    assert json.loads(report.read_text(encoding="utf-8"))["status"] == "fail"
    assert len(Path(quarantine).read_text(encoding="utf-8").splitlines()) == 2  # header + 1 row


def test_cli_missing_contract_errors(tmp_path: Path):
    csv_path = _write_baseline(tmp_path)
    rc = main(["validate", str(csv_path), "-c", str(tmp_path / "nope.yaml")])
    assert rc == 2


def test_cli_unknown_command_errors():
    with pytest.raises(SystemExit):
        main(["bogus"])