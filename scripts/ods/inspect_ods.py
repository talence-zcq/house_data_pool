"""Quick ODS quality & schema inspection tool using DuckDB and gzip JSON readers.

Usage:
    python -m scripts.ods.inspect_ods
    python -m scripts.ods.inspect_ods --dt 2026-12-23
"""

from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path

import duckdb

from scripts.utils.io_logger import INGEST_LOG_PATH, ODS_DIR, today_str


def inspect_hdb(dt: str) -> None:
    p = ODS_DIR / "sg_hdb" / "resale_flat_prices" / f"dt={dt}" / "raw.parquet"
    print("\n=== 1. sg_hdb/resale_flat_prices ===")
    if not p.exists():
        print(f"Missing: {p}")
        return
    con = duckdb.connect(":memory:")
    sql_p = p.as_posix().replace("'", "''")
    cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{sql_p}')").fetchall()]
    cnt, min_m, max_m = con.execute(
        f"SELECT COUNT(*), MIN(month), MAX(month) FROM read_parquet('{sql_p}')"
    ).fetchone()
    sample = con.execute(f"SELECT * FROM read_parquet('{sql_p}') LIMIT 1").fetchone()
    con.close()
    print(f"Rows: {cnt:,} | Month range: {min_m} ~ {max_m}")
    print(f"Columns ({len(cols)}): {cols}")
    print(f"Sample: {dict(zip(cols, sample))}")


def inspect_ura(dt: str) -> None:
    cases = [
        ("2. sg_ura/pmi_resi_transaction (batch=1)", ODS_DIR / "sg_ura" / "pmi_resi_transaction" / f"dt={dt}" / "batch=1.json.gz", "transaction"),
        ("3. sg_ura/pmi_resi_rental_median", ODS_DIR / "sg_ura" / "pmi_resi_rental_median" / f"dt={dt}" / "raw.json.gz", "rentalMedian"),
        ("4. sg_ura/pmi_resi_pipeline", ODS_DIR / "sg_ura" / "pmi_resi_pipeline" / f"dt={dt}" / "raw.json.gz", None),
    ]
    # Also find the latest ref_period under pmi_resi_rental
    rental_root = ODS_DIR / "sg_ura" / "pmi_resi_rental"
    if rental_root.exists():
        rental_files = sorted(rental_root.glob(f"ref_period=*/dt={dt}/raw.json.gz"), reverse=True)
        if rental_files:
            cases.insert(1, (f"2b. sg_ura/pmi_resi_rental ({rental_files[0].parts[-3]})", rental_files[0], "rental"))

    for label, fp, nested in cases:
        print(f"\n=== {label} ===")
        if not fp.exists():
            print(f"Missing: {fp}")
            continue
        with gzip.open(fp, "rt", encoding="utf-8") as f:
            obj = json.load(f)
        res = obj.get("Result") or []
        item0 = res[0] if res else {}
        print(f"Top-level items: {len(res):,} | Top keys: {list(item0.keys())}")
        if nested and isinstance(item0.get(nested), list) and item0[nested]:
            print(f"Nested [{nested}] keys: {list(item0[nested][0].keys())}")
            print(f"Nested sample: {item0[nested][0]}")
        else:
            print(f"Sample: {item0}")

    # Full transaction date range across batches 1..4
    txn_dir = ODS_DIR / "sg_ura" / "pmi_resi_transaction" / f"dt={dt}"
    if txn_dir.exists():
        dates: list[str] = []
        proj_set: set[str] = set()
        for b in (1, 2, 3, 4):
            bf = txn_dir / f"batch={b}.json.gz"
            if not bf.exists():
                continue
            with gzip.open(bf, "rt", encoding="utf-8") as f:
                for proj in json.load(f).get("Result") or []:
                    proj_set.add(proj.get("project", ""))
                    for t in proj.get("transaction") or []:
                        d = str(t.get("contractDate", ""))
                        if len(d) == 4 and d.isdigit():
                            dates.append(f"20{d[2:]}-{d[:2]}")
        if dates:
            print(
                f"\n=== URA Transaction Full Coverage (batch 1..4) ===\n"
                f"Distinct projects: {len(proj_set):,} | Total txns: {len(dates):,} | "
                f"ContractDate range: {min(dates)} ~ {max(dates)}"
            )


def inspect_jp(dt: str) -> None:
    print("\n=== 5. jp_mlit/xit002_cities ===")
    cities_dir = ODS_DIR / "jp_mlit" / "xit002_cities" / f"dt={dt}"
    if not cities_dir.exists():
        print(f"No Japan city master files for dt={dt} yet (awaiting MLIT_API_KEY or first run).")
    else:
        city_files = sorted(cities_dir.glob("area=*.json.gz"))
        total_cities = 0
        for cf in city_files:
            with gzip.open(cf, "rt", encoding="utf-8") as f:
                data = json.load(f).get("data") or []
            total_cities += len(data)
            print(f"  {cf.name}: {len(data):,} municipalities")
        print(f"Total municipalities loaded: {total_cities:,}")

    print("\n=== 6. jp_mlit/xit001_transactions ===")
    txn_root = ODS_DIR / "jp_mlit" / "xit001_transactions"
    if not txn_root.exists():
        print("No Japan XIT001 transaction files yet.")
        return
    txn_files = sorted(txn_root.glob(f"year=*/quarter=*/area=*/dt={dt}.json.gz"))
    if not txn_files:
        # Fallback: show latest across any dt
        txn_files = sorted(txn_root.glob("year=*/quarter=*/area=*/dt=*.json.gz"))
    if not txn_files:
        print("No Japan XIT001 transaction files found.")
        return

    total_rows = 0
    periods: set[str] = set()
    sample_row = None
    for tf in txn_files:
        with gzip.open(tf, "rt", encoding="utf-8") as f:
            data = json.load(f).get("data") or []
        total_rows += len(data)
        if data:
            if sample_row is None:
                sample_row = data[0]
            for r in data:
                if r.get("Period"):
                    periods.add(str(r["Period"]))
    print(f"Files: {len(txn_files)} | Total records: {total_rows:,} | Distinct periods: {len(periods)}")
    if sample_row:
        print(f"Keys ({len(sample_row)}): {list(sample_row.keys())}")
        print(f"Sample: {sample_row}")


def inspect_log() -> None:
    print("\n=== Audit Log (data/_meta/ingest_log.jsonl) ===")
    if not INGEST_LOG_PATH.exists():
        print("No ingest_log.jsonl found.")
        return
    lines = INGEST_LOG_PATH.read_text(encoding="utf-8").strip().splitlines()
    print(f"Total log entries: {len(lines)}")
    if lines:
        print(f"Latest entry: {lines[-1]}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect local ODS snapshots (SG + JP).")
    parser.add_argument("--dt", default=today_str(), help="Partition date YYYY-MM-DD (default: today)")
    args = parser.parse_args()
    inspect_hdb(args.dt)
    inspect_ura(args.dt)
    inspect_jp(args.dt)
    inspect_log()


if __name__ == "__main__":
    main()
