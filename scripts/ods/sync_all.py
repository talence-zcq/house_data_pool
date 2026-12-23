"""Unified multi-country ODS sync entrypoint (Singapore + Japan).

Usage:
    python -m scripts.ods.sync_all --countries sg jp
    python -m scripts.ods.sync_all --countries jp --jp-areas 13 27 26 --dry-run
"""

from __future__ import annotations

import argparse

from scripts.ods import fetch_jp_mlit, fetch_sg_hdb, fetch_sg_ura
from scripts.utils.io_logger import today_str


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync multi-country ODS property datasets (SG + JP).")
    parser.add_argument("--dt", default=today_str(), help="Partition date YYYY-MM-DD (default: today)")
    parser.add_argument(
        "--countries",
        nargs="+",
        choices=("sg", "jp"),
        default=["sg", "jp"],
        help="Countries to sync (default: sg jp)",
    )
    parser.add_argument(
        "--jp-areas",
        nargs="+",
        default=list(fetch_jp_mlit.DEFAULT_AREAS),
        help="Japan prefecture codes (default: 13 27)",
    )
    parser.add_argument("--jp-start-year", type=int, default=None, help="Japan XIT001 start year")
    parser.add_argument("--jp-end-year", type=int, default=None, help="Japan XIT001 end year")
    parser.add_argument("--sg-rental-quarters", type=int, default=12, help="URA rental quarters to probe")
    parser.add_argument("--force", action="store_true", help="Overwrite existing partition files")
    parser.add_argument("--dry-run", action="store_true", help="Preview JP requests without calling API")
    args = parser.parse_args()

    print(f"=== Syncing Multi-Country ODS | dt={args.dt} | countries={args.countries} ===")
    if "sg" in args.countries:
        if args.dry_run:
            print("[DRY-RUN] Would run Singapore HDB + URA ODS sync")
        else:
            fetch_sg_hdb.run(dt=args.dt, force=args.force)
            fetch_sg_ura.run(dt=args.dt, rental_quarters=args.sg_rental_quarters, force=args.force)
    if "jp" in args.countries:
        fetch_jp_mlit.run(
            dt=args.dt,
            areas=tuple(args.jp_areas),
            start_year=args.jp_start_year,
            end_year=args.jp_end_year,
            force=args.force,
            dry_run=args.dry_run,
        )
    print("=== Multi-Country ODS sync finished ===")


if __name__ == "__main__":
    main()
