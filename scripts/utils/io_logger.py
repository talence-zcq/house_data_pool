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


def get_latest_success_sha256(
    *,
    source: str,
    dataset: str,
    match_extra: dict[str, Any] | None = None,
) -> str | None:
    """Return the most recent successful SHA-256 digest recorded in ingest_log.jsonl."""
    if not INGEST_LOG_PATH.exists():
        return None
    latest: str | None = None
    with INGEST_LOG_PATH.open("r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("status") != "success":
                continue
            if rec.get("source") != source or rec.get("dataset") != dataset:
                continue
            if match_extra:
                rec_extra = rec.get("extra") or {}
                if any(rec_extra.get(k) != v for k, v in match_extra.items()):
                    continue
            if rec.get("sha256"):
                latest = str(rec["sha256"])
    return latest


def write_json_gz(path: Path, payload: Any, prev_sha256: str | None = None) -> tuple[int, str, bool]:
    """Atomically write JSON payload as UTF-8 gzip file.

    If `prev_sha256` matches the newly serialized content hash (computed on deterministic JSON),
    skips writing the file and returns (size_bytes, sha256, False).
    Otherwise writes `path` and returns (size_bytes, sha256, True).
    """
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    content_sha = hashlib.sha256(serialized).hexdigest()
    if prev_sha256 and content_sha == prev_sha256:
        return len(serialized), content_sha, False

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".tmp_", suffix=".json.gz")
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with tmp_path.open("wb") as raw_f:
            with gzip.GzipFile(filename="", mode="wb", fileobj=raw_f, compresslevel=6, mtime=0) as gz:
                gz.write(serialized)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise
    return path.stat().st_size, content_sha, True


def csv_bytes_to_parquet(
    csv_bytes: bytes,
    parquet_path: Path,
    prev_sha256: str | None = None,
) -> tuple[int, int, str, bool]:
    """Convert raw CSV bytes into a lossless all-varchar ZSTD Parquet file via DuckDB.

    Uses SHA-256 of the raw CSV payload for deterministic unchanged detection across runs.
    Returns (row_count, size_bytes, content_sha256, written_bool).
    """
    content_sha = hashlib.sha256(csv_bytes).hexdigest()
    if prev_sha256 and content_sha == prev_sha256:
        return 0, len(csv_bytes), content_sha, False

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

    return int(row_count), parquet_path.stat().st_size, content_sha, True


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
