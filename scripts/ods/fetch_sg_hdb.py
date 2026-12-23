"""Fetch Singapore HDB Resale Flat Prices (Jan-2017 onwards) from data.gov.sg into local ODS.

Usage:
    python -m scripts.ods.fetch_sg_hdb
    python -m scripts.ods.fetch_sg_hdb --dt 2026-12-23 --force
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from scripts.utils.io_logger import (
    ODS_DIR,
    append_ingest_log,
    csv_bytes_to_parquet,
    get_http_session,
    get_latest_success_sha256,
    today_str,
)

HDB_DATASET_ID = "d_8b84c4ee58e3cfc0ece0d773c8ca6abc"
API_BASE = "https://api-open.data.gov.sg/v1/public/api/datasets"


def download_hdb_csv_bytes(dataset_id: str = HDB_DATASET_ID, timeout_sec: int = 120) -> bytes:
    """Use data.gov.sg v1 initiate-download + poll-download to fetch the full CSV."""
    session = get_http_session()

    init_url = f"{API_BASE}/{dataset_id}/initiate-download"
    resp = session.get(init_url, timeout=30)
    resp.raise_for_status()
    init_json = resp.json()

    # Sometimes initiate-download already returns a direct URL in data.url
    data_obj = init_json.get("data") or {}
    download_url = data_obj.get("url")

    poll_url = f"{API_BASE}/{dataset_id}/poll-download"
    deadline = time.time() + timeout_sec
    while not download_url:
        if time.time() > deadline:
            raise TimeoutError(f"Timed out waiting for data.gov.sg poll-download ({dataset_id})")
        time.sleep(2)
        poll_resp = session.get(poll_url, timeout=30)
        poll_resp.raise_for_status()
        poll_json = poll_resp.json()
        poll_data = poll_json.get("data") or {}
        status = (poll_data.get("status") or "").upper()
        download_url = poll_data.get("url")
        if download_url:
            break
        if status == "FAILED":
            raise RuntimeError(f"data.gov.sg download generation failed: {poll_json}")

    csv_resp = session.get(download_url, timeout=120)
    csv_resp.raise_for_status()
    return csv_resp.content


def run(dt: str, force: bool = False, skip_unchanged: bool = True) -> dict:
    """Fetch HDB resale dataset and persist as lossless Parquet in ODS."""
    out_path = ODS_DIR / "sg_hdb" / "resale_flat_prices" / f"dt={dt}" / "raw.parquet"
    partition = f"dt={dt}"

    if out_path.exists() and not force:
        print(f"[SKIP] sg_hdb/resale_flat_prices ({partition}) already exists: {out_path}")
        return {"status": "skipped", "file_path": str(out_path)}

    t0 = time.time()
    try:
        print(f"[INFO] Downloading sg_hdb/resale_flat_prices ({HDB_DATASET_ID}) ...")
        csv_bytes = download_hdb_csv_bytes(HDB_DATASET_ID)
        prev_sha = (
            get_latest_success_sha256(source="sg_hdb", dataset="resale_flat_prices")
            if (skip_unchanged and not force)
            else None
        )
        row_count, size_bytes, sha256, written = csv_bytes_to_parquet(
            csv_bytes, out_path, prev_sha256=prev_sha
        )
        elapsed = time.time() - t0
        if not written:
            entry = append_ingest_log(
                source="sg_hdb",
                dataset="resale_flat_prices",
                partition=partition,
                status="unchanged",
                record_count=0,
                file_path=None,
                file_size_bytes=size_bytes,
                sha256=sha256,
                duration_sec=elapsed,
                extra={"dataset_id": HDB_DATASET_ID},
            )
            print(f"[UNCHANGED] sg_hdb/resale_flat_prices: SHA-256 matches previous snapshot ({elapsed:.1f}s)")
            return entry

        entry = append_ingest_log(
            source="sg_hdb",
            dataset="resale_flat_prices",
            partition=partition,
            status="success",
            record_count=row_count,
            file_path=out_path,
            file_size_bytes=size_bytes,
            sha256=sha256,
            duration_sec=elapsed,
            extra={"dataset_id": HDB_DATASET_ID, "raw_csv_bytes": len(csv_bytes)},
        )
        print(
            f"[OK] sg_hdb/resale_flat_prices: {row_count:,} rows | "
            f"{size_bytes / 1024 / 1024:.2f} MB Parquet | {elapsed:.1f}s"
        )
        return entry
    except Exception as exc:
        elapsed = time.time() - t0
        append_ingest_log(
            source="sg_hdb",
            dataset="resale_flat_prices",
            partition=partition,
            status="error",
            record_count=0,
            file_path=None,
            duration_sec=elapsed,
            error=str(exc),
        )
        print(f"[ERROR] sg_hdb/resale_flat_prices failed: {exc}", file=sys.stderr)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch Singapore HDB Resale Flat Prices to ODS.")
    parser.add_argument("--dt", default=today_str(), help="Partition date YYYY-MM-DD (default: today)")
    parser.add_argument("--force", action="store_true", help="Overwrite existing partition file")
    args = parser.parse_args()
    run(dt=args.dt, force=args.force)


if __name__ == "__main__":
    main()
