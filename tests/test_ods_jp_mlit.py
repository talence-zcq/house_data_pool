"""Unit tests for Japan MLIT ODS ingestion (mocked HTTP, isolated temp directory)."""

from __future__ import annotations

import gzip
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.ods import fetch_jp_mlit
from scripts.utils import io_logger


class FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None, raw_gzip: bool = False) -> None:
        self.status_code = status_code
        self._payload = payload
        if payload is not None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.content = gzip.compress(raw) if raw_gzip else raw
        else:
            self.content = b""
        self._raw_gzip = raw_gzip

    def json(self) -> dict:
        if self._raw_gzip:
            raise ValueError("Simulated undecoded raw gzip bytes")
        assert self._payload is not None
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeMlitClient(fetch_jp_mlit.MlitClient):
    def __init__(self, routes: dict[tuple[str, tuple[tuple[str, str], ...]], FakeResponse]) -> None:
        self.api_key = "dummy_test_key"
        self._routes = routes

    def get(self, url: str, params: dict) -> tuple[int, dict | None]:
        key = (url, tuple(sorted((k, str(v)) for k, v in params.items())))
        resp = self._routes.get(key, FakeResponse(404))
        if resp.status_code == 404:
            return 404, None
        resp.raise_for_status()
        return resp.status_code, fetch_jp_mlit.decode_json_response(resp)


class TestJapanMlitOds(unittest.TestCase):
    def test_normalize_area_code(self) -> None:
        self.assertEqual(fetch_jp_mlit.normalize_area_code("1"), "01")
        self.assertEqual(fetch_jp_mlit.normalize_area_code("13"), "13")
        with self.assertRaises(ValueError):
            fetch_jp_mlit.normalize_area_code("99")

    def test_sync_cities_and_transactions_including_404_and_raw_gzip(self) -> None:
        routes = {
            (fetch_jp_mlit.XIT002_URL, (("area", "13"), ("language", "ja"))): FakeResponse(
                200,
                {"status": "OK", "data": [{"id": "13101", "name": "千代田区"}, {"id": "13103", "name": "港区"}]},
                raw_gzip=True,
            ),
            (
                fetch_jp_mlit.XIT001_URL,
                (("area", "13"), ("language", "ja"), ("quarter", "1"), ("year", "2025")),
            ): FakeResponse(
                200,
                {
                    "status": "OK",
                    "data": [
                        {
                            "Type": "中古マンション等",
                            "MunicipalityCode": "13103",
                            "Municipality": "港区",
                            "TradePrice": "85000000",
                            "Period": "2025年第1四半期",
                        }
                    ],
                },
            ),
            # 2025 Q2 intentionally omitted -> triggers 404 empty handling
        }
        client = FakeMlitClient(routes)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ods_dir = tmp_path / "ods"
            meta_dir = tmp_path / "_meta"
            log_path = meta_dir / "ingest_log.jsonl"

            with (
                patch.object(io_logger, "META_DIR", meta_dir),
                patch.object(io_logger, "INGEST_LOG_PATH", log_path),
            ):
                city_res = fetch_jp_mlit.sync_cities(
                    client, ("13",), dt="2026-12-23", delay=0, ods_dir=ods_dir
                )
                self.assertEqual(len(city_res), 1)
                self.assertEqual(city_res[0]["status"], "success")
                self.assertEqual(city_res[0]["record_count"], 2)

                city_file = ods_dir / "jp_mlit" / "xit002_cities" / "dt=2026-12-23" / "area=13.json.gz"
                self.assertTrue(city_file.exists())

                txn_res = fetch_jp_mlit.sync_transactions(
                    client,
                    ("13",),
                    years=[2025],
                    quarters=(1, 2),
                    dt="2026-12-23",
                    delay=0,
                    ods_dir=ods_dir,
                )
                self.assertEqual(len(txn_res), 2)
                self.assertEqual(txn_res[0]["status"], "success")
                self.assertEqual(txn_res[0]["record_count"], 1)
                self.assertEqual(txn_res[1]["status"], "empty")
                self.assertEqual(txn_res[1]["record_count"], 0)

                # Re-running without force should skip existing 2025Q1 partition
                txn_res_2 = fetch_jp_mlit.sync_transactions(
                    client,
                    ("13",),
                    years=[2025],
                    quarters=(1,),
                    dt="2026-12-23",
                    delay=0,
                    ods_dir=ods_dir,
                )
                self.assertEqual(txn_res_2, [])

                # Audit log should have 3 lines (1 city + 1 txn success + 1 txn empty)
                log_lines = log_path.read_text(encoding="utf-8").strip().splitlines()
                self.assertEqual(len(log_lines), 3)


if __name__ == "__main__":
    unittest.main()
