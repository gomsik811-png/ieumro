"""로컬 전용 임시 클러스터에서만 적재를 시험한다."""

import os
import subprocess
import sys
import unittest
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import psycopg

from load_apc import DEMO, load
from preprocess_apc import read_original
from test_apc import DOCS, ORIGINAL, examples

TEST_TIME = datetime.fromisoformat("2000-01-01T00:00:00+09:00")
SCHEMA = Path(os.environ.get("APC_TEST_SQL", DOCS / "freight_matching_postgis.sql"))


@contextmanager
def temporary_db():
    bindir = Path(subprocess.check_output(["pg_config", "--bindir"], text=True).strip())
    # PGHOSTADDR, PGSERVICE 등 기존 접속 설정을 시험 프로세스에서 제외한다.
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    with TemporaryDirectory(prefix="apc-", dir="/tmp") as root, patch.dict(os.environ, env, clear=True):
        data = Path(root) / "db"
        subprocess.run([bindir / "initdb", "-D", data, "-U", "apc_test", "-A", "trust",
                        "--no-locale", "-E", "UTF8"], check=True, stdout=subprocess.DEVNULL)
        ctl = [bindir / "pg_ctl", "-D", data, "-w"]
        log = Path(root) / "server.log"
        try:
            subprocess.run([*ctl, "-l", log, "-o",
                            f"-c listen_addresses='' -k {root}", "start"], check=True)
        except subprocess.CalledProcessError as error:
            raise RuntimeError(log.read_text()) from error
        try:
            with psycopg.connect(host=root, dbname="postgres", user="apc_test",
                                 autocommit=True) as conn:
                if Path(conn.execute("SHOW data_directory").fetchone()[0]) != data:
                    raise RuntimeError("임시 클러스터 경로 불일치")
                conn.execute(SCHEMA.read_text(encoding="utf-8-sig"))
                yield conn
        finally:
            subprocess.run([*ctl, "-m", "fast", "stop"], check=True)


class LoadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cluster = temporary_db()
        cls.conn = cluster.__enter__()
        cls.addClassCleanup(cluster.__exit__, None, None, None)

    def setUp(self):
        self.clear_tables()

    def clear_tables(self):
        for query in ("DELETE FROM freight.hub_sources", "DELETE FROM freight.hubs",
                      "DELETE FROM freight.sources"):
            self.conn.execute(query)

    def counts(self):
        return self.conn.execute("""
            SELECT (SELECT count(*) FROM freight.sources),
                   (SELECT count(*) FROM freight.hubs),
                   (SELECT count(*) FROM freight.hub_sources)
        """).fetchone()

    def test_load_twice(self):
        rows = examples()
        self.assertEqual(load(self.conn, rows, TEST_TIME), (4, 4, []))
        self.assertEqual(load(self.conn, rows, TEST_TIME), (0, 0, []))
        self.assertEqual(self.counts(), (1, 4, 4))
        result = self.conn.execute("""
            SELECT h.name, h.lat, h.lon, h.coordinate_status, h.coordinate_source_id,
                   h.cold_support_status, h.access_status, h.data_mode, h.hub_type,
                   s.raw_name, s.raw_address, s.as_of::text
            FROM freight.hubs h JOIN freight.hub_sources s USING (hub_id)
            ORDER BY hub_id
        """).fetchall()
        self.assertEqual(result[0], ("가 센터", Decimal("33.123457"), 132, "CANDIDATE",
                                    "APC", "UNKNOWN", "UNKNOWN", "PUBLIC", "APC",
                                    " 가  센터 ", " 진북특별자치도  가길 1 ", "2026-01-01"))
        self.assertEqual(result[1][1:5], (None, None, "MISSING", None))
        self.assertIsNone(result[1][-1])
        self.assertEqual(result[1][-2], "진북특별자치도 가길 1")

    def test_existing_conflicts(self):
        rows = examples()
        load(self.conn, rows, TEST_TIME)
        with self.assertRaisesRegex(ValueError, "collected_at"):
            load(self.conn, rows, TEST_TIME.replace(year=2001))
        rows[1].raw_name = "변경"
        with self.assertRaisesRegex(ValueError, "raw_name"):
            load(self.conn, rows, TEST_TIME)
        self.assertEqual(load(self.conn, examples(), TEST_TIME), (0, 0, []))

    def test_rollback(self):
        self.conn.execute("""
            INSERT INTO freight.hubs(hub_id, hub_type, name, address, data_mode)
            VALUES ('APC-003', 'APC', '기존', '기존 주소', 'PUBLIC')
        """)
        with self.assertRaisesRegex(ValueError, "hubs APC-003"):
            load(self.conn, examples(), TEST_TIME)
        self.assertEqual(self.counts(), (0, 1, 0))
        self.assertEqual(self.conn.execute("SELECT name FROM freight.hubs").fetchone(), ("기존",))

    def test_database_error(self):
        rows = examples()
        rows[2].public["lat"] = "91"  # DB 위도 제약 위반
        with self.assertRaises(psycopg.errors.CheckViolation):
            load(self.conn, rows, TEST_TIME)
        self.assertEqual(self.counts(), (0, 0, 0))

    def check_demo(self, rows):
        size = len(rows) - 4
        for expected in (size, 0):
            added, links, skipped = load(self.conn, rows, TEST_TIME)
            self.assertEqual((added, links), (expected, expected))
            self.assertCountEqual(skipped, [f"{k} → {v}" for k, v in DEMO.items()])
            self.assertEqual(self.counts(), (1, size, size))
        self.clear_tables()
        for hub in DEMO.values():
            self.conn.execute("""
                INSERT INTO freight.hubs(hub_id, hub_type, name, address, data_mode)
                VALUES (%s, 'APC', '시연', '기존 주소', 'DEMO')
            """, (hub,))
        query = "SELECT * FROM freight.hubs WHERE data_mode='DEMO' ORDER BY hub_id"
        before = self.conn.execute(query).fetchall()
        self.assertEqual(load(self.conn, rows, TEST_TIME), (size, size + 4, []))
        self.assertEqual(self.conn.execute(query).fetchall(), before)
        self.assertEqual(load(self.conn, rows, TEST_TIME), (0, 0, []))
        self.assertEqual(self.counts(), (1, size + 4, size + 4))
        self.assertEqual(dict(self.conn.execute("""
            SELECT source_row, hub_id FROM freight.hub_sources WHERE hub_id <> source_row
        """)), DEMO)

    def test_demo(self):
        rows = examples()
        for row, key in zip(rows, DEMO):
            row.public["source_row"] = key
        self.check_demo(examples() + rows)

    @unittest.skipUnless(ORIGINAL, "APC_ORIGINAL 미지정")
    def test_command(self):
        info = self.conn.info
        env = dict(os.environ, PGHOST=info.host, PGDATABASE=info.dbname, PGUSER=info.user)
        command = [sys.executable, Path(__file__).with_name("load_apc.py"), ORIGINAL,
                   "--collected-at", TEST_TIME.isoformat()]
        result = subprocess.run(command, env=env, text=True, check=True, stdout=subprocess.PIPE)
        self.assertIn("새 거점 359건, 새 출처 연결 359건, 건너뜀 4건", result.stdout)
        self.assertEqual(self.counts(), (1, 359, 359))
        self.assertEqual(self.conn.execute("""
            SELECT count(*) FILTER (WHERE coordinate_status='CANDIDATE'),
                   count(*) FILTER (WHERE coordinate_status='MISSING')
            FROM freight.hubs
        """).fetchone(), (270, 89))
        self.assertEqual(self.conn.execute("""
            SELECT source_row FROM freight.hub_sources JOIN freight.hubs USING (hub_id)
            WHERE raw_address <> address
        """).fetchall(), [("APC-165",)])

    @unittest.skipUnless(ORIGINAL, "APC_ORIGINAL 미지정")
    def test_original(self):
        self.check_demo(read_original(Path(ORIGINAL)))


if __name__ == "__main__":
    unittest.main()
