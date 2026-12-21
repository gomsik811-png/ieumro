"""시나리오 6. 별도 PostgreSQL 클러스터에서 같은 운행에 수락 두 건을 경합시킨다."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess

import psycopg
from psycopg import sql

from .check_offer_race import ROOT, blocked_by, temporary_postgres


def execute(conn, commands):
    with conn.transaction(), psycopg.RawCursor(conn) as cur:
        for query, params in commands:
            cur.execute(query, params)
            if cur.description:
                result = cur.fetchone()
                if result[0] != "ACCEPTED":
                    return result
        return result


def race(connect, cases, name, first, second, *, rollback=False, interleave=False):
    with connect("postgres") as admin:
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE seed").format(sql.Identifier(name)))
    with connect(name) as a, connect(name) as b, ThreadPoolExecutor(max_workers=1) as pool:
        with a.transaction(force_rollback=rollback):
            if interleave:
                # 다른 제안이 이미 잠겨 있으면 취소 트리거가 SKIP LOCKED로 이 행을 건너뛴다.
                a.execute("SELECT 1 FROM drivers WHERE driver_id='G' FOR NO KEY UPDATE")
                pending = pool.submit(execute, b, cases[second])
                blocked_by(a, b)
            assert execute(a, cases[first])[0] == "ACCEPTED"
            if not interleave:
                pending = pool.submit(execute, b, cases[second])
                blocked_by(a, b)
        try:
            code, assignment = pending.result(timeout=10)
        except psycopg.errors.RaiseException as error:
            # 취소를 건너뛴 행은 응답 시 check_offer에서 이전 차수로 판정한다.
            if not interleave or not str(error).startswith("STALE_ROUTE"):
                raise
            code = "STALE_ROUTE_EXCEPTION"
        if interleave:
            assert code == "STALE_ROUTE_EXCEPTION"
        elif rollback:
            assert code == "ACCEPTED"
        elif first == second:
            assert (code, assignment) == ("ALREADY_ACCEPTED", "as-" + first)
        else:
            assert code == "STALE_ROUTE"
        winner = second if rollback else first
        state = a.execute("""
            SELECT current_route_revision,
                   (SELECT request_id FROM assignments WHERE joined_revision=4),
                   (SELECT count(*) FROM assignments), (SELECT count(*) FROM contracts),
                   (SELECT count(*) FROM trip_orders), (SELECT count(*) FROM v_trip_add_on_ranking),
                   (SELECT count(*) FROM offers WHERE response='PENDING'),
                   (SELECT array_agg(loaded_weight_kg ORDER BY segment_seq) FROM v_trip_loads)
            FROM trips WHERE trip_id='T6'
        """).fetchone()
        weights = [2000, 3500, 5000, 3500] if winner == "1061" else [2000, 3000, 4500, 4500]
        assert state == (4, winner, 4, 4, 4, 0, int(interleave), weights), state
        # 후행 트랜잭션 종료 뒤 재조회 경로에 적용할 정리 함수. 재호출·오호출도 안전해야 한다.
        if interleave:
            with b.transaction():
                b.execute("SELECT 1 FROM offers WHERE response='PENDING' FOR UPDATE")
                assert a.execute("SELECT close_stale_add_ons('T6')").fetchone() == (0,)
        assert a.execute("SELECT close_stale_add_ons('T7')").fetchone() == (0,)
        assert a.execute("SELECT close_stale_add_ons('T6')").fetchone() == (int(interleave),)
        assert a.execute("SELECT close_stale_add_ons('T6')").fetchone() == (0,)
        assert a.execute("SELECT count(*) FROM offers WHERE response='PENDING'").fetchone() == (0,)
        assert a.execute("SELECT count(*) FROM offers WHERE cancel_reason='STALE_ROUTE'").fetchone() == (1,)
        if interleave:
            assert execute(b, cases[second]) == ("STALE_ROUTE", None)
        print(f"PASS {name} blocked=true second={code} winner={winner} pending={state[6]}->0 contracts=4")


def main(pg_bin):
    if not __debug__:
        raise RuntimeError("검증을 위해 Python 최적화 옵션을 끄세요.")
    plan = json.loads(subprocess.check_output(
        ["node", "model/check_consolidation_db.mjs", "--race-plan"], cwd=ROOT))
    schema = (ROOT / "docs/freight_matching_postgis.sql").read_text(encoding="utf-8")
    base, marker, _ = schema.partition("-- L. PostGIS")
    assert marker
    with temporary_postgres(pg_bin) as connect:
        with connect("postgres") as admin:
            print("PostgreSQL", admin.execute("SHOW server_version").fetchone()[0], "A-K (no GIS)")
            admin.execute("CREATE DATABASE seed")
        with connect("seed") as conn:
            conn.execute(base + "\nCOMMIT;")
            conn.execute((ROOT / "model/consolidation.sql").read_text(encoding="utf-8"))
            assert execute(conn, plan["setup"])[0] == "ACCEPTED"
            assert conn.execute("SELECT close_stale_add_ons('T6')").fetchone() == (0,)
            assert conn.execute("SELECT count(*) FROM offers WHERE response='PENDING'").fetchone() == (2,)
        cases = plan["accept"]
        race(connect, cases, "earlier_1061", "1061", "1062")
        race(connect, cases, "earlier_1062", "1062", "1061")
        race(connect, cases, "duplicate", "1061", "1061")
        race(connect, cases, "interrupted", "1061", "1062", rollback=True)
        race(connect, cases, "offer_locked", "1061", "1062", interleave=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pg-bin", required=True, type=Path)
    main(parser.parse_args().pg_bin.resolve())
