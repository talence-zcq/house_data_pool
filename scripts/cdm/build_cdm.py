"""Build the local DuckDB CDM warehouse (DIM + DWD + DWS) from ODS snapshots and bilingual seeds.

Usage:
    python -m scripts.cdm.build_cdm
    python -m scripts.cdm.build_cdm --export-parquet
    python -m scripts.cdm.build_cdm --no-report
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
import tempfile
import time
from pathlib import Path
from typing import Any, Iterable

import duckdb

from scripts.utils.io_logger import DATA_DIR, ODS_DIR, PROJECT_ROOT

SEEDS_DIR = PROJECT_ROOT / "seeds"
SQL_DIR = Path(__file__).resolve().parent / "sql"
CDM_DIR = DATA_DIR / "cdm"
DB_PATH = CDM_DIR / "property_dw.duckdb"
EXPORT_DIR = CDM_DIR / "exports"

DT_PATTERN = re.compile(r"dt=(\d{4}-\d{2}-\d{2})")
RP_PATTERN = re.compile(r"ref_period=([^/\\]+)")


def extract_dt(path: Path) -> str:
    m = DT_PATTERN.search(path.as_posix())
    return m.group(1) if m else "1970-01-01"


def extract_ref_period(path: Path) -> str:
    m = RP_PATTERN.search(path.as_posix())
    return m.group(1) if m else ""


def rel_posix(path: Path) -> str:
    try:
        return path.resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def load_seeds(con: duckdb.DuckDBPyConnection) -> None:
    seed_map = {
        "seed_sg_district": SEEDS_DIR / "dict_sg_district.csv",
        "seed_sg_town": SEEDS_DIR / "dict_sg_town.csv",
        "seed_property_type": SEEDS_DIR / "dict_property_type.csv",
        "seed_sg_enum": SEEDS_DIR / "dict_sg_enum.csv",
        "seed_sg_hot_projects": SEEDS_DIR / "dict_sg_hot_projects.csv",
        "seed_fx_rate": SEEDS_DIR / "dim_fx_rate.csv",
    }
    for tbl, fp in seed_map.items():
        if not fp.exists():
            raise FileNotFoundError(f"Missing required seed CSV: {fp}")
        sql_fp = fp.as_posix().replace("'", "''")
        con.execute(
            f"CREATE OR REPLACE TEMP VIEW {tbl} AS "
            f"SELECT * FROM read_csv_auto('{sql_fp}', header=true, all_varchar=true)"
        )


def stage_hdb(con: duckdb.DuckDBPyConnection) -> int:
    hdb_glob = (ODS_DIR / "sg_hdb" / "resale_flat_prices" / "dt=*" / "raw.parquet").as_posix().replace("'", "''")
    con.execute(
        f"""
        CREATE OR REPLACE TEMP VIEW stg_sg_hdb_resale AS
        SELECT *
        FROM read_parquet('{hdb_glob}', hive_partitioning=true, filename=true)
        """
    )
    return int(con.execute("SELECT COUNT(*) FROM stg_sg_hdb_resale").fetchone()[0])


def _bulk_load_csv_temp(
    con: duckdb.DuckDBPyConnection,
    table_name: str,
    columns: list[str],
    rows: Iterable[tuple[Any, ...]],
) -> int:
    """Bulk-load rows into a DuckDB temp table via vectorized read_csv (30-50x faster than executemany)."""
    with tempfile.NamedTemporaryFile(mode="w", newline="", encoding="utf-8", suffix=".csv", delete=False) as tf:
        tmp_path = Path(tf.name)
        writer = csv.writer(tf)
        writer.writerow(columns)
        count = 0
        for r in rows:
            writer.writerow(["" if v is None else v for v in r])
            count += 1
    try:
        sql_path = tmp_path.as_posix().replace("'", "''")
        if count == 0:
            col_defs = ", ".join(f"{c} VARCHAR" for c in columns)
            con.execute(f"CREATE OR REPLACE TEMP TABLE {table_name} ({col_defs})")
        else:
            con.execute(
                f"""
                CREATE OR REPLACE TEMP TABLE {table_name} AS
                SELECT * FROM read_csv('{sql_path}', header=true, all_varchar=true, nullstr='')
                """
            )
    finally:
        tmp_path.unlink(missing_ok=True)
    return count


def stage_ura_json(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    """Flatten nested URA .json.gz snapshots into DuckDB staging tables via fast vectorized CSV load."""
    counts: dict[str, int] = {}

    # 1. PMI_Resi_Transaction
    def iter_txn():
        txn_files = sorted((ODS_DIR / "sg_ura" / "pmi_resi_transaction").glob("dt=*/batch=*.json.gz"))
        for fp in txn_files:
            ingest_dt = extract_dt(fp)
            rpath = rel_posix(fp)
            with gzip.open(fp, "rt", encoding="utf-8") as f:
                items = json.load(f).get("Result") or []
            for p in items:
                proj, street, ms = p.get("project"), p.get("street"), p.get("marketSegment")
                x, y = p.get("x"), p.get("y")
                for idx, t in enumerate(p.get("transaction") or [], start=1):
                    yield (
                        proj, street, x, y, ms,
                        t.get("area"), t.get("floorRange"), t.get("noOfUnits"), t.get("contractDate"),
                        t.get("typeOfSale"), t.get("price"), t.get("propertyType"), t.get("district"),
                        t.get("typeOfArea"), t.get("tenure"), idx, rpath, ingest_dt,
                    )

    counts["stg_sg_ura_txn"] = _bulk_load_csv_temp(
        con,
        "stg_sg_ura_txn",
        [
            "project", "street", "x", "y", "market_segment",
            "area", "floor_range", "no_of_units", "contract_date",
            "type_of_sale", "price", "property_type", "district",
            "type_of_area", "tenure", "row_seq_in_project",
            "ods_file_path", "ingest_dt",
        ],
        iter_txn(),
    )

    # 2. PMI_Resi_Rental
    def iter_rental():
        rent_files = sorted((ODS_DIR / "sg_ura" / "pmi_resi_rental").glob("ref_period=*/dt=*/raw.json.gz"))
        for fp in rent_files:
            ingest_dt = extract_dt(fp)
            ref_period = extract_ref_period(fp)
            rpath = rel_posix(fp)
            with gzip.open(fp, "rt", encoding="utf-8") as f:
                items = json.load(f).get("Result") or []
            for p in items:
                proj, street, x, y = p.get("project"), p.get("street"), p.get("x"), p.get("y")
                for idx, r in enumerate(p.get("rental") or [], start=1):
                    yield (
                        proj, street, x, y, ref_period,
                        r.get("areaSqm"), r.get("areaSqft"), r.get("leaseDate"), r.get("propertyType"),
                        r.get("district"), r.get("noOfBedRoom"), r.get("rent"), idx, rpath, ingest_dt,
                    )

    counts["stg_sg_ura_rental"] = _bulk_load_csv_temp(
        con,
        "stg_sg_ura_rental",
        [
            "project", "street", "x", "y", "ref_period",
            "area_sqm", "area_sqft", "lease_date", "property_type",
            "district", "no_of_bedroom", "rent", "row_seq_in_project",
            "ods_file_path", "ingest_dt",
        ],
        iter_rental(),
    )

    # 3. PMI_Resi_Rental_Median
    def iter_median():
        med_files = sorted((ODS_DIR / "sg_ura" / "pmi_resi_rental_median").glob("dt=*/raw.json.gz"))
        for fp in med_files:
            ingest_dt = extract_dt(fp)
            rpath = rel_posix(fp)
            with gzip.open(fp, "rt", encoding="utf-8") as f:
                items = json.load(f).get("Result") or []
            for p in items:
                proj, street, x, y = p.get("project"), p.get("street"), p.get("x"), p.get("y")
                for m in p.get("rentalMedian") or []:
                    yield (
                        proj, street, x, y,
                        m.get("refPeriod"), m.get("psf25"), m.get("median"), m.get("psf75"),
                        m.get("district"), rpath, ingest_dt,
                    )

    counts["stg_sg_ura_rental_median"] = _bulk_load_csv_temp(
        con,
        "stg_sg_ura_rental_median",
        [
            "project", "street", "x", "y",
            "ref_period", "psf25", "median", "psf75",
            "district", "ods_file_path", "ingest_dt",
        ],
        iter_median(),
    )

    # 4. PMI_Resi_Pipeline
    def iter_pipeline():
        pipe_files = sorted((ODS_DIR / "sg_ura" / "pmi_resi_pipeline").glob("dt=*/raw.json.gz"))
        for fp in pipe_files:
            ingest_dt = extract_dt(fp)
            rpath = rel_posix(fp)
            with gzip.open(fp, "rt", encoding="utf-8") as f:
                items = json.load(f).get("Result") or []
            for p in items:
                yield (
                    p.get("project"), p.get("street"), p.get("district"), p.get("developerName"),
                    p.get("expectedTOPYear"), p.get("totalUnits"), p.get("noOfCondo"),
                    p.get("noOfApartment"), p.get("noOfTerrace"), p.get("noOfSemiDetached"),
                    p.get("noOfDetachedHouse"), rpath, ingest_dt,
                )

    counts["stg_sg_ura_pipeline"] = _bulk_load_csv_temp(
        con,
        "stg_sg_ura_pipeline",
        [
            "project", "street", "district", "developer_name",
            "expected_top_year", "total_units", "no_of_condo",
            "no_of_apartment", "no_of_terrace", "no_of_semi_detached",
            "no_of_detached_house", "ods_file_path", "ingest_dt",
        ],
        iter_pipeline(),
    )

    return counts


def run_dq_checks(con: duckdb.DuckDBPyConnection) -> None:
    """Run automated data quality assertions on DIM/DWD/DWS tables."""
    print("\n=== Automated Data Quality Checks ===")

    # 1. Primary key uniqueness on dim_sg_property
    dup_prop = con.execute(
        "SELECT COUNT(*) - COUNT(DISTINCT property_key) FROM dim_sg_property"
    ).fetchone()[0]
    assert dup_prop == 0, f"Duplicate property_key in dim_sg_property: {dup_prop}"
    print(f"[PASS] dim_sg_property PK unique (duplicates={dup_prop})")

    # 2. Referential integrity: 100% of SG private txns & HDB txns match dim_sg_property
    orphan_ura = con.execute(
        """
        SELECT COUNT(*) FROM dwd_sg_private_txn t
        LEFT JOIN dim_sg_property p ON t.property_key = p.property_key
        WHERE p.property_key IS NULL
        """
    ).fetchone()[0]
    orphan_hdb = con.execute(
        """
        SELECT COUNT(*) FROM dwd_sg_hdb_resale h
        LEFT JOIN dim_sg_property p ON h.property_key = p.property_key
        WHERE p.property_key IS NULL
        """
    ).fetchone()[0]
    assert orphan_ura == 0 and orphan_hdb == 0, f"Orphan FK keys: ura={orphan_ura}, hdb={orphan_hdb}"
    print(f"[PASS] FK integrity to dim_sg_property (orphan_ura={orphan_ura}, orphan_hdb={orphan_hdb})")

    # 3. Cross-check self-calculated rental PSF vs URA official rental median PSF
    cnt, corr, med_diff = con.execute(
        """
        SELECT
            COUNT(*),
            ROUND(CORR(median_rent_psf_sgd, official_median_rent_psf), 4),
            ROUND(MEDIAN(rent_psf_diff_vs_official_pct), 2)
        FROM dws_sg_property_yield_12m
        WHERE official_median_rent_psf IS NOT NULL
          AND rental_cnt_12m >= 10
        """
    ).fetchone()
    print(
        f"[PASS] Official Rental Median Reconciliation ({cnt:,} active condos): "
        f"Pearson r = {corr} | Median PSF diff = {med_diff}%"
    )
    assert corr is not None and corr > 0.90, f"Unexpectedly low correlation vs URA official median: {corr}"


def print_summary_and_insights(con: duckdb.DuckDBPyConnection) -> None:
    print("\n=== CDM Table Row Counts ===")
    tables = [
        "dim_fx_rate",
        "dim_geo_area",
        "dim_sg_property",
        "dwd_sg_private_txn",
        "dwd_sg_private_rental",
        "dwd_sg_hdb_resale",
        "dwd_sg_rental_median_official",
        "dwd_sg_supply_pipeline",
        "dwd_global_resi_txn",
        "dws_sg_property_yield_12m",
        "dws_sg_district_supply_demand",
        "dws_sg_hdb_town_monthly",
    ]
    for tbl in tables:
        cnt = con.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()[0]
        print(f"  {tbl:<32s} : {cnt:>10,d}")

    print("\n=== Insight 1: 新加坡高流动公寓真实毛租售比 Top 15 (近12月成交>=10 & 租约>=20) ===")
    rows = con.execute(
        """
        SELECT
            display_name_zh,
            district_zh,
            tenure_type_zh,
            txn_cnt_12m,
            rental_cnt_12m,
            median_sale_psf_sgd,
            median_rent_psf_sgd,
            gross_yield_pct,
            official_check_yield_pct
        FROM dws_sg_property_yield_12m
        WHERE txn_cnt_12m >= 10
          AND rental_cnt_12m >= 20
        ORDER BY gross_yield_pct DESC
        LIMIT 15
        """
    ).fetchall()
    for i, r in enumerate(rows, 1):
        print(
            f"  {i:2d}. {r[0]} | {r[1]} | {r[2]} | "
            f"买{r[3]}笔/租{r[4]}笔 | 卖${r[5]}/psf | 租${r[6]}/psf | "
            f"毛租售比 {r[7]}% (官方对账 {r[8]}%)"
        )

    print("\n=== Insight 2: 2026年新加坡百万组屋成交趋势 (按市镇 Top 10) ===")
    hdb_rows = con.execute(
        """
        SELECT
            town_zh,
            SUM(txn_cnt) AS txns_2026,
            SUM(million_dollar_cnt) AS million_cnt_2026,
            ROUND(SUM(million_dollar_cnt) * 100.0 / SUM(txn_cnt), 1) AS million_pct,
            ROUND(MEDIAN(median_price_sgd), 0) AS med_price_sgd,
            ROUND(MAX(max_price_sgd), 0) AS max_price_sgd
        FROM dws_sg_hdb_town_monthly
        WHERE txn_year = 2026
        GROUP BY town_zh
        ORDER BY million_cnt_2026 DESC
        LIMIT 10
        """
    ).fetchall()
    for i, r in enumerate(hdb_rows, 1):
        print(
            f"  {i:2d}. {r[0]:<8s} | 成交 {r[1]:4d} 套 | 百万组屋 {r[2]:3d} 套 ({r[3]:4.1f}%) | "
            f"中位价 SGD {int(r[4]):,} | 最高 SGD {int(r[5]):,}"
        )

    print("\n=== Insight 3: 未来供应管线最密集的 Top 8 邮区 ===")
    dist_rows = con.execute(
        """
        SELECT
            district_zh,
            market_segment,
            txn_cnt_12m,
            pipeline_total_units,
            pipeline_to_annual_sales_ratio,
            median_sale_psf_sgd,
            district_gross_yield_pct
        FROM dws_sg_district_supply_demand
        WHERE pipeline_total_units > 0
        ORDER BY pipeline_total_units DESC
        LIMIT 8
        """
    ).fetchall()
    for i, r in enumerate(dist_rows, 1):
        print(
            f"  {i:2d}. {r[0]} ({r[1]}) | 未来管线 {r[3]:,} 套 | 近12月成交 {r[2]:,} 笔 "
            f"| 供销比 {r[4]}年 | 中位尺价 ${r[5]} | 区域租售比 {r[6]}%"
        )


def export_clean_parquet(con: duckdb.DuckDBPyConnection) -> None:
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    export_tables = [
        "dim_sg_property",
        "dwd_sg_private_txn",
        "dwd_sg_private_rental",
        "dwd_sg_hdb_resale",
        "dwd_global_resi_txn",
        "dws_sg_property_yield_12m",
        "dws_sg_district_supply_demand",
        "dws_sg_hdb_town_monthly",
    ]
    for tbl in export_tables:
        out_fp = (EXPORT_DIR / f"{tbl}.parquet").as_posix().replace("'", "''")
        con.execute(f"COPY (SELECT * FROM {tbl}) TO '{out_fp}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    print(f"\n[OK] Exported {len(export_tables)} CDM Parquet tables to {EXPORT_DIR}")


def build(export_parquet: bool = False, show_report: bool = True) -> None:
    t0 = time.time()
    CDM_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(database=str(DB_PATH))
    try:
        print(f"=== Building DuckDB CDM Warehouse: {DB_PATH} ===")
        load_seeds(con)
        hdb_n = stage_hdb(con)
        ura_counts = stage_ura_json(con)
        print(f"[STAGE] HDB={hdb_n:,} | " + " | ".join(f"{k}={v:,}" for k, v in ura_counts.items()))

        for sql_file in sorted(SQL_DIR.glob("*.sql")):
            t_sql = time.time()
            con.execute(sql_file.read_text(encoding="utf-8"))
            print(f"[SQL OK] {sql_file.name} ({time.time() - t_sql:.2f}s)")

        run_dq_checks(con)
        if export_parquet:
            export_clean_parquet(con)
        if show_report:
            print_summary_and_insights(con)
        print(f"\n=== CDM build completed in {time.time() - t0:.2f}s ===")
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Build DuckDB CDM warehouse from local ODS.")
    parser.add_argument("--export-parquet", action="store_true", help="Export CDM tables to data/cdm/exports/*.parquet")
    parser.add_argument("--no-report", action="store_true", help="Skip printing summary insights")
    args = parser.parse_args()
    build(export_parquet=args.export_parquet, show_report=not args.no_report)


if __name__ == "__main__":
    main()
