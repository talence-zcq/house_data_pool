"""Incremental weekly Singapore data pipeline: ODS sync -> conditional CDM rebuild -> weekly digest metrics JSON.

Designed for both manual runs and unattended scheduled automations:
  1. Syncs Singapore HDB + URA PMI_Resi_Transaction (SHA-256 unchanged skipped).
  2. Automatically includes monthly URA datasets (pmi_resi_rental with Lookback=2 quarters,
     pmi_resi_rental_median, pmi_resi_pipeline) when day >= 16 or --include-monthly is passed.
  3. Rebuilds DuckDB CDM + exports Parquet ONLY if new ODS data landed (or DB missing / --force-cdm).
  4. Extracts crisp weekly analytics & anomaly signals from DuckDB into
     `data/reports/weekly_metrics_<dt>.json` ready for automated WeChat article drafting.

Usage:
    python -m scripts.pipeline.run_sg_weekly
    python -m scripts.pipeline.run_sg_weekly --include-monthly
    python -m scripts.pipeline.run_sg_weekly --force-cdm
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import duckdb

from scripts.cdm import build_cdm
from scripts.ods import fetch_sg_hdb, fetch_sg_ura
from scripts.utils.io_logger import DATA_DIR, today_str

REPORTS_DIR = DATA_DIR / "reports"


def extract_weekly_metrics(db_path: Path, dt: str, sync_events: list[dict[str, Any]], cdm_rebuilt: bool) -> dict[str, Any]:
    """Query DuckDB CDM and return a clean JSON-serializable weekly insights snapshot."""
    con = duckdb.connect(database=str(db_path), read_only=True)
    try:
        # 1. Coverage & DQ snapshot
        ura_min, ura_max, ura_cnt = con.execute(
            "SELECT MIN(txn_ym), MAX(txn_ym), COUNT(*) FROM dwd_sg_private_txn"
        ).fetchone()
        rent_min, rent_max, rent_cnt = con.execute(
            "SELECT MIN(lease_ym), MAX(lease_ym), COUNT(*) FROM dwd_sg_private_rental"
        ).fetchone()
        hdb_min, hdb_max, hdb_cnt = con.execute(
            "SELECT MIN(txn_ym), MAX(txn_ym), COUNT(*) FROM dwd_sg_hdb_resale"
        ).fetchone()
        prop_cnt = con.execute("SELECT COUNT(*) FROM dim_sg_property").fetchone()[0]
        rec_cnt, rec_corr, rec_diff = con.execute(
            """
            SELECT
                COUNT(*),
                ROUND(CORR(median_rent_psf_sgd, official_median_rent_psf), 4),
                ROUND(MEDIAN(rent_psf_diff_vs_official_pct), 2)
            FROM dws_sg_property_yield_12m
            WHERE official_median_rent_psf IS NOT NULL AND rental_cnt_12m >= 10
            """
        ).fetchone()

        # 2. Month-over-Month Private Market Trend (latest 3 months by marketSegment)
        mom_private = con.execute(
            """
            WITH recent_months AS (
                SELECT DISTINCT txn_ym FROM dwd_sg_private_txn ORDER BY txn_ym DESC LIMIT 3
            )
            SELECT
                t.txn_ym,
                t.market_segment_zh,
                COUNT(*) AS txn_cnt,
                ROUND(MEDIAN(t.psf_sgd), 2) AS median_psf_sgd,
                ROUND(MEDIAN(t.unit_price_cny_sqm), 0) AS median_cny_sqm
            FROM dwd_sg_private_txn t
            INNER JOIN recent_months rm ON t.txn_ym = rm.txn_ym
            GROUP BY t.txn_ym, t.market_segment_zh
            ORDER BY t.txn_ym DESC, t.market_segment_zh
            """
        ).fetchall()

        # 3. Top 12 High-Liquidity Condos by Gross Rental Yield (all tenures + freehold subset)
        top_yield_all = con.execute(
            """
            SELECT
                display_name_zh, district_zh, market_segment, tenure_type_zh,
                txn_cnt_12m, rental_cnt_12m,
                median_sale_psf_sgd, median_sale_cny_sqm,
                median_rent_psf_sgd, median_monthly_rent_sgd,
                gross_yield_pct, official_check_yield_pct
            FROM dws_sg_property_yield_12m
            WHERE txn_cnt_12m >= 10 AND rental_cnt_12m >= 20
            ORDER BY gross_yield_pct DESC
            LIMIT 12
            """
        ).fetchall()

        top_yield_freehold = con.execute(
            """
            SELECT
                display_name_zh, district_zh, tenure_type_zh,
                txn_cnt_12m, rental_cnt_12m,
                median_sale_psf_sgd, median_rent_psf_sgd,
                gross_yield_pct, official_check_yield_pct
            FROM dws_sg_property_yield_12m
            WHERE txn_cnt_12m >= 10 AND rental_cnt_12m >= 20
              AND (tenure_type_zh LIKE '永久%' OR tenure_type_zh LIKE '999%')
            ORDER BY gross_yield_pct DESC
            LIMIT 8
            """
        ).fetchall()

        # 4. Latest Month High-Value & Low-PSF Notable Private Transactions
        notable_txns = con.execute(
            """
            WITH latest_m AS (SELECT MAX(txn_ym) AS ym FROM dwd_sg_private_txn)
            SELECT
                p.display_name_zh, t.district_zh, t.tenure_type_zh, t.sale_type_zh,
                t.txn_ym, t.area_sqm, t.price_sgd, t.psf_sgd, t.unit_price_cny_sqm
            FROM dwd_sg_private_txn t
            CROSS JOIN latest_m lm
            LEFT JOIN dim_sg_property p ON t.property_key = p.property_key
            WHERE t.txn_ym = lm.ym
              AND COALESCE(p.is_generic_placeholder, FALSE) = FALSE
            ORDER BY t.price_sgd DESC
            LIMIT 8
            """
        ).fetchall()

        # 5. Latest Year HDB Million-Dollar Town Leaders
        latest_hdb_year = con.execute("SELECT MAX(txn_year) FROM dws_sg_hdb_town_monthly").fetchone()[0]
        hdb_million_leaders = con.execute(
            """
            SELECT
                town_zh,
                SUM(txn_cnt) AS total_txns,
                SUM(million_dollar_cnt) AS million_txns,
                ROUND(SUM(million_dollar_cnt) * 100.0 / SUM(txn_cnt), 1) AS million_share_pct,
                ROUND(MEDIAN(median_price_sgd), 0) AS median_price_sgd,
                ROUND(MAX(max_price_sgd), 0) AS max_price_sgd
            FROM dws_sg_hdb_town_monthly
            WHERE txn_year = ?
            GROUP BY town_zh
            ORDER BY million_txns DESC
            LIMIT 10
            """,
            [latest_hdb_year],
        ).fetchall()

        # 6. Top 8 Supply Pipeline Pressure Districts
        supply_pressure = con.execute(
            """
            SELECT
                district_zh, market_segment, txn_cnt_12m,
                pipeline_total_units, pipeline_to_annual_sales_ratio,
                median_sale_psf_sgd, district_gross_yield_pct
            FROM dws_sg_district_supply_demand
            WHERE pipeline_total_units > 0
            ORDER BY pipeline_total_units DESC
            LIMIT 8
            """
        ).fetchall()

    finally:
        con.close()

    return {
        "run_date": dt,
        "cdm_rebuilt": cdm_rebuilt,
        "sync_events": [
            {
                "source": e.get("source"),
                "dataset": e.get("dataset"),
                "partition": e.get("partition"),
                "status": e.get("status"),
                "record_count": e.get("record_count"),
            }
            for e in sync_events
        ],
        "warehouse_overview": {
            "dim_sg_property_count": prop_cnt,
            "sg_private_txn": {"count": ura_cnt, "range": f"{ura_min} ~ {ura_max}"},
            "sg_private_rental": {"count": rent_cnt, "range": f"{rent_min} ~ {rent_max}"},
            "sg_hdb_resale": {"count": hdb_cnt, "range": f"{hdb_min} ~ {hdb_max}"},
            "official_rental_reconciliation": {
                "condos_matched": rec_cnt,
                "pearson_r": rec_corr,
                "median_diff_pct": rec_diff,
            },
        },
        "private_recent_3m_by_segment": [
            {
                "txn_ym": r[0],
                "market_segment_zh": r[1],
                "txn_cnt": r[2],
                "median_psf_sgd": r[3],
                "median_cny_sqm": r[4],
            }
            for r in mom_private
        ],
        "top_yield_condos_all": [
            {
                "display_name_zh": r[0],
                "district_zh": r[1],
                "market_segment": r[2],
                "tenure_type_zh": r[3],
                "txn_cnt_12m": r[4],
                "rental_cnt_12m": r[5],
                "median_sale_psf_sgd": r[6],
                "median_sale_cny_sqm": r[7],
                "median_rent_psf_sgd": r[8],
                "median_monthly_rent_sgd": r[9],
                "gross_yield_pct": r[10],
                "official_check_yield_pct": r[11],
            }
            for r in top_yield_all
        ],
        "top_yield_condos_freehold": [
            {
                "display_name_zh": r[0],
                "district_zh": r[1],
                "tenure_type_zh": r[2],
                "txn_cnt_12m": r[3],
                "rental_cnt_12m": r[4],
                "median_sale_psf_sgd": r[5],
                "median_rent_psf_sgd": r[6],
                "gross_yield_pct": r[7],
                "official_check_yield_pct": r[8],
            }
            for r in top_yield_freehold
        ],
        "latest_month_top_value_txns": [
            {
                "display_name_zh": r[0],
                "district_zh": r[1],
                "tenure_type_zh": r[2],
                "sale_type_zh": r[3],
                "txn_ym": r[4],
                "area_sqm": r[5],
                "price_sgd": r[6],
                "psf_sgd": r[7],
                "unit_price_cny_sqm": r[8],
            }
            for r in notable_txns
        ],
        "hdb_million_dollar_leaders": {
            "year": latest_hdb_year,
            "towns": [
                {
                    "town_zh": r[0],
                    "total_txns": r[1],
                    "million_txns": r[2],
                    "million_share_pct": r[3],
                    "median_price_sgd": r[4],
                    "max_price_sgd": r[5],
                }
                for r in hdb_million_leaders
            ],
        },
        "district_supply_pressure_top8": [
            {
                "district_zh": r[0],
                "market_segment": r[1],
                "txn_cnt_12m": r[2],
                "pipeline_total_units": r[3],
                "pipeline_to_annual_sales_ratio": r[4],
                "median_sale_psf_sgd": r[5],
                "district_gross_yield_pct": r[6],
            }
            for r in supply_pressure
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run weekly incremental Singapore ODS -> CDM -> Metrics pipeline.")
    parser.add_argument("--dt", default=today_str(), help="Partition date YYYY-MM-DD (default: today)")
    parser.add_argument(
        "--include-monthly",
        action="store_true",
        help="Also check monthly URA rental (Lookback=2q), median, and pipeline",
    )
    parser.add_argument("--force-ods", action="store_true", help="Force re-download ODS even if today partition exists")
    parser.add_argument("--force-cdm", action="store_true", help="Force CDM rebuild even if no ODS changed")
    args = parser.parse_args()

    dt = args.dt
    day_of_month = datetime.strptime(dt, "%Y-%m-%d").day
    run_monthly = args.include_monthly or (day_of_month >= 16 and day_of_month <= 22)

    print(f"=== Weekly SG Pipeline Start | dt={dt} | include_monthly={run_monthly} ===")
    sync_events: list[dict[str, Any]] = []

    hdb_ev = fetch_sg_hdb.run(dt=dt, force=args.force_ods, skip_unchanged=True)
    if hdb_ev:
        sync_events.append(hdb_ev)

    ura_datasets = ["pmi_resi_transaction"]
    if run_monthly:
        ura_datasets.extend(["pmi_resi_rental", "pmi_resi_rental_median", "pmi_resi_pipeline"])

    ura_evs = fetch_sg_ura.run(
        dt=dt,
        datasets=tuple(ura_datasets),
        rental_quarters=2,  # Lookback=2 quarters for incremental runs
        force=args.force_ods,
        skip_unchanged=True,
    )
    sync_events.extend(ura_evs)

    has_new_data = any(e.get("status") == "success" for e in sync_events)
    cdm_rebuilt = False
    if has_new_data or args.force_cdm or not build_cdm.DB_PATH.exists():
        print("[INFO] New ODS data detected (or forced) -> rebuilding DuckDB CDM ...")
        build_cdm.build(export_parquet=True, show_report=False)
        cdm_rebuilt = True
    else:
        print("[INFO] All checked ODS datasets unchanged/skipped -> reusing existing CDM warehouse.")

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    metrics = extract_weekly_metrics(build_cdm.DB_PATH, dt, sync_events, cdm_rebuilt)
    metrics_path = REPORTS_DIR / f"weekly_metrics_{dt}.json"
    metrics_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] Weekly metrics written to: {metrics_path}")
    print("=== Weekly SG Pipeline Finished ===")


if __name__ == "__main__":
    main()
