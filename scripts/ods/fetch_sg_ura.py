"""Fetch Singapore URA Private Residential datasets (v1 API) into local ODS.

Datasets supported:
  - pmi_resi_transaction    (batch=1..4; rolling ~5 years of private property caveats)
  - pmi_resi_rental         (refPeriod=yyQq; rolling ~3 years of rental contracts)
  - pmi_resi_rental_median  (project-level median rentals)
  - pmi_resi_pipeline       (future private residential supply pipeline)

Usage:
    python -m scripts.ods.fetch_sg_ura
    python -m scripts.ods.fetch_sg_ura --datasets pmi_resi_transaction pmi_resi_pipeline
    python -m scripts.ods.fetch_sg_ura --rental-quarters 12 --force
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime
from typing import Any

from scripts.utils.io_logger import (
    ODS_DIR,
    append_ingest_log,
    get_http_session,
    get_latest_success_sha256,
    load_project_env,
    today_str,
    write_json_gz,
)

URA_TOKEN_URL = "https://eservice.ura.gov.sg/uraDataService/insertNewToken/v1"
URA_INVOKE_URL = "https://eservice.ura.gov.sg/uraDataService/invokeUraDS/v1"

ALL_DATASETS = (
    "pmi_resi_transaction",
    "pmi_resi_rental",
    "pmi_resi_rental_median",
    "pmi_resi_pipeline",
)


def recent_quarters(n: int = 12, ref_dt: datetime | None = None) -> list[str]:
    """Generate the latest N quarter codes formatted as yyQq (e.g., '26q3', '26q2').

    Starts from the previous completed quarter relative to ref_dt so we don't query
    an unreleased future quarter, plus includes the current quarter as the first candidate.
    """
    now = ref_dt or datetime.now()
    year = now.year
    quarter = (now.month - 1) // 3 + 1

    periods: list[str] = []
    for _ in range(n):
        periods.append(f"{year % 100:02d}q{quarter}")
        quarter -= 1
        if quarter == 0:
            quarter = 4
            year -= 1
    return periods


class UraClient:
    """Minimal authenticated client for URA Data Service v1 API."""

    def __init__(self, access_key: str) -> None:
        self.access_key = access_key
        self.session = get_http_session()
        self.token: str | None = None

    def fetch_token(self) -> str:
        resp = self.session.get(
            URA_TOKEN_URL,
            headers={"AccessKey": self.access_key},
            timeout=30,
        )
        resp.raise_for_status()
        body = resp.json()
        if body.get("Status") != "Success" or not body.get("Result"):
            raise RuntimeError(f"URA token request failed: Status={body.get('Status')}, Message={body.get('Message')}")
        self.token = str(body["Result"])
        return self.token

    def invoke(self, service: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.token:
            self.fetch_token()
        query = {"service": service}
        if params:
            query.update(params)
        resp = self.session.get(
            URA_INVOKE_URL,
            headers={"AccessKey": self.access_key, "Token": self.token},
            params=query,
            timeout=60,
        )
        resp.raise_for_status()
        body = resp.json()
        if body.get("Status") != "Success":
            raise RuntimeError(
                f"URA invoke failed for {service} {params}: "
                f"Status={body.get('Status')}, Message={body.get('Message')}"
            )
        return body


def count_nested_records(result: Any, nested_key: str | None) -> tuple[int, int]:
    """Return (top_level_count, leaf_record_count) for URA Result arrays."""
    if not isinstance(result, list):
        return (0, 0)
    top = len(result)
    if not nested_key:
        return (top, top)
    leaf = 0
    for item in result:
        if isinstance(item, dict) and isinstance(item.get(nested_key), list):
            leaf += len(item[nested_key])
    return (top, leaf)


def sync_transactions(client: UraClient, dt: str, force: bool, skip_unchanged: bool = True) -> list[dict]:
    results = []
    for batch in (1, 2, 3, 4):
        out_path = ODS_DIR / "sg_ura" / "pmi_resi_transaction" / f"dt={dt}" / f"batch={batch}.json.gz"
        partition = f"dt={dt}/batch={batch}"
        if out_path.exists() and not force:
            print(f"[SKIP] sg_ura/pmi_resi_transaction ({partition}) already exists")
            continue

        t0 = time.time()
        try:
            payload = client.invoke("PMI_Resi_Transaction", {"batch": batch})
            projects, txns = count_nested_records(payload.get("Result"), "transaction")
            prev_sha = (
                get_latest_success_sha256(
                    source="sg_ura",
                    dataset="pmi_resi_transaction",
                    match_extra={"batch": batch},
                )
                if (skip_unchanged and not force)
                else None
            )
            size_bytes, sha256, written = write_json_gz(out_path, payload, prev_sha256=prev_sha)
            elapsed = time.time() - t0
            if not written:
                entry = append_ingest_log(
                    source="sg_ura",
                    dataset="pmi_resi_transaction",
                    partition=partition,
                    status="unchanged",
                    record_count=txns,
                    file_path=None,
                    file_size_bytes=size_bytes,
                    sha256=sha256,
                    duration_sec=elapsed,
                    extra={"batch": batch, "project_count": projects},
                )
                print(f"[UNCHANGED] sg_ura/pmi_resi_transaction batch={batch} ({elapsed:.1f}s)")
                results.append(entry)
                time.sleep(0.5)
                continue

            entry = append_ingest_log(
                source="sg_ura",
                dataset="pmi_resi_transaction",
                partition=partition,
                status="success",
                record_count=txns,
                file_path=out_path,
                file_size_bytes=size_bytes,
                sha256=sha256,
                duration_sec=elapsed,
                extra={"batch": batch, "project_count": projects},
            )
            print(
                f"[OK] sg_ura/pmi_resi_transaction batch={batch}: "
                f"{projects:,} projects / {txns:,} txns | {size_bytes / 1024:.1f} KB | {elapsed:.1f}s"
            )
            results.append(entry)
        except Exception as exc:
            elapsed = time.time() - t0
            append_ingest_log(
                source="sg_ura",
                dataset="pmi_resi_transaction",
                partition=partition,
                status="error",
                record_count=0,
                file_path=None,
                duration_sec=elapsed,
                error=str(exc),
            )
            print(f"[ERROR] sg_ura/pmi_resi_transaction batch={batch}: {exc}", file=sys.stderr)
            raise
        time.sleep(0.5)
    return results


def sync_rentals(client: UraClient, dt: str, quarters: int, force: bool, skip_unchanged: bool = True) -> list[dict]:
    results = []
    periods = recent_quarters(quarters)
    for rp in periods:
        out_path = ODS_DIR / "sg_ura" / "pmi_resi_rental" / f"ref_period={rp}" / f"dt={dt}" / "raw.json.gz"
        partition = f"ref_period={rp}/dt={dt}"
        if out_path.exists() and not force:
            print(f"[SKIP] sg_ura/pmi_resi_rental ({partition}) already exists")
            continue

        t0 = time.time()
        try:
            payload = client.invoke("PMI_Resi_Rental", {"refPeriod": rp})
            projects, rentals = count_nested_records(payload.get("Result"), "rental")
            if projects == 0:
                print(f"[INFO] sg_ura/pmi_resi_rental refPeriod={rp}: 0 records (not published or out of window), skipped write")
                append_ingest_log(
                    source="sg_ura",
                    dataset="pmi_resi_rental",
                    partition=partition,
                    status="empty",
                    record_count=0,
                    file_path=None,
                    duration_sec=time.time() - t0,
                    extra={"refPeriod": rp},
                )
                time.sleep(0.3)
                continue

            prev_sha = (
                get_latest_success_sha256(
                    source="sg_ura",
                    dataset="pmi_resi_rental",
                    match_extra={"refPeriod": rp},
                )
                if (skip_unchanged and not force)
                else None
            )
            size_bytes, sha256, written = write_json_gz(out_path, payload, prev_sha256=prev_sha)
            elapsed = time.time() - t0
            if not written:
                entry = append_ingest_log(
                    source="sg_ura",
                    dataset="pmi_resi_rental",
                    partition=partition,
                    status="unchanged",
                    record_count=rentals,
                    file_path=None,
                    file_size_bytes=size_bytes,
                    sha256=sha256,
                    duration_sec=elapsed,
                    extra={"refPeriod": rp, "project_count": projects},
                )
                print(f"[UNCHANGED] sg_ura/pmi_resi_rental refPeriod={rp} ({elapsed:.1f}s)")
                results.append(entry)
                time.sleep(0.5)
                continue

            entry = append_ingest_log(
                source="sg_ura",
                dataset="pmi_resi_rental",
                partition=partition,
                status="success",
                record_count=rentals,
                file_path=out_path,
                file_size_bytes=size_bytes,
                sha256=sha256,
                duration_sec=elapsed,
                extra={"refPeriod": rp, "project_count": projects},
            )
            print(
                f"[OK] sg_ura/pmi_resi_rental refPeriod={rp}: "
                f"{projects:,} projects / {rentals:,} contracts | {size_bytes / 1024:.1f} KB | {elapsed:.1f}s"
            )
            results.append(entry)
        except Exception as exc:
            elapsed = time.time() - t0
            append_ingest_log(
                source="sg_ura",
                dataset="pmi_resi_rental",
                partition=partition,
                status="error",
                record_count=0,
                file_path=None,
                duration_sec=elapsed,
                extra={"refPeriod": rp},
                error=str(exc),
            )
            print(f"[WARN] sg_ura/pmi_resi_rental refPeriod={rp} failed: {exc}", file=sys.stderr)
        time.sleep(0.5)
    return results


def sync_single_service(
    client: UraClient,
    dataset: str,
    service: str,
    nested_key: str | None,
    dt: str,
    force: bool,
    skip_unchanged: bool = True,
) -> dict | None:
    out_path = ODS_DIR / "sg_ura" / dataset / f"dt={dt}" / "raw.json.gz"
    partition = f"dt={dt}"
    if out_path.exists() and not force:
        print(f"[SKIP] sg_ura/{dataset} ({partition}) already exists")
        return None

    t0 = time.time()
    try:
        payload = client.invoke(service)
        top_count, leaf_count = count_nested_records(payload.get("Result"), nested_key)
        prev_sha = (
            get_latest_success_sha256(source="sg_ura", dataset=dataset)
            if (skip_unchanged and not force)
            else None
        )
        size_bytes, sha256, written = write_json_gz(out_path, payload, prev_sha256=prev_sha)
        elapsed = time.time() - t0
        if not written:
            entry = append_ingest_log(
                source="sg_ura",
                dataset=dataset,
                partition=partition,
                status="unchanged",
                record_count=leaf_count,
                file_path=None,
                file_size_bytes=size_bytes,
                sha256=sha256,
                duration_sec=elapsed,
                extra={"top_level_count": top_count},
            )
            print(f"[UNCHANGED] sg_ura/{dataset} ({elapsed:.1f}s)")
            return entry

        entry = append_ingest_log(
            source="sg_ura",
            dataset=dataset,
            partition=partition,
            status="success",
            record_count=leaf_count,
            file_path=out_path,
            file_size_bytes=size_bytes,
            sha256=sha256,
            duration_sec=elapsed,
            extra={"top_level_count": top_count},
        )
        print(
            f"[OK] sg_ura/{dataset}: {top_count:,} items / {leaf_count:,} records | "
            f"{size_bytes / 1024:.1f} KB | {elapsed:.1f}s"
        )
        return entry
    except Exception as exc:
        elapsed = time.time() - t0
        append_ingest_log(
            source="sg_ura",
            dataset=dataset,
            partition=partition,
            status="error",
            record_count=0,
            file_path=None,
            duration_sec=elapsed,
            error=str(exc),
        )
        print(f"[ERROR] sg_ura/{dataset}: {exc}", file=sys.stderr)
        raise


def run(
    dt: str,
    datasets: tuple[str, ...] = ALL_DATASETS,
    rental_quarters: int = 12,
    force: bool = False,
    skip_unchanged: bool = True,
) -> list[dict]:
    load_project_env()
    access_key = os.getenv("URA_ACCESS_KEY", "").strip()
    if not access_key:
        raise ValueError("Missing URA_ACCESS_KEY in .env. Copy .env.example to .env and configure it.")

    client = UraClient(access_key)
    print("[INFO] Requesting URA daily token (v1) ...")
    client.fetch_token()
    print("[OK] URA daily token acquired.")

    summary: list[dict] = []
    if "pmi_resi_transaction" in datasets:
        summary.extend(sync_transactions(client, dt, force, skip_unchanged=skip_unchanged))
    if "pmi_resi_rental" in datasets:
        summary.extend(sync_rentals(client, dt, rental_quarters, force, skip_unchanged=skip_unchanged))
    if "pmi_resi_rental_median" in datasets:
        res = sync_single_service(
            client, "pmi_resi_rental_median", "PMI_Resi_Rental_Median", "rentalMedian", dt, force, skip_unchanged=skip_unchanged
        )
        if res:
            summary.append(res)
    if "pmi_resi_pipeline" in datasets:
        res = sync_single_service(
            client, "pmi_resi_pipeline", "PMI_Resi_Pipeline", None, dt, force, skip_unchanged=skip_unchanged
        )
        if res:
            summary.append(res)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch Singapore URA private residential datasets to ODS.")
    parser.add_argument("--dt", default=today_str(), help="Partition date YYYY-MM-DD (default: today)")
    parser.add_argument(
        "--datasets",
        nargs="+",
        choices=ALL_DATASETS,
        default=list(ALL_DATASETS),
        help="Which URA datasets to sync",
    )
    parser.add_argument(
        "--rental-quarters",
        type=int,
        default=12,
        help="Number of recent quarters to probe for PMI_Resi_Rental (default: 12)",
    )
    parser.add_argument("--force", action="store_true", help="Overwrite existing partition files")
    args = parser.parse_args()
    run(dt=args.dt, datasets=tuple(args.datasets), rental_quarters=args.rental_quarters, force=args.force)


if __name__ == "__main__":
    main()
