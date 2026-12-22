"""실제 PostgreSQL 세션 두 개로 1042번 수락과 시각 변경의 동시 처리를 검증한다.

uv run --python 3.12 --with "psycopg[binary]==3.3.10" python model/check_offer_race.py --pg-bin <bin 경로>
기존 DB에는 연결하지 않는다. 임시 클러스터에서 공간 검색(L절)을 뺀 원본 SQL과 dispatch.sql만 실행한다.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
from tempfile import TemporaryDirectory
import time

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "model" / "fixtures" / "io_v1"
ORDER = json.loads((FIXTURES / "1042.input.json").read_text(encoding="utf-8"))
RESULT = json.loads((FIXTURES / "1042.output.json").read_text(encoding="utf-8"))
AT = "2026-12-24T10:16:21+09:00"  # 제안 80초 뒤, 기사 B와 A 모두 공개됨


@contextmanager
def temporary_postgres(pg_bin):
    with TemporaryDirectory(prefix="ieumro-race-") as temp:
        root = Path(temp)
        dbdir = root / "data"
        password = secrets.token_hex(24)
        (root / "pw").write_text(password, encoding="ascii")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]

        def run(program, *args):
            path = pg_bin / (program + (".exe" if os.name == "nt" else ""))
            subprocess.run([path, "-D", dbdir, *args], check=True, stdout=subprocess.DEVNULL,
                           env={k: v for k, v in os.environ.items() if not k.startswith("PG")},
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

        run("initdb", "-A", "scram-sha-256", "-U", "race", "--pwfile", root / "pw",
            "--encoding=UTF8", "--locale=C", "--no-sync")
        run("pg_ctl", "-l", root / "server.log", "-o", f"-h 127.0.0.1 -p {port}", "-w", "start")
        try:
            def connect(db):
                return psycopg.connect(
                    dbname=db, host="127.0.0.1", port=port, user="race", password=password,
                    connect_timeout=5, autocommit=True,
                    options="-c search_path=freight,public -c statement_timeout=15000",
                )
            yield connect
        finally:
            run("pg_ctl", "-m", "fast", "-w", "stop")


def schema_without_gis():
    """PostGIS가 없는 서버에서도 시험하도록 L절만 뺀다. 평가 검증과 학습 뷰는 그 뒤 M~O절에 있다."""
    schema = (ROOT / "docs/freight_matching_postgis.sql").read_text(encoding="utf-8")
    base, found_l, rest = schema.partition("-- L. PostGIS")
    _, found_m, tail = rest.partition("\n-- M. ")
    assert found_l and found_m
    return base + "-- M. " + tail


def prepare(conn, *, published=True):
    # 공간 검색이 없는 전용 시험. 잠금, 배차, 운행, 계약 관련 함수와 제약은 전부 원본이다.
    conn.execute(schema_without_gis())

    def insert(table, row, keys=None):
        cols = sql.SQL(",").join(map(sql.Identifier, keys.split() if keys else row))
        stmt = sql.SQL("INSERT INTO {0} ({1}) SELECT {1} FROM jsonb_populate_record(NULL::{0}, %s)")
        conn.execute(stmt.format(sql.Identifier(table), cols), [Jsonb(row)])

    r = ORDER["request"].copy()
    if not published:
        r.update(revision=1, selected_pickup_at=r["preferred_at"])
    with conn.transaction():
        insert("shippers", dict(shipper_id="S", display_name="시연 화주"))
        for hub in (r["origin_hub_id"], r["destination_hub_id"]):
            insert("hubs", dict(hub_id=hub, hub_type="APC", name=hub, address=hub, data_mode="DEMO"))
        insert("requests", dict(request_id="1042", shipper_id="S", current_revision=r["revision"], data_mode="DEMO"))
        insert("request_revisions", dict(r, route_km=260))
        insert("cargo_items", dict(cargo_item_id="food", request_id="1042", revision=r["revision"],
                                   cargo_category="FOOD", quantity=1, weight_kg=800))
        for row in ORDER["candidates"]:
            insert("drivers", row, "driver_id approval_status accepting_calls data_mode")
            insert("vehicles", row, "vehicle_id vehicle_type capacity_kg capacity_volume_m3")
            insert("driver_availability", row, "availability_id driver_id vehicle_id origin_hub_id "
                   "destination_hub_id available_from available_to deadhead_km approach_min prefers_destination data_mode")
        if not published:
            return
        insert("match_runs", RESULT["run"])
        for candidate in RESULT["candidates"]:
            row = candidate.copy()
            row["model_score"] = row.pop("score")
            insert("match_candidates", row)
    sent = conn.execute("SELECT send_offers(%s,'2026-12-24 10:25:01+09','2026-12-24 10:15:01+09')",
                        [ORDER["run_id"]]).fetchone()
    assert sent == (3,)


def revise(conn):
    try:
        new_revision = conn.execute("""
            SELECT begin_pickup_change('1042','S',2,'2026-12-24 10:30:00+09','race-3',%s)
        """, [AT]).fetchone()[0]
    except psycopg.errors.RaiseException as exc:
        if "REQUEST_LOCKED" not in str(exc):
            raise
        return ("REQUEST_LOCKED", None)
    assert new_revision == 3
    return ("REVISED", None)


def act(conn, action):
    if action == "REVISE":
        return revise(conn)
    return conn.execute("SELECT * FROM respond_initial(%s,%s,'ACCEPTED',%s)",
                        [ORDER["run_id"] + ":" + action, action, AT]).fetchone()


def blocked_by(first, second):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        blocked = first.execute(
            "SELECT pg_backend_pid() = ANY(pg_blocking_pids(%s))", [second.info.backend_pid]
        ).fetchone()
        if blocked == (True,):
            return
        time.sleep(.01)
    raise AssertionError("두 번째 세션이 첫 번째 세션의 잠금을 기다리는지 확인하지 못했습니다.")


def race(connect, name, first, second, expected_code, winner, rollback=False):
    with connect("postgres") as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE seed").format(sql.Identifier(name)))
    with connect(name) as a, connect(name) as b, ThreadPoolExecutor(max_workers=1) as pool:
        assert a.info.backend_pid != b.info.backend_pid
        # 선행 세션이 쓴 상태는 커밋 전까지 후행 세션에서 볼 수 없다.
        with a.transaction(force_rollback=rollback):
            result = act(a, first)
            assert result[0] == ("REVISED" if first == "REVISE" else "ACCEPTED"), result
            pending = pool.submit(act, b, second)
            blocked_by(a, b)
        lost = pending.result(timeout=10)
        assert lost[0] == expected_code, lost
        state = a.execute("""
            SELECT current_revision,
                   (SELECT count(*) FROM assignments),
                   (SELECT count(*) FROM contracts),
                   (SELECT count(*) FROM trips),
                   (SELECT driver_id FROM offers WHERE response='ACCEPTED'),
                   (SELECT count(*) FROM offers WHERE revision=2 AND response='PENDING')
              FROM requests WHERE request_id='1042'
        """).fetchone()
        n = int(winner is not None)
        assert state == (2 if winner else 3, n, n, n, winner, 0), state
        if expected_code == "ALREADY_ACCEPTED":
            assert lost[1] and lost[1] == a.execute("SELECT assignment_id FROM assignments").fetchone()[0]
        print(f"PASS {name}  blocked=true  second={lost[0]}  winner={winner}  contracts={n}")


def cross_request(connect, name, other_driver):
    """기사 또는 차량이 같은 두 요청. 첫 수락이 다른 제안을 잠그지 못해도 두 번째는 겹침을 확인한다."""
    with connect("postgres") as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE seed").format(sql.Identifier(name)))
    with connect(name) as a, connect(name) as b, ThreadPoolExecutor(max_workers=1) as pool:
        with a.transaction():
            a.execute("INSERT INTO requests(request_id,shipper_id,current_revision,data_mode) VALUES('1044','S',1,'DEMO')")
            a.execute("""INSERT INTO request_revisions
                         SELECT (jsonb_populate_record(r,'{"request_id":"1044","revision":1}')).*
                         FROM request_revisions r WHERE request_id='1042' AND revision=2""")
            a.execute("""INSERT INTO cargo_items(cargo_item_id,request_id,revision,cargo_category,quantity,weight_kg)
                         VALUES('second','1044',1,'FOOD',1,800)""")
            av = "av-" + other_driver
            if other_driver != "A":
                a.execute("""INSERT INTO drivers(driver_id,accepting_calls,approval_status,data_mode)
                             VALUES(%s,true,'APPROVED','DEMO')""", (other_driver,))
                a.execute("""INSERT INTO driver_availability
                             SELECT (jsonb_populate_record(s,%s)).* FROM driver_availability s WHERE driver_id='A'""",
                          (Jsonb(dict(driver_id=other_driver, availability_id=av)),))
            a.execute("""INSERT INTO match_runs
                         SELECT (jsonb_populate_record(m,'{"request_id":"1044","revision":1,
                                 "eligible_count":1,"run_id":"second"}')).* FROM match_runs m""")
            snapshot, = a.execute("SELECT feature_snapshot FROM match_candidates WHERE driver_id='A'").fetchone()
            a.execute("""INSERT INTO match_candidates
                         SELECT (jsonb_populate_record(c,%s)).* FROM match_candidates c WHERE driver_id='A'""",
                      (Jsonb(dict(run_id="second", driver_id=other_driver, availability_id=av, rank=1,
                                  feature_snapshot=dict(snapshot, by_availability={av: []}))),))
            a.execute("SELECT send_offers('second','2026-12-24 10:25:01+09','2026-12-24 10:15:01+09')")

        def compete():
            return b.execute("SELECT * FROM respond_initial(%s,%s,'ACCEPTED',%s)",
                             ("second:" + other_driver, other_driver, AT)).fetchone()

        # 먼저 자원을 잠그고 나중 제안이 다른 세션에서 잠긴 상태를 강제로 만든다.
        with a.transaction():
            a.execute("SELECT 1 FROM drivers WHERE driver_id='A' FOR NO KEY UPDATE")
            a.execute("SELECT 1 FROM vehicles WHERE vehicle_id='v-A' FOR NO KEY UPDATE")
            pending = pool.submit(compete)
            blocked_by(a, b)
            assert act(a, "A")[0] == "ACCEPTED"
        assert pending.result(timeout=10) == ("OVERLAP", None)
        assert a.execute("SELECT request_id,status FROM requests ORDER BY request_id").fetchall() == [
            ("1042", "ASSIGNED"), ("1044", "ON_HOLD")]
        assert a.execute("SELECT (SELECT count(*) FROM trips),(SELECT count(*) FROM assignments),"
                         "(SELECT count(*) FROM contracts)").fetchone() == (1, 1, 1)
        print(f"PASS {name}  blocked=true  second=OVERLAP  contracts=1")


def pause_race(connect):
    """OFF 먼저 커밋되면 수락은 차단되고, 만료 전 다시 켜면 같은 제안이 남는다."""
    with connect("postgres") as admin:
        admin.execute("CREATE DATABASE off_race TEMPLATE seed")
    with connect("off_race") as a, connect("off_race") as b, ThreadPoolExecutor(max_workers=1) as pool:
        with a.transaction():
            a.execute("UPDATE drivers SET accepting_calls=false WHERE driver_id='A'")
            pending = pool.submit(act, b, "A")
            blocked_by(a, b)
        assert pending.result(timeout=10) == ("OFF_DUTY", None)
        assert a.execute("SELECT response FROM offers WHERE driver_id='A'").fetchone() == ("PENDING",)
        assert a.execute("SELECT count(*) FROM assignments").fetchone() == (0,)
        a.execute("UPDATE drivers SET accepting_calls=true WHERE driver_id='A'")
        assert act(a, "A")[0] == "ACCEPTED"
        assert a.execute("SELECT count(*) FROM assignments").fetchone() == (1,)
        print("PASS off_race blocked=true pending preserved; ON then accepted once")


def main(pg_bin):
    if not __debug__:
        raise RuntimeError("검증을 위해 Python 최적화 옵션을 끄세요.")
    with temporary_postgres(pg_bin) as connect:
        with connect("postgres") as admin:
            print("PostgreSQL", admin.execute("SHOW server_version").fetchone()[0], "without L (no GIS)")
            admin.execute("CREATE DATABASE seed")
        with connect("seed") as conn:
            prepare(conn)
            conn.execute((ROOT / "model/dispatch.sql").read_text(encoding="utf-8"))
        race(connect, "a_first", "A", "B", "TAKEN", "A")
        race(connect, "b_first", "B", "A", "TAKEN", "B")
        race(connect, "duplicate", "A", "A", "ALREADY_ACCEPTED", "A")
        race(connect, "interrupted", "A", "B", "ACCEPTED", "B", rollback=True)
        race(connect, "change_first", "REVISE", "A", "REVISED", None)
        race(connect, "accept_first", "A", "REVISE", "REQUEST_LOCKED", "A")
        cross_request(connect, "same_driver", "A")
        cross_request(connect, "same_vehicle", "X")
        pause_race(connect)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pg-bin", required=True, type=Path)
    main(parser.parse_args().pg_bin.resolve())
