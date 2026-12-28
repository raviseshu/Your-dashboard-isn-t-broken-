
# csv-contract-guard

> **Your dashboard isn't broken—your silent CSV drift is.**  
> A lightweight, zero-config Python CLI that infers a YAML data contract from a clean file and validates every future drop against schema drift, type failures, null-rate spikes, and duplicate keys—before bad data ever reaches SQL or a BI dashboard.

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![Data Quality](https://img.shields.io/badge/Focus-Data%20Contracts-green.svg)](#why-this-exists)
[![License](https://img.shields.io/badge/License-MIT-lightgrey.svg)](LICENSE)

---

## Why This Exists

Most data pipelines don't fail with a loud exception. They fail **silently**:
- A vendor renames `order_id` to `OrderID`.
- A currency column quietly sneaks in a `₹` or `$` symbol and casts everything to `object`.
- A broken upstream export turns 14% of rows `NULL` overnight.
- Duplicate primary keys sneak into a staging table and double-count revenue.

`pd.read_csv()` happily loads all of it—and nobody notices until a stakeholder questions the dashboard.

**`csv-contract-guard` stops silent drift at the door:**
1. **Zero-Config Inference:** Generate a clean, human-readable `contract.yaml` directly from a known-good sample CSV, Excel, or Parquet file.
2. **Fast Pre-Load Validation:** Check new file drops for missing/extra columns, dtype mismatches, null-threshold breaches, value-range violations, and duplicate keys.
3. **Quarantine Instead of Crash:** Route bad rows into `quarantine.csv` while keeping clean rows ready for SQLite, PostgreSQL, or Power BI.

---

## Architecture

```mermaid
flowchart LR
    A[Clean Baseline CSV] -->|infer| B[contract.yaml]
    C[New File Drop] -->|check| D[Contract Validator]
    B --> D
    D -->|Valid Rows| E[clean_output.csv]
    D -->|Violations| F[quarantine.csv]
    D -->|Summary| G[report.json + Terminal Diff]

---

## Installation

```bash
pip install .
```

Excel and Parquet inputs need optional dependencies:

```bash
pip install ".[excel]"   # .xlsx / .xls support
pip install ".[parquet]" # .parquet support
```

## Quick Start

**1. Infer a contract from a known-good file:**

```bash
csv-contract-guard infer examples/orders_baseline.csv -o contract.yaml
```

This writes `contract.yaml` with columns, dtypes, nullability, value ranges, and duplicate-key columns.

**2. Validate every future drop:**

```bash
csv-contract-guard validate orders_daily.csv -c contract.yaml
```

Bad rows go to `quarantine.csv`, good rows to `clean_output.csv`, and a machine-readable summary to `report.json`. The command exits `1` on violations so it can gate CI or ETL jobs.

Example output:

```
Status: FAIL
Rows: 10 | Clean: 6 | Quarantined: 4
  - null column=order_id rows [4]: 1 null value(s) exceed the allowed threshold of 0.0000
  - dtype column=amount rows [5]: values cannot be cast to float64
  - range column=amount rows [7]: value(s) outside allowed range [15.0, 780.0]
  - duplicate_keys rows [3]: duplicate on key column(s): order_id
Wrote: clean_output.csv, quarantine.csv, report.json
```

## Contract Format

`contract.yaml` is human editable:

```yaml
version: 1
columns:
  order_id:
    dtype: int64
    nullable: false
    unique: true
    range:
      min: null
      max: null
    null_threshold: 0.0
  amount:
    dtype: float64
    nullable: true
    range:
      min: 0.0
      max: null
global:
  null_threshold: 0.0
  duplicate_key_columns:
    - order_id
```

- `dtype`: `int64`, `float64`, `bool`, or `object` (text).
- `nullable`: whether the column may contain nulls at all.
- `range` (`min`/`max`): numeric value bounds, checked per row.
- `null_threshold`: max allowed null rate for that column; inherits `global.null_threshold` when unset.
- `global.duplicate_key_columns`: columns whose values must be unique per row (first occurrence stays clean, the rest are quarantined).

Ranges and duplicate keys are inferred from the baseline, but ranges are **not** inferred for key columns (identifiers aren't bounded measurements). Edit the contract to widen ranges as new legitimate values appear.

## Validation Rules

Each row is checked for:

1. **Missing/extra columns** — renamed or added columns fail validation; missing columns quarantine every row.
2. **Type failures** — values that cannot be cast to the contract dtype (e.g. `"₹1,200"` in a float column).
3. **Null-rate spikes** — per-row nulls beyond `null_threshold`; non-nullable columns are zero-tolerance.
4. **Range violations** — numeric values outside `min`/`max`.
5. **Duplicate keys** — rows duplicating `duplicate_key_columns` (first occurrence kept).

Quarantined rows keep their original values plus a `quarantine_reasons` column listing every violated rule.

## Outputs

| File | Contents |
|------|----------|
| `clean_output.csv` | Rows that pass all checks, retyped to the contract dtypes |
| `quarantine.csv` | Failing rows, with a `quarantine_reasons` column |
| `report.json` | Machine-readable summary: status, counts, per-violation rows, and output paths |

## Exit Codes

| Code | Meaning |
|------|---------|
| `0` | File passes all checks |
| `1` | Schema drift or row-level violations found |
| `2` | Usage error (missing file, bad contract, unsupported type) |

## Development

```bash
pip install ".[dev]"
pytest
```