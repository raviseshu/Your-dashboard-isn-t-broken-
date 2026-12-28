"""Command-line interface for csv-contract-guard."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .contract import ContractError, save_contract
from .infer import infer_contract, read_source
from .validate import ValidationResult, validate_file, write_outputs

EXIT_OK = 0
EXIT_VIOLATIONS = 1
EXIT_ERROR = 2


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="csv-contract-guard",
        description=(
            "Infer a YAML data contract from a known-good file, then validate "
            "future CSV/Excel/Parquet drops against it and quarantine bad rows."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    infer_parser = subparsers.add_parser(
        "infer",
        help="Infer a contract from a clean CSV, Excel, or Parquet file",
    )
    infer_parser.add_argument("file", help="Known-good input file")
    infer_parser.add_argument(
        "-o",
        "--out",
        default="contract.yaml",
        help="Output contract path (default: contract.yaml)",
    )
    infer_parser.add_argument(
        "--key-col",
        action="append",
        default=None,
        metavar="COL",
        help="Column(s) treated as duplicate keys; repeatable. "
        "By default a single unique null-free column is used.",
    )

    validate_parser = subparsers.add_parser(
        "validate",
        help="Validate a file against a contract and quarantine bad rows",
    )
    validate_parser.add_argument("file", help="File to validate")
    validate_parser.add_argument(
        "-c",
        "--contract",
        required=True,
        help="Contract YAML produced by 'infer' (or edited by hand)",
    )
    validate_parser.add_argument(
        "--clean",
        default="clean_output.csv",
        help="Output for rows that pass (default: clean_output.csv)",
    )
    validate_parser.add_argument(
        "--quarantine",
        default="quarantine.csv",
        help="Output for rows that fail (default: quarantine.csv)",
    )
    validate_parser.add_argument(
        "--report",
        default="report.json",
        help="Output JSON report path (default: report.json)",
    )
    validate_parser.add_argument(
        "--allow-extra-columns",
        action="store_true",
        help="Downgrade unexpected extra columns to a non-fatal note",
    )
    return parser


def _print_result(result: ValidationResult) -> None:
    status = "PASS" if not result.violations else "FAIL"
    print(f"Status: {status}")
    print(f"Rows: {len(result.df)} | Clean: {len(result.clean)} | Quarantined: {len(result.quarantine)}")

    if result.missing_columns:
        print(f"Missing columns: {', '.join(result.missing_columns)}")
    if result.extra_columns:
        prefix = "Extra columns (allowed)" if result.allow_extra_columns else "Extra columns"
        print(f"{prefix}: {', '.join(result.extra_columns)}")

    for violation in result.violations:
        rows = violation.rows
        if rows:
            preview = ", ".join(str(r) for r in rows[:10])
            if len(rows) > 10:
                preview += f", ... ({len(rows)} total)"
            row_text = f" rows [{preview}]"
        else:
            row_text = ""
        column = f" column={violation.column}" if violation.column else ""
        print(f"  - {violation.kind}{column}{row_text}: {violation.detail}")


def cmd_infer(args: argparse.Namespace) -> int:
    try:
        df = read_source(args.file)
        contract = infer_contract(df, key_columns=args.key_col)
        save_contract(contract, args.out)
    except (ContractError, RuntimeError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    print(f"Wrote contract: {args.out}")
    print(f"Columns: {len(contract['columns'])}")
    for name, spec in contract["columns"].items():
        print(
            f"  - {name}: {spec['dtype']}"
            f"{'' if spec['nullable'] else ' (not null)'}"
        )

    keys = contract["global"]["duplicate_key_columns"]
    if keys:
        print(f"Duplicate key columns: {', '.join(keys)}")
    else:
        unique_columns = [
            name for name, spec in contract["columns"].items() if spec["unique"]
        ]
        print("Duplicate key columns: none (duplicate checks disabled)")
        if len(unique_columns) > 1:
            print(
                "Note: multiple unique columns found; pass --key-col to enable "
                f"duplicate checks (candidates: {', '.join(unique_columns)})",
                file=sys.stderr,
            )
    return EXIT_OK


def cmd_validate(args: argparse.Namespace) -> int:
    try:
        result = validate_file(
            args.file,
            args.contract,
            allow_extra_columns=args.allow_extra_columns,
        )
        report = write_outputs(
            result,
            args.clean,
            args.quarantine,
            args.report,
            args.contract,
        )
    except (ContractError, RuntimeError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    _print_result(result)
    print(f"Wrote: {args.clean}, {args.quarantine}, {args.report}")
    return EXIT_OK if report["status"] == "pass" else EXIT_VIOLATIONS


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "infer":
        return cmd_infer(args)
    if args.command == "validate":
        return cmd_validate(args)
    parser.error(f"unknown command: {args.command}")
    return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())