"""Shared I/O, HTTP retry, Parquet conversion, and audit logging helpers for ODS ingestion."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb
import requests
from dotenv import load_dotenv
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
ODS_DIR = DATA_DIR / "ods"
META_DIR = DATA_DIR / "_meta"
INGEST_LOG_PATH = META_DIR / "ingest_log.jsonl"

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


def load_project_env() -> Path:
    """Load environment variables from PROJECT_ROOT/.env if present."""
    env_path = PROJECT_ROOT / ".env"
    load_dotenv(dotenv_path=env_path, override=False)
    return env_path


def today_str() -> str:
    """Return local date formatted as YYYY-MM-DD for Hive dt partitions."""
    return datetime.now().strftime("%Y-%m-%d")


def get_http_session(retries: int = 3, backoff_factor: float = 1.0) -> requests.Session:
    """Create a requests Session with retry/backoff and browser-like User-Agent."""
    session = requests.Session()
    retry = Retry(
        total=retries,
        connect=retries,
        read=retries,
        status=retries,
        backoff_factor=backoff_factor,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["GET", "POST"]),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({"User-Agent": DEFAULT_USER_AGENT})
    return session


def compute_sha256(path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    hasher = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def write_json_gz(path: Path, payload: Any) -> tuple[int, str]:
    """Atomically write JSON payload as UTF-8 gzip file. Returns (size_bytes, sha256)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp_", suffix=".json.gz")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with gzip.open(tmp_path, "wt", encoding="utf-8", compresslevel=6) as gz:
            json.dump(payload, gz, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return path.stat().st_size, compute_sha256(path)


def csv_bytes_to_parquet(csv_bytes: bytes, parquet_path: Path) -> tuple[int, int, str]:
    """Convert raw CSV bytes into a lossless all-varchar ZSTD Parquet file via DuckDB.

    Preserving all columns as VARCHAR in ODS avoids schema drift/parse crashes;
    strict type casting belongs in the CDM DWD layer.
    Returns (row_count, size_bytes, sha256).
    """
    parquet_path.parent.mkdir(parents=True, exist_ok=True)
    fd_csv, tmp_csv_name = tempfile.mkstemp(dir=parquet_path.parent, prefix=".tmp_", suffix=".csv")
    os.close(fd_csv)
    tmp_csv = Path(tmp_csv_name)

    fd_pq, tmp_pq_name = tempfile.mkstemp(dir=parquet_path.parent, prefix=".tmp_", suffix=".parquet")
    os.close(fd_pq)
    tmp_pq = Path(tmp_pq_name)

    try:
        tmp_csv.write_bytes(csv_bytes)
        csv_sql_path = tmp_csv.as_posix().replace("'", "''")
        pq_sql_path = tmp_pq.as_posix().replace("'", "''")

        con = duckdb.connect(database=":memory:")
        try:
            row_count = con.execute(
                f"SELECT COUNT(*) FROM read_csv_auto('{csv_sql_path}', header=true, all_varchar=true)"
            ).fetchone()[0]
            con.execute(
                f"""
                COPY (
                    SELECT * FROM read_csv_auto('{csv_sql_path}', header=true, all_varchar=true)
                ) TO '{pq_sql_path}' (FORMAT PARQUET, COMPRESSION ZSTD)
                """
            )
        finally:
            con.close()

        os.replace(tmp_pq, parquet_path)
    except Exception:
        tmp_pq.unlink(missing_ok=True)
        raise
    finally:
        tmp_csv.unlink(missing_ok=True)

    return int(row_count), parquet_path.stat().st_size, compute_sha256(parquet_path)


def append_ingest_log(
    *,
    source: str,
    dataset: str,
    partition: str,
    status: str,
    record_count: int,
    file_path: Path | None,
    file_size_bytes: int | None = None,
    sha256: str | None = None,
    duration_sec: float | None = None,
    extra: dict[str, Any] | None = None,
    error: str | None = None,
) -> dict[str, Any]:
    """Append one structured audit line to data/_meta/ingest_log.jsonl."""
    META_DIR.mkdir(parents=True, exist_ok=True)
    rel_path = None
    if file_path is not None:
        try:
            rel_path = file_path.resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()
        except ValueError:
            rel_path = file_path.as_posix()

    entry: dict[str, Any] = {
        "logged_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": source,
        "dataset": dataset,
        "partition": partition,
        "status": status,
        "record_count": record_count,
        "file_path": rel_path,
        "file_size_bytes": file_size_bytes,
        "sha256": sha256,
        "duration_sec": round(duration_sec, 2) if duration_sec is not None else None,
        "error": error,
    }
    if extra:
        entry["extra"] = extra

    with INGEST_LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return entry
