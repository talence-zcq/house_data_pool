"""Fetch Japan MLIT Real Estate Information Library (不動産情報ライブラリ) datasets to local ODS.

Endpoints supported:
  - XIT002: Municipalities list per prefecture (city master / DIM source)
  - XIT001: Real estate transaction & contract prices per (year, quarter, area)

Key MLIT API nuances handled cleanly:
  - Auth via HTTP header `Ocp-Apim-Subscription-Key: <MLIT_API_KEY>`
  - HTTP 404 on XIT001/XIT002 means "no records for this filter" (logged as empty, not crash)
  - Gzip-compressed JSON payloads safely decoded
  - Polite delay & automatic retry on 429 / 5xx

Usage:
    # Preview planned requests without calling API (works before MLIT_API_KEY arrives)
    python -m scripts.ods.fetch_jp_mlit --dry-run

    # Default: Tokyo (13) + Osaka (27), last 5 years (e.g. 2022..2026)
    python -m scripts.ods.fetch_jp_mlit

    # Custom prefectures & year range (e.g. Tokyo, Osaka, Kyoto, Fukuoka)
    python -m scripts.ods.fetch_jp_mlit --areas 13 27 26 40 --start-year 2021 --end-year 2026
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from scripts.utils.io_logger import (
    ODS_DIR,
    append_ingest_log,
    get_http_session,
    load_project_env,
    today_str,
    write_json_gz,
)

MLIT_BASE_URL = "https://www.reinfolib.mlit.go.jp/ex-api/external"
XIT001_URL = f"{MLIT_BASE_URL}/XIT001"
XIT002_URL = f"{MLIT_BASE_URL}/XIT002"

ALL_DATASETS = ("xit002_cities", "xit001_transactions")

# Common prefectures popular with Chinese buyers / high liquidity
PREFECTURE_NAMES: dict[str, str] = {
    "01": "北海道 (Hokkaido)",
    "11": "埼玉県 (Saitama)",
    "12": "千葉県 (Chiba)",
    "13": "東京都 (Tokyo)",
    "14": "神奈川県 (Kanagawa)",
    "23": "愛知県 (Aichi)",
    "26": "京都府 (Kyoto)",
    "27": "大阪府 (Osaka)",
    "28": "兵庫県 (Hyogo)",
    "40": "福岡県 (Fukuoka)",
    "47": "沖縄県 (Okinawa)",
}

DEFAULT_AREAS = ("13", "27")  # Tokyo + Osaka


def normalize_area_code(code: str) -> str:
    """Normalize prefecture code to 2-digit zero-padded string (e.g. '13', '01')."""
    cleaned = code.strip()
    if not cleaned.isdigit() or not (1 <= int(cleaned) <= 47):
        raise ValueError(f"Invalid Japan prefecture code: {code!r} (expected 01..47)")
    return f"{int(cleaned):02d}"


def decode_json_response(resp: Any) -> dict[str, Any]:
    """Decode JSON safely, handling raw gzip bytes if not auto-decompressed."""
    try:
        return resp.json()
    except Exception:
        raw = resp.content
        if raw[:2] == b"\x1f\x8b":
            return json.loads(gzip.decompress(raw).decode("utf-8"))
        raise


class MlitClient:
    """Minimal authenticated client for Japan MLIT Real Estate Information Library API."""

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self.session = get_http_session(retries=4, backoff_factor=1.5)
        self.session.headers.update(
            {
                "Ocp-Apim-Subscription-Key": self.api_key,
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
            }
        )

    def get(self, url: str, params: dict[str, Any]) -> tuple[int, dict[str, Any] | None]:
        """Perform GET request. Returns (status_code, json_payload_or_None_on_404)."""
        resp = self.session.get(url, params=params, timeout=60)
        if resp.status_code == 404:
            # MLIT XIT001/XIT002 return HTTP 404 when no matching records exist
            return 404, None
        if resp.status_code in (401, 403):
            raise PermissionError(
                f"MLIT API auth failed (HTTP {resp.status_code}). "
                "Please verify MLIT_API_KEY in .env is active and approved."
            )
        resp.raise_for_status()
        return resp.status_code, decode_json_response(resp)


def sync_cities(
    client: MlitClient | None,
    areas: tuple[str, ...],
    dt: str,
    language: str = "ja",
    force: bool = False,
    dry_run: bool = False,
    delay: float = 0.8,
    ods_dir: Path = ODS_DIR,
) -> list[dict[str, Any]]:
    """Sync XIT002 municipality code tables per prefecture."""
    results: list[dict[str, Any]] = []
    for area in areas:
        out_path = ods_dir / "jp_mlit" / "xit002_cities" / f"dt={dt}" / f"area={area}.json.gz"
        partition = f"dt={dt}/area={area}"
        label = PREFECTURE_NAMES.get(area, f"area={area}")

        if dry_run:
            exists_tag = "exists (would skip)" if (out_path.exists() and not force) else "would fetch"
            print(f"[DRY-RUN] XIT002 area={area} ({label}) -> {out_path} [{exists_tag}]")
            continue

        if out_path.exists() and not force:
            print(f"[SKIP] jp_mlit/xit002_cities ({partition}) already exists")
            continue

        assert client is not None
        t0 = time.time()
        try:
            status_code, payload = client.get(XIT002_URL, {"area": area, "language": language})
            elapsed = time.time() - t0
            if status_code == 404 or not payload or not payload.get("data"):
                entry = append_ingest_log(
                    source="jp_mlit",
                    dataset="xit002_cities",
                    partition=partition,
                    status="empty",
                    record_count=0,
                    file_path=None,
                    duration_sec=elapsed,
                    extra={"area": area, "http_status": status_code},
                )
                print(f"[INFO] jp_mlit/xit002_cities area={area} ({label}): empty (HTTP {status_code})")
                results.append(entry)
            else:
                records = payload.get("data") or []
                size_bytes, sha256, _ = write_json_gz(out_path, payload)
                entry = append_ingest_log(
                    source="jp_mlit",
                    dataset="xit002_cities",
                    partition=partition,
                    status="success",
                    record_count=len(records),
                    file_path=out_path,
                    file_size_bytes=size_bytes,
                    sha256=sha256,
                    duration_sec=elapsed,
                    extra={"area": area, "language": language},
                )
                print(
                    f"[OK] jp_mlit/xit002_cities area={area} ({label}): "
                    f"{len(records):,} municipalities | {size_bytes / 1024:.1f} KB | {elapsed:.1f}s"
                )
                results.append(entry)
        except Exception as exc:
            elapsed = time.time() - t0
            append_ingest_log(
                source="jp_mlit",
                dataset="xit002_cities",
                partition=partition,
                status="error",
                record_count=0,
                file_path=None,
                duration_sec=elapsed,
                extra={"area": area},
                error=str(exc),
            )
            print(f"[ERROR] jp_mlit/xit002_cities area={area}: {exc}", file=sys.stderr)
            raise
        if delay > 0:
            time.sleep(delay)
    return results


def recent_year_quarters(n: int = 2, ref_dt: datetime | None = None) -> list[tuple[int, int]]:
    """Return latest N (year, quarter) tuples for incremental Lookback probing."""
    now = ref_dt or datetime.now()
    y, q = now.year, (now.month - 1) // 3 + 1
    out: list[tuple[int, int]] = []
    for _ in range(n):
        out.append((y, q))
        q -= 1
        if q == 0:
            q = 4
            y -= 1
    return out


def sync_transactions(
    client: MlitClient | None,
    areas: tuple[str, ...],
    years: list[int],
    quarters: tuple[int, ...] = (1, 2, 3, 4),
    dt: str = "",
    language: str = "ja",
    price_classification: str | None = None,
    force: bool = False,
    dry_run: bool = False,
    delay: float = 0.8,
    ods_dir: Path = ODS_DIR,
    year_quarter_pairs: list[tuple[int, int]] | None = None,
) -> list[dict[str, Any]]:
    """Sync XIT001 real estate transaction & contract price records."""
    dt = dt or today_str()
    results: list[dict[str, Any]] = []
    now = datetime.now()
    current_year = now.year
    current_quarter = (now.month - 1) // 3 + 1

    pairs = year_quarter_pairs if year_quarter_pairs is not None else [
        (y, q)
        for y in years
        for q in quarters
        if not (y > current_year or (y == current_year and q > current_quarter))
    ]

    for area in areas:
        label = PREFECTURE_NAMES.get(area, f"area={area}")
        for year, quarter in pairs:
            if year > current_year or (year == current_year and quarter > current_quarter):
                continue

            out_path = (
                ods_dir
                / "jp_mlit"
                / "xit001_transactions"
                / f"year={year}"
                / f"quarter={quarter}"
                / f"area={area}"
                / f"dt={dt}.json.gz"
            )
            partition = f"year={year}/quarter={quarter}/area={area}/dt={dt}"

            if dry_run:
                exists_tag = "exists (would skip)" if (out_path.exists() and not force) else "would fetch"
                print(f"[DRY-RUN] XIT001 {year}Q{quarter} area={area} ({label}) -> {out_path} [{exists_tag}]")
                continue

            if out_path.exists() and not force:
                print(f"[SKIP] jp_mlit/xit001_transactions ({partition}) already exists")
                continue

            assert client is not None
            params: dict[str, Any] = {
                "year": str(year),
                "quarter": str(quarter),
                "area": area,
                "language": language,
            }
            if price_classification:
                params["priceClassification"] = price_classification

            t0 = time.time()
            try:
                status_code, payload = client.get(XIT001_URL, params)
                elapsed = time.time() - t0
                if status_code == 404 or not payload or not payload.get("data"):
                    entry = append_ingest_log(
                        source="jp_mlit",
                        dataset="xit001_transactions",
                        partition=partition,
                        status="empty",
                        record_count=0,
                        file_path=None,
                        duration_sec=elapsed,
                        extra={"area": area, "year": year, "quarter": quarter, "http_status": status_code},
                    )
                    print(
                        f"[INFO] jp_mlit/xit001_transactions {year}Q{quarter} area={area}: "
                        f"0 records / HTTP {status_code} (not yet published or empty)"
                    )
                    results.append(entry)
                else:
                    records = payload.get("data") or []
                    size_bytes, sha256, _ = write_json_gz(out_path, payload)
                    entry = append_ingest_log(
                        source="jp_mlit",
                        dataset="xit001_transactions",
                        partition=partition,
                        status="success",
                        record_count=len(records),
                        file_path=out_path,
                        file_size_bytes=size_bytes,
                        sha256=sha256,
                        duration_sec=elapsed,
                        extra={
                            "area": area,
                            "year": year,
                            "quarter": quarter,
                            "language": language,
                            "priceClassification": price_classification or "all",
                        },
                    )
                    print(
                        f"[OK] jp_mlit/xit001_transactions {year}Q{quarter} area={area} ({label}): "
                        f"{len(records):,} records | {size_bytes / 1024:.1f} KB | {elapsed:.1f}s"
                    )
                    results.append(entry)
            except Exception as exc:
                elapsed = time.time() - t0
                append_ingest_log(
                    source="jp_mlit",
                    dataset="xit001_transactions",
                    partition=partition,
                    status="error",
                    record_count=0,
                    file_path=None,
                    duration_sec=elapsed,
                    extra={"area": area, "year": year, "quarter": quarter},
                    error=str(exc),
                )
                print(
                    f"[ERROR] jp_mlit/xit001_transactions {year}Q{quarter} area={area}: {exc}",
                    file=sys.stderr,
                )
                raise

            if delay > 0:
                time.sleep(delay)
    return results


def run(
    dt: str,
    datasets: tuple[str, ...] = ALL_DATASETS,
    areas: tuple[str, ...] = DEFAULT_AREAS,
    start_year: int | None = None,
    end_year: int | None = None,
    quarters: tuple[int, ...] = (1, 2, 3, 4),
    lookback_quarters: int | None = None,
    language: str = "ja",
    price_classification: str | None = None,
    force: bool = False,
    dry_run: bool = False,
    delay: float = 0.8,
) -> list[dict[str, Any]]:
    norm_areas = tuple(normalize_area_code(a) for a in areas)
    cur_year = datetime.now().year
    y_end = end_year or cur_year
    y_start = start_year or (y_end - 4)  # Default: 5 calendar years (aligned with URA)
    if y_start > y_end:
        raise ValueError(f"start_year ({y_start}) cannot be greater than end_year ({y_end})")
    years = list(range(y_start, y_end + 1))
    yq_pairs = recent_year_quarters(lookback_quarters) if lookback_quarters else None

    client: MlitClient | None = None
    if not dry_run:
        load_project_env()
        api_key = os.getenv("MLIT_API_KEY", "").strip()
        if not api_key:
            raise ValueError(
                "Missing MLIT_API_KEY in .env.\n"
                "Apply for a free key at https://www.reinfolib.mlit.go.jp/api/request/ "
                "(approx. 5 business days), then add MLIT_API_KEY=<your_key> to .env.\n"
                "Tip: Run with --dry-run to preview planned partitions without a key."
            )
        client = MlitClient(api_key)

    summary: list[dict[str, Any]] = []
    if "xit002_cities" in datasets:
        summary.extend(
            sync_cities(client, norm_areas, dt=dt, language=language, force=force, dry_run=dry_run, delay=delay)
        )
    if "xit001_transactions" in datasets:
        summary.extend(
            sync_transactions(
                client,
                norm_areas,
                years=years,
                quarters=quarters,
                dt=dt,
                language=language,
                price_classification=price_classification,
                force=force,
                dry_run=dry_run,
                delay=delay,
                year_quarter_pairs=yq_pairs,
            )
        )
    return summary


def main() -> None:
    cur_year = datetime.now().year
    parser = argparse.ArgumentParser(description="Fetch Japan MLIT Real Estate datasets to local ODS.")
    parser.add_argument("--dt", default=today_str(), help="Partition date YYYY-MM-DD (default: today)")
    parser.add_argument(
        "--datasets",
        nargs="+",
        choices=ALL_DATASETS,
        default=list(ALL_DATASETS),
        help="Datasets to sync (default: xit002_cities xit001_transactions)",
    )
    parser.add_argument(
        "--areas",
        nargs="+",
        default=list(DEFAULT_AREAS),
        help="Japan 2-digit prefecture codes (default: 13 27 = Tokyo & Osaka)",
    )
    parser.add_argument(
        "--start-year",
        type=int,
        default=cur_year - 4,
        help=f"First year to pull for XIT001 (default: {cur_year - 4}, min 2005)",
    )
    parser.add_argument(
        "--end-year",
        type=int,
        default=cur_year,
        help=f"Last year to pull for XIT001 (default: {cur_year})",
    )
    parser.add_argument(
        "--quarters",
        nargs="+",
        type=int,
        choices=(1, 2, 3, 4),
        default=[1, 2, 3, 4],
        help="Quarters to pull (default: 1 2 3 4)",
    )
    parser.add_argument(
        "--lookback-quarters",
        type=int,
        default=None,
        help="Incremental mode: only probe the latest N quarters (e.g. 2 = current + previous quarter)",
    )
    parser.add_argument("--language", choices=("ja", "en"), default="ja", help="API language (default: ja)")
    parser.add_argument(
        "--price-classification",
        choices=("01", "02"),
        default=None,
        help="Optional MLIT priceClassification: 01=trade only, 02=contract only (default: both)",
    )
    parser.add_argument("--delay", type=float, default=0.8, help="Polite delay in seconds between requests (default: 0.8)")
    parser.add_argument("--force", action="store_true", help="Overwrite existing partition files")
    parser.add_argument("--dry-run", action="store_true", help="Print planned requests without calling MLIT API")
    args = parser.parse_args()

    run(
        dt=args.dt,
        datasets=tuple(args.datasets),
        areas=tuple(args.areas),
        start_year=args.start_year,
        end_year=args.end_year,
        quarters=tuple(args.quarters),
        lookback_quarters=args.lookback_quarters,
        language=args.language,
        price_classification=args.price_classification,
        force=args.force,
        dry_run=args.dry_run,
        delay=args.delay,
    )


if __name__ == "__main__":
    main()
