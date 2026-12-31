"""WBS 3.3. 서버 내부의 자동 배차·시간 변경. psycopg 3 연결과 신뢰한 근무 조회 함수를 받는다."""

from datetime import datetime, timedelta
import json

from .io_types import Request
from .recommendation import ContractError, expected_unload_at, recommend, to_db_rows, validate_input
from .scoring import GRADE_SECONDS, opening_offsets
from .service_ranking import rank_for_service


def _stamp(conn, mode, demo_at):
    if demo_at is None:
        return conn.execute("SELECT clock_timestamp()").fetchone()[0]
    if mode != "DEMO" or not isinstance(demo_at, datetime) or demo_at.utcoffset() is None:
        raise ContractError("INVALID_TIME", ["demo_at"])
    return demo_at


def _request(conn, rid, revision):
    # 최소 입력만 읽는다. 연락처·결제 정보는 추천 모듈에 넘기지 않는다.
    # 단품 치수는 요청 본문 대신 해당 차수의 품목에 있다. 발송과 수락 직전에 같은 자료를 읽는다.
    columns = ",".join(k for k in Request.model_fields if k not in ("cargo_sizes_m", "cargo_quantities", "cargo_category_codes"))
    record = conn.execute(
        f"""SELECT row_to_json(r),r.route_km FROM (SELECT {columns},route_km,
            ARRAY(SELECT ARRAY[i.length_m, i.width_m, i.height_m] FROM freight.cargo_items i
                  WHERE i.request_id=rev.request_id AND i.revision=rev.revision AND i.length_m IS NOT NULL
                  ORDER BY i.cargo_item_id) AS cargo_sizes_m,
            ARRAY(SELECT i.category_code FROM freight.cargo_items i
                  WHERE i.request_id=rev.request_id AND i.revision=rev.revision
                  ORDER BY i.cargo_item_id) AS cargo_category_codes,
            ARRAY(SELECT i.quantity FROM freight.cargo_items i
                  WHERE i.request_id=rev.request_id AND i.revision=rev.revision AND i.length_m IS NOT NULL
                  ORDER BY i.cargo_item_id) AS cargo_quantities
            FROM freight.request_revisions rev """
        "WHERE request_id=%s AND revision=%s) r", (rid, revision)
    ).fetchone()
    if not record:
        raise ContractError("STALE_REQUEST", ["revision"])
    if record[1] is None:
        raise ContractError("ROUTE_DISTANCE_REQUIRED", ["route_km"])
    order = record[0]
    route_km = order.pop("route_km")
    return order, route_km


def _evaluate(order, mode, run_id, at, lookup, *, score_version=None):
    r = validate_input(Request, order)
    pickup = r.selected_pickup_at
    finish = expected_unload_at(r, pickup)
    rows = lookup(pickup, finish)
    if rows is None:
        raise ContractError("LOOKUP_UNAVAILABLE", ["candidates"])
    result = recommend({
        "schema_version": "recommendation.v1", "match_mode": "INITIAL", "purpose": "SELECTED",
        "run_id": run_id, "data_mode": mode, "evaluated_at": at.isoformat(),
        "pickup_at": order["selected_pickup_at"], "request": order, "candidates": rows,
        **({"score_version": score_version} if score_version is not None else {}),
    })
    return result, rows


def _keep_inputs(result, rows):
    """발송 근거로 근무별 입력을 함께 남긴다. 입력 규격이 정한 항목뿐이라 연락처와 인증 정보는 없다."""
    known = ("driver_id", "availability_id", "data_mode", "approval_status")  # 후보 행과 실행 이력에서 확인할 수 있는 값
    shifts = {}
    for row in rows:
        shifts.setdefault(row["driver_id"], {})[row["availability_id"]] = {
            k: v for k, v in row.items() if k not in known}
    for candidate in result["candidates"]:
        candidate["feature_snapshot"]["inputs_by_availability"] = shifts[candidate["driver_id"]]


def _store(conn, result):
    run, candidates = to_db_rows(result)
    for table, rows in (("match_runs", [run]), ("match_candidates", candidates)):
        if rows:
            # 열 이름은 to_db_rows가 생성한 고정 키다. 모든 값은 바인딩한다.
            columns = ",".join(rows[0])
            conn.execute(
                f"INSERT INTO freight.{table} ({columns}) SELECT {columns} "
                f"FROM jsonb_populate_recordset(NULL::freight.{table},%s::jsonb)",
                (json.dumps(rows, allow_nan=False),),
            )


def publish(conn, *, shipper_id, request_id, expected_revision, run_id, lookup,
            pickup_at=None, demo_at=None, ttl_seconds=600, driver_ranking=None, score_version=None):
    """현재 선택으로 발송하거나 화주가 새로 고른 시각으로 변경 후 발송한다.

    run_id는 서버가 발급한 작업별 고유 키다. 같은 작업의 네트워크 재시도에는 재사용한다.
    lookup(pickup, finish)은 잠금 후 같은 기준 시점에서 승인된 근무·운행을 조회해야 한다.
    """
    if type(expected_revision) is not int or expected_revision < 1:
        raise ContractError("INVALID_INPUT", ["expected_revision"])
    if not isinstance(run_id, str) or not run_id or ":" in run_id or any(c.isspace() for c in run_id):
        raise ContractError("INVALID_INPUT", ["run_id"])
    if pickup_at is not None and (not isinstance(pickup_at, datetime) or pickup_at.utcoffset() is None):
        raise ContractError("INVALID_PICKUP", ["pickup_at"])
    if type(ttl_seconds) is not int or not 0 < ttl_seconds <= 2_147_483_647:
        raise ContractError("INVALID_EXPIRY", ["ttl_seconds"])

    with conn.transaction():
        row = conn.execute(
            "SELECT current_revision,status,data_mode FROM freight.requests "
            "WHERE request_id=%s AND shipper_id=%s FOR UPDATE", (request_id, shipper_id)
        ).fetchone()
        if not row:
            raise ContractError("REQUEST_NOT_FOUND", ["request_id"])
        current, status, mode = row
        at = _stamp(conn, mode, demo_at)
        target = expected_revision + int(pickup_at is not None)
        # 미리보기는 발송 키로 사용할 수 없다. 이미 발송된 작업은 제안을 추가하지 않는다.
        existing = conn.execute("""
            SELECT m.request_id,m.revision,m.pickup_at,p.expected_revision,p.ttl_seconds,m.eligible_count
              FROM freight.match_runs m LEFT JOIN freight.initial_publications p USING(run_id)
             WHERE m.run_id=%s
        """, (run_id,)).fetchone()
        if existing:
            rid, rev, old_time, original, ttl, n = existing
            if ((rid, rev, original, ttl) != (request_id, target, expected_revision, ttl_seconds)
                    or current != target or (pickup_at is not None and old_time != pickup_at)):
                raise ContractError("RUN_CONFLICT", ["run_id"])
            return {"request_id": rid, "revision": rev, "sent": n, "replayed": True}
        if current != expected_revision:
            raise ContractError("STALE_REQUEST", ["expected_revision"])
        if status not in ("OPEN", "ON_HOLD", "OFFERING"):
            raise ContractError("REQUEST_LOCKED", ["request_id"])
        if pickup_at is not None:
            conn.execute("SELECT freight.begin_pickup_change(%s,%s,%s,%s,%s,%s)",
                         (request_id, shipper_id, current, pickup_at, run_id, at))
        else:
            if status in ("OFFERING", "ON_HOLD"):
                recheck(conn, request_id, lookup, demo_at=demo_at)
                status = conn.execute("SELECT status FROM freight.requests WHERE request_id=%s",
                                      (request_id,)).fetchone()[0]
                if status == "OFFERING":
                    raise ContractError("ALREADY_OFFERING", ["request_id"])
                if conn.execute("SELECT EXISTS (SELECT FROM freight.offers WHERE request_id=%s "
                                "AND revision=%s AND response='PENDING')", (request_id, current)).fetchone()[0]:
                    raise ContractError("PAUSED_OFFERS", ["request_id"])
            if status == "ON_HOLD":
                conn.execute("UPDATE freight.requests SET status='OPEN' WHERE request_id=%s", (request_id,))

        order, route_km = _request(conn, request_id, target)
        if datetime.fromisoformat(order["selected_pickup_at"]) < at:
            raise ContractError("INVALID_PICKUP", ["pickup_at"])
        result, rows = _evaluate(order, mode, run_id, at, lookup, score_version=score_version)
        if driver_ranking is not None:
            rank_for_service(result, route_km=route_km, fare_krw=order["fare_krw"], enabled=driver_ranking)
        _keep_inputs(result, rows)
        grades = [r["grade"] for r in result["candidates"] if r["eligible"]]
        last = max(opening_offsets(grades).values(), default=0)
        if ttl_seconds <= last:
            raise ContractError("INVALID_EXPIRY", ["ttl_seconds"])
        _store(conn, result)
        sent_at = _stamp(conn, mode, demo_at)
        try:
            expires = sent_at + timedelta(seconds=ttl_seconds)
        except OverflowError:
            raise ContractError("INVALID_EXPIRY", ["ttl_seconds"]) from None
        count = conn.execute("SELECT freight.send_offers(%s,%s,%s,%s,%s)", (
            run_id, expires, sent_at,
            timedelta(seconds=GRADE_SECONDS["A"]), timedelta(seconds=GRADE_SECONDS["B"]),
        )).fetchone()[0]
        if count != len(grades):
            raise ContractError("BROADCAST_INCOMPLETE", ["candidates"])
        conn.execute("INSERT INTO freight.initial_publications(run_id,expected_revision,ttl_seconds) "
                     "VALUES(%s,%s,%s)", (run_id, expected_revision, ttl_seconds))
        return {"request_id": request_id, "revision": target, "sent": count, "replayed": False}


def recheck(conn, request_id, lookup, *, demo_at=None):
    """한 요청의 활성 제안을 갱신한다. 표시/수락과 같은 거래 안에서 실행한다.

    기존 제안의 기사·근무·차량을 그대로 검사한다. 제안 도중 점수와 공개 등급을 다시 저장하지 않는다.
    """
    if not conn.info.transaction_status:
        raise RuntimeError("recheck는 조회 또는 응답과 같은 트랜잭션이 필요합니다.")
    row = conn.execute(
        "SELECT current_revision,status,data_mode FROM freight.requests WHERE request_id=%s FOR UPDATE",
        (request_id,)
    ).fetchone()
    if not row or row[1] not in ("OFFERING", "ON_HOLD"):
        return
    revision, _, mode = row
    at = _stamp(conn, mode, demo_at)
    pending = conn.execute("""
        SELECT o.offer_id,o.driver_id,c.availability_id,o.vehicle_id,c.approach_min
          FROM freight.offers o JOIN freight.match_candidates c USING(run_id,driver_id)
         WHERE o.request_id=%s AND o.revision=%s AND o.response='PENDING' AND o.expires_at>%s
    """, (request_id, revision, at)).fetchall()
    invalid = []
    if pending:
        order, _ = _request(conn, request_id, revision)
        result, live_rows = _evaluate(order, mode, "recheck", at, lookup)
        live = {c["availability_id"]: c for c in live_rows}
        # 더 가까운 새 근무가 생겨도 이미 보낸 근무의 유효성을 독립적으로 확인한다.
        shifts = {c["driver_id"]: c["feature_snapshot"]["by_availability"] for c in result["candidates"]}
        for oid, driver, shift, vehicle, approach in pending:
            # 더 긴 접근은 이미 잡아 둔 운행 구간을 벗어난다. 새로 계산할 때까지 제외한다.
            codes = shifts.get(driver, {}).get(shift)
            if (codes is None or any(code != "OFF_DUTY" for code in codes)
                    or live[shift]["vehicle_id"] != vehicle
                    or approach is None or live[shift]["approach_min"] > approach):
                invalid.append(oid)
    conn.execute("SELECT freight.refresh_initial(%s,%s,%s::text[])", (request_id, at, invalid))


def active(conn, *, driver_id, lookup_for, demo_at=None):
    """인증된 기사 본인에게 공개된 자동 배차콜. lookup_for(요청 번호)는 근무 조회 함수를 돌려준다."""
    with conn.transaction():
        requests = conn.execute("""
            SELECT request_id FROM freight.offers JOIN freight.request_revisions USING(request_id,revision)
            WHERE driver_id=%s AND response='PENDING' AND match_mode='INITIAL'
              AND dispatch_mode='AUTO' ORDER BY request_id
        """, (driver_id,)).fetchall()
        for (rid,) in requests:
            recheck(conn, rid, lookup_for(rid), demo_at=demo_at)
        cursor = conn.execute("SELECT * FROM freight.active_initial(%s,%s)", (driver_id, demo_at))
        columns = [c.name for c in cursor.description]
        checked = {r[0] for r in requests}
        cards = (dict(zip(columns, row)) for row in cursor)
        return [card for card in cards if card["request_id"] in checked]


def respond(conn, *, driver_id, offer_id, response, lookup_for, demo_at=None):
    """기사의 응답 재전송은 기존 결과를 돌려준다. 실패 시 갱신과 확정 기록까지 함께 되돌린다."""
    if response not in ("ACCEPTED", "REJECTED"):
        raise ContractError("INVALID_RESPONSE", ["response"])
    with conn.transaction():
        row = conn.execute("""
            SELECT request_id,response FROM freight.offers JOIN freight.request_revisions USING(request_id,revision)
             WHERE offer_id=%s AND driver_id=%s AND match_mode='INITIAL' AND dispatch_mode='AUTO'
        """, (offer_id, driver_id)).fetchone()
        if not row:
            raise ContractError("OFFER_NOT_FOUND", ["offer_id"])
        if row[1] == "PENDING":
            recheck(conn, row[0], lookup_for(row[0]), demo_at=demo_at)
        code, assignment = conn.execute("SELECT * FROM freight.respond_initial(%s,%s,%s,%s)",
                                        (offer_id, driver_id, response, demo_at)).fetchone()
        return {"result": code, "assignment_id": assignment}
