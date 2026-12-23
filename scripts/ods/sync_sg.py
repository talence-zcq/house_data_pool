"""Unified entrypoint to sync all Singapore ODS sources (HDB + URA).

Usage:
    python -m scripts.ods.sync_sg
    python -m scripts.ods.sync_sg --sources hdb
    python -m scripts.ods.sync_sg --sources ura --rental-quarters 12
"""

from __future__ import annotations

import argparse

from scripts.ods import fetch_sg_hdb, fetch_sg_ura
from scripts.utils.io_logger import today_str


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync Singapore ODS property datasets (HDB + URA).")
    parser.add_argument("--dt", default=today_str(), help="Partition date YYYY-MM-DD (default: today)")
    parser.add_argument(
        "--sources",
        nargs="+",
        choices=("hdb", "ura"),
        default=["hdb", "ura"],
        help="Sources to sync (default: hdb ura)",
    )
    parser.add_argument(
        "--rental-quarters",
        type=int,
        default=12,
        help="Number of recent quarters to probe for URA PMI_Resi_Rental (default: 12)",
    )
    parser.add_argument("--force", action="store_true", help="Overwrite existing partition files")
    args = parser.parse_args()

    print(f"=== Syncing Singapore ODS | dt={args.dt} | sources={args.sources} ===")
    if "hdb" in args.sources:
        fetch_sg_hdb.run(dt=args.dt, force=args.force)
    if "ura" in args.sources:
        fetch_sg_ura.run(dt=args.dt, rental_quarters=args.rental_quarters, force=args.force)
    print("=== Singapore ODS sync finished ===")


if __name__ == "__main__":
    main()
