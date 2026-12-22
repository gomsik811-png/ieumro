"""임시 PostgreSQL에서 재매칭과 응답을 실행해 1042번의 변화를 기록한다."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from unittest.mock import patch

import psycopg

from .check_offer_race import ORDER, RESULT, ROOT, prepare, temporary_postgres
from .dispatch import active, publish, recheck, respond
from .dispatch_view import render
from .recommendation import ContractError


DEST = ROOT / "model/fixtures/dispatch"
KST = timezone(timedelta(hours=9))
START = datetime(2026, 12, 24, 10, 15, 1, tzinfo=KST)
PICKUP = START.replace(hour=11, minute=0, second=0)
EARLY = PICKUP - timedelta(minutes=30)


@contextmanager
def fails(code):
    try:
        yield
    except ContractError as exc:
        assert exc.code == code, exc
    except psycopg.errors.RaiseException as exc:
        assert exc.diag.message_primary.startswith(code), exc
    else:
        raise AssertionError(f"예상한 거절이 발생하지 않음 {code}")


class Demo:
    def __init__(self, conn, start=START):
        self.conn, self.start = conn, start
        self.drivers = {c["driver_id"]: c.copy() for c in ORDER["candidates"]}
        self.steps = []

    def at(self, sec):
        return self.start + timedelta(seconds=sec)

    def lookup(self, pickup, finish):
        assert finish - pickup == timedelta(hours=4)
        return list(self.drivers.values())

    def send(self, sec=0, **changes):
        options = dict(shipper_id="S", request_id="1042", expected_revision=1, run_id="r2",
                       pickup_at=PICKUP, lookup=self.lookup, demo_at=self.at(sec))
        return publish(self.conn, **{**options, **changes})

    def visible(self, driver, sec):
        return active(self.conn, driver_id=driver, lookup_for=lambda _: self.lookup, demo_at=self.at(sec))

    def respond(self, driver, sec, answer="ACCEPTED", *, run="r2", actor=None):
        return respond(self.conn, driver_id=actor or driver, offer_id=run + ":" + driver, response=answer,
                       lookup_for=lambda _: self.lookup, demo_at=self.at(sec))

    def capture(self, sec, event, states, status="OFFERING", revision=2):
        with self.conn.transaction():
            recheck(self.conn, "1042", self.lookup, demo_at=self.at(sec))
            q = self.conn.execute("""
                SELECT current_revision,selected_pickup_at,status,
                  (SELECT count(*) FROM assignments),(SELECT count(*) FROM contracts)
                FROM requests q JOIN request_revisions r ON (q.request_id,q.current_revision)=(r.request_id,r.revision)
                WHERE q.request_id='1042'
            """).fetchone()
            rows = self.conn.execute("""
                SELECT driver_id,grade,model_score,extract(epoch FROM open_at-offered_at)::int,
                    CASE WHEN response='CANCELLED' THEN cancel_reason
                         WHEN response<>'PENDING' THEN response
                         WHEN NOT EXISTS (SELECT FROM drivers d WHERE d.driver_id=offers.driver_id AND d.accepting_calls) THEN 'PAUSED'
                         WHEN open_at<=%s THEN 'OPEN' ELSE 'WAITING' END
                  FROM offers JOIN match_candidates USING(run_id,driver_id)
                 WHERE request_id='1042' AND revision=%s ORDER BY grade,driver_id
            """, (self.at(sec), q[0])).fetchall()
        assert q[0] == revision and q[2] == status, q
        assert q[3] == q[4] == int(status == "ASSIGNED"), q
        assert {r[0]: r[4] for r in rows} == states, (sec, states, rows)
        self.steps.append(dict(sec=sec, event=event, revision=q[0], pickup=q[1].astimezone(KST).strftime("%H:%M"),
                               status=q[2], assignments=q[3], contracts=q[4], offers=[
                                   dict(driver=d, grade=g, score=float(s) if s is not None else None,
                                        opens=t, state=value) for d, g, s, t, value in rows]))


def normal(d):
    assert d.send()["sent"] == 3
    waiting = dict(B="OPEN", A="WAITING", H="WAITING")
    d.capture(0, "기사 B에게 먼저 공개했습니다. 기사 A와 H는 아직 응답할 수 없습니다.", waiting)
    assert [r["opens"] for r in d.steps[0]["offers"]] == [0, 60, 180]
    assert [r["score"] for r in d.steps[0]["offers"]] == [91.5, 67.3, 29.8]
    assert d.visible("A", 59) == [] and d.respond("A", 59)["result"] == "NOT_OPEN"
    d.capture(59, "기사 A가 1초 일찍 수락을 시도해 거절됐습니다. 제안 3건은 그대로입니다.", waiting)
    card, = d.visible("A", 60)
    assert "recommend_reasons" not in card
    assert not {"grade", "rank", "score", "priority_until", "driver_id"} & set(card)
    assert d.visible("B", 60) and not d.visible("H", 60)
    d.capture(60, "기사 A에게도 공개했습니다. 먼저 받은 기사 B도 계속 수락할 수 있습니다.",
              dict(B="OPEN", A="OPEN", H="WAITING"))
    win = d.respond("A", 80)
    assert win["result"] == "ACCEPTED" and win["assignment_id"]
    d.capture(80, "기사 A가 먼저 수락했습니다. B는 마감됐고 H는 공개 전에 종료됐습니다.",
              dict(B="TAKEN", A="ACCEPTED", H="TAKEN"), "ASSIGNED")
    assert d.respond("B", 81)["result"] == "TAKEN"
    assert d.respond("A", 82) == {"result": "ALREADY_ACCEPTED", "assignment_id": win["assignment_id"]}
    assert not d.visible("H", 180)
    terms, = d.conn.execute("SELECT terms FROM contracts").fetchone()
    assert terms["request_revision"] == 2 and terms["fare_krw"] == 312000
    assert datetime.fromisoformat(terms["pickup_at"]) == PICKUP
    assert d.conn.execute("SELECT driver_id,label,response_sec FROM offer_training_examples").fetchall() == [
        ("A", 1, 20)]


def early(d):
    d.send()
    d.capture(0, "정상 일정에서는 기사 A가 60초, H가 180초에 제안을 받습니다.",
              dict(B="OPEN", A="WAITING", H="WAITING"))
    assert d.respond("B", 20, "REJECTED")["result"] == "REJECTED"
    d.capture(20, "공개된 유일한 기사 B가 거절해 A에게 바로 공개합니다. H도 40초 앞당겨집니다.",
              dict(B="REJECTED", A="OPEN", H="WAITING"))
    assert [r["opens"] for r in d.steps[-1]["offers"]] == [0, 20, 140]
    assert not d.visible("H", 139)
    d.capture(140, "기사 A의 응답 기회를 유지하면서 H에게도 공개했습니다.",
              dict(B="REJECTED", A="OPEN", H="OPEN"))
    d.respond("A", 141, "REJECTED")
    assert d.respond("H", 142, "REJECTED")["result"] == "REJECTED"
    d.capture(142, "세 기사가 모두 거절했습니다. 화주가 다시 비교할 수 있도록 요청을 보류합니다.",
              dict(B="REJECTED", A="REJECTED", H="REJECTED"), "ON_HOLD")


def rematch(d):
    d.drivers.pop("H")
    d.start = START.replace(hour=9, minute=56, second=0)
    assert d.send(-60, pickup_at=None, run_id="r1")["sent"] == 0
    assert d.send(-59, pickup_at=None, run_id="r1")["replayed"]
    d.capture(-60, "희망 시각인 10시에 조건을 만족하는 기사가 없어 요청을 보류했습니다.", {}, "ON_HOLD", 1)
    assert d.send(pickup_at=EARLY)["sent"] == 1
    assert d.send(1, pickup_at=EARLY)["replayed"]
    d.capture(0, "화주가 10시 30분을 선택했습니다. 번호 1042는 유지하고 2차로 다시 조회해 A에게 제안합니다.",
              dict(A="OPEN"))
    win = d.respond("A", 25)
    assert win["result"] == "ACCEPTED"
    assert d.respond("A", 26)["assignment_id"] == win["assignment_id"]
    d.capture(26, "기사 A의 수락을 두 번 받아도 같은 배차 번호를 반환합니다. 계약도 한 건입니다.",
              dict(A="ACCEPTED"), "ASSIGNED")
    assert d.conn.execute("SELECT revision,weight_kg FROM cargo_items ORDER BY revision").fetchall() == [(1,800),(2,800)]
    assert d.conn.execute("SELECT selected_pickup_at FROM request_revisions ORDER BY revision").fetchall() == [
        (EARLY - timedelta(minutes=30),), (EARLY,)]


def expiry(d):
    d.send()
    d.capture(0, "모든 기사의 만료 시각은 같습니다. 이번 시연에서는 발송 후 600초입니다.",
              dict(B="OPEN", A="WAITING", H="WAITING"))
    d.capture(180, "세 기사 모두 응답할 수 있습니다.", dict(B="OPEN", A="OPEN", H="OPEN"))
    assert d.visible("H", 599)
    d.capture(599, "만료 1초 전까지 세 제안이 모두 유효합니다.", dict(B="OPEN", A="OPEN", H="OPEN"))
    assert d.respond("B", 600)["result"] == "EXPIRED"
    d.capture(600, "주기적인 만료 작업이 늦어져도 만료 정각에는 수락이 차단됩니다.",
              dict(B="EXPIRED", A="EXPIRED", H="EXPIRED"), "ON_HOLD")


def off(d):
    d.send()
    d.capture(0, "기사 A는 60초 뒤에 공개될 예정입니다.", dict(B="OPEN", A="WAITING", H="WAITING"))
    d.conn.execute("UPDATE drivers SET accepting_calls=false WHERE driver_id='A'")
    assert not d.visible("A", 60)
    assert d.respond("A", 60)["result"] == "OFF_DUTY"
    d.capture(60, "공개 정각에 콜 수신을 껐습니다. A의 목록과 수락은 차단하되 기존 제안은 내부 대기 상태로 보존합니다.",
              dict(B="OPEN", A="PAUSED", H="WAITING"))
    d.conn.execute("UPDATE drivers SET accepting_calls=true WHERE driver_id='A'")
    assert d.visible("A", 61)
    d.capture(61, "콜을 다시 켜자 아직 만료되지 않은 A의 기존 제안이 돌아왔습니다.",
              dict(B="OPEN", A="OPEN", H="WAITING"))
    d.capture(180, "기사 B가 응답을 기다리는 중이므로 H의 원래 공개 시각을 유지합니다.",
              dict(B="OPEN", A="OPEN", H="OPEN"))


def paused_all(d):
    d.send()
    d.capture(0, "A등급 B 기사에게 먼저 공개합니다.", dict(B="OPEN", A="WAITING", H="WAITING"))
    d.conn.execute("UPDATE drivers SET accepting_calls=false WHERE driver_id='B'")
    assert d.visible("A", 5)
    d.capture(5, "B 기사가 수신을 중단하자 B등급 A 기사에게 즉시 공개합니다.", dict(B="PAUSED", A="OPEN", H="WAITING"))
    d.conn.execute("UPDATE drivers SET accepting_calls=false WHERE driver_id IN ('A','H')")
    assert not d.visible("A", 6)
    d.capture(6, "응답 가능한 기사가 없어 즉시 보류합니다. 원래 만료는 그대로입니다.",
              dict(B="PAUSED", A="PAUSED", H="PAUSED"), "ON_HOLD")
    d.conn.execute("UPDATE drivers SET accepting_calls=true WHERE driver_id='A'")
    assert d.visible("A", 7)
    d.capture(7, "A 기사가 ON으로 돌아와 같은 콜을 복원합니다.",
              dict(B="PAUSED", A="OPEN", H="PAUSED"))
    d.conn.execute("UPDATE drivers SET accepting_calls=false WHERE driver_id='A'")
    d.capture(8, "전체 OFF로 다시 보류합니다.", dict(B="PAUSED", A="PAUSED", H="PAUSED"), "ON_HOLD")
    d.capture(600, "공통 만료 정각에 모두 마감합니다.", dict(B="EXPIRED", A="EXPIRED", H="EXPIRED"), "ON_HOLD")
    d.conn.execute("UPDATE drivers SET accepting_calls=true WHERE driver_id IN ('A','B','H')")
    assert not d.visible("A", 601)
    d.capture(601, "만료 뒤 ON이어도 제안이 복원되지 않습니다.", dict(B="EXPIRED", A="EXPIRED", H="EXPIRED"), "ON_HOLD")


SCENARIOS = [
    (normal, "첫 수락 확정", "기사 B가 먼저 봐도, 60초부터는 기사 A도 수락할 수 있습니다."),
    (early, "조기 공개", "공개된 기사가 모두 거절하면 이후 등급의 대기 시간을 함께 줄입니다."),
    (rematch, "시간 변경", "기사 H를 제외한 기본 시연입니다. 미리보기만으로는 차수가 바뀌지 않습니다."),
    (expiry, "공통 만료", "마지막 등급이 공개된 뒤에도 모든 제안은 같은 시각에 마감합니다."),
    (off, "수신 중단", "제안이 열리는 순간과 수락 직전에 운행 조건을 다시 확인합니다."),
    (paused_all, "즉시 보류와 자동 복원", "OFF 기사는 공개를 막지 않으며 전체 OFF일 때는 공통 만료를 유지해 보류합니다."),
]


def revision_and_retry(d):
    d.send()
    assert d.send(2)["replayed"]
    with fails("RUN_CONFLICT"):
        d.send(2, ttl_seconds=700)
    with fails("ALREADY_OFFERING"):
        d.send(3, pickup_at=None, expected_revision=2, run_id="other")
    with fails("REQUEST_NOT_FOUND"):
        d.send(4, shipper_id="other")
    with fails("STALE_REQUEST"):
        d.send(5, run_id="stale")
    with fails("OFFER_NOT_FOUND"):
        d.respond("A", 6, actor="B")
    with fails("INVALID_RESPONSE"):
        d.respond("B", 7, "TAKEN")
    assert d.send(10, run_id="r3", expected_revision=2, pickup_at=EARLY)["sent"] == 1
    for driver in "ABH":
        assert d.respond(driver, 12)["result"] == "REVISED"
    assert d.conn.execute("SELECT count(*) FROM offers WHERE cancel_reason='REVISED'").fetchone() == (3,)
    assert d.respond("A", 15, run="r3")["result"] == "ACCEPTED"
    with fails("REQUEST_LOCKED"):
        d.send(16, run_id="r4", expected_revision=3)


def atomic_failure(d):
    d.send()
    def broken(*_):
        raise TimeoutError("test")

    options = dict(run_id="r3", expected_revision=2, pickup_at=EARLY)
    try:
        d.send(5, lookup=broken, **options)
    except TimeoutError:
        pass
    else:
        raise AssertionError("조회 장애를 후보 없음으로 처리했습니다.")
    with fails("LOOKUP_UNAVAILABLE"):
        d.send(6, lookup=lambda *_: None, **options)
    d.conn.execute("UPDATE drivers SET accepting_calls=false WHERE driver_id='A'")
    with fails("OFF_DUTY"):
        d.send(7, **options)
    assert d.conn.execute("SELECT count(*) FROM request_revisions").fetchone() == (2,)
    assert d.conn.execute("SELECT count(*) FROM offers WHERE response='PENDING'").fetchone() == (3,)
    assert d.conn.execute("SELECT current_revision,status FROM requests").fetchone() == (2, "OFFERING")
    d.conn.execute("UPDATE drivers SET accepting_calls=true WHERE driver_id='A'")
    assert d.send(10, **options)["sent"] == 1


def validation(d):
    d.start = START.replace(hour=9)
    for invalid in (EARLY - timedelta(minutes=30), EARLY + timedelta(seconds=1),
                    PICKUP + timedelta(minutes=30), EARLY.replace(tzinfo=None)):
        with fails("INVALID_PICKUP"):
            d.send(pickup_at=invalid)
    for invalid in (0, True, 180):
        with fails("INVALID_EXPIRY"):
            d.send(ttl_seconds=invalid)
    assert d.conn.execute("SELECT current_revision,status FROM requests").fetchone() == (1, "OPEN")
    d.conn.execute("UPDATE request_revisions SET route_km=NULL")
    with fails("ROUTE_DISTANCE_REQUIRED"):
        d.send()
    assert d.conn.execute("SELECT count(*) FROM offers").fetchone() == (0,)


def fresh_conditions(d):
    d.send()
    d.drivers["A"]["approach_min"] = 20
    d.drivers["H"]["current_unload_at"] = PICKUP.isoformat()
    d.drivers["B"].update(driver_state="RESERVED", next_pickup_at="2026-12-24T15:09:00+09:00", transfer_min=10)
    assert d.respond("B", 1)["result"] == "INELIGIBLE"
    assert d.conn.execute("SELECT status FROM requests").fetchone() == ("ON_HOLD",)
    assert d.conn.execute("SELECT count(*) FROM offers WHERE cancel_reason='INELIGIBLE'").fetchone() == (3,)
    assert d.conn.execute("SELECT model_score FROM match_candidates WHERE driver_id='B'").fetchone()[0] == 91.5


def changed_vehicle(d):
    d.send()
    d.drivers["B"]["vehicle_id"] = "replacement"
    assert d.respond("B", 30)["result"] == "INELIGIBLE"
    assert d.visible("A", 30)
    d.drivers["A"]["prefers_destination"] = True
    assert d.visible("A", 31)
    assert d.conn.execute("SELECT grade FROM match_candidates WHERE driver_id='A'").fetchone() == ("B",)


def expiry_before_change(d):
    d.send()
    d.send(600, expected_revision=2, pickup_at=EARLY, run_id="r3")
    assert d.respond("B", 601)["result"] == "EXPIRED"
    assert d.conn.execute("SELECT current_revision FROM requests").fetchone() == (3,)


def renew(d):
    d.send()
    # 10:25:01 재조회. H가 35분 이동하면 상차 시각보다 1초 늦으므로 A·B만 다시 받는다.
    assert d.send(600, expected_revision=2, pickup_at=None, run_id="same-slot")["sent"] == 2
    assert d.conn.execute("SELECT driver_id FROM offers WHERE run_id='same-slot' ORDER BY driver_id").fetchall() == [
        ("A",), ("B",)]
    assert d.respond("A", 601)["result"] == "EXPIRED"
    assert d.respond("B", 602, run="same-slot")["result"] == "ACCEPTED"


def fallback(d):
    with patch("model.scoring.score_candidate", side_effect=ArithmeticError):
        d.send()
    assert d.conn.execute("SELECT policy FROM match_runs").fetchone() == ("DISTANCE",)
    assert d.conn.execute("SELECT count(*) FROM offers WHERE open_at=offered_at").fetchone() == (3,)
    assert d.respond("H", 1)["result"] == "ACCEPTED"


def preview_collision(d):
    d.conn.execute("""INSERT INTO match_runs(run_id,request_id,revision,pickup_at,match_mode,policy,
                     data_mode,eligible_count) VALUES('preview','1042',1,%s,'INITIAL','DISTANCE','DEMO',0)""",
                   (EARLY - timedelta(minutes=30),))
    with fails("RUN_CONFLICT"):
        d.send(-1200, run_id="preview", pickup_at=None)


def same_grade(d):
    # 기사 A의 선호를 바꿔 A등급 기사 두 명과 C등급 기사 한 명으로 만든다.
    d.drivers["A"]["prefers_destination"] = True
    d.send()
    assert d.visible("B", 0) and d.visible("A", 0)
    assert d.respond("B", 10, "REJECTED")["result"] == "REJECTED"
    assert d.respond("B", 11)["result"] == "REJECTED"
    assert d.visible("A", 12) and not d.visible("H", 12)
    assert d.respond("A", 15, "REJECTED")["result"] == "REJECTED"
    assert d.visible("H", 15)


def cancelled(d):
    d.send()
    d.conn.execute("UPDATE requests SET status='CANCELLED' WHERE request_id='1042'")
    assert d.respond("B", 65)["result"] == "REQUEST_CANCELLED"
    assert not d.visible("A", 65)
    with fails("REQUEST_LOCKED"):
        d.send(70, expected_revision=2, pickup_at=EARLY, run_id="r3")
    assert d.conn.execute("SELECT count(*) FROM contracts").fetchone() == (0,)


def empty(d):
    assert d.send(lookup=lambda *_: [])["sent"] == 0
    assert d.send(1, lookup=lambda *_: None) == {
        "request_id": "1042", "revision": 2, "sent": 0, "replayed": True}
    assert d.conn.execute("SELECT status FROM requests").fetchone() == ("ON_HOLD",)
    assert d.send(10, expected_revision=2, pickup_at=None, run_id="retry")["sent"] == 3


def late_recheck(d):
    # H는 10:25:00이 출발 한계다. 마감이 더 늦어도 1초 지연되면 제외한다.
    d.send(ttl_seconds=900)
    assert d.visible("H", 599)
    assert not d.visible("H", 600)
    assert d.respond("H", 601)["result"] == "INELIGIBLE"
    assert d.respond("A", 602)["result"] == "ACCEPTED"


def stored_inputs(d):
    # 기사 A에게 일찍 끝나는 근무를 하나 더 준다. 탈락한 근무의 입력도 발송 기록에 남아야 한다.
    short = dict(d.drivers["A"], availability_id="short", available_to=PICKUP.replace(hour=14).isoformat())
    sent = [*d.lookup(PICKUP, PICKUP + timedelta(hours=4)), short]
    expected = {}
    for row in json.loads(json.dumps(sent)):
        expected.setdefault(row["driver_id"], {})[row["availability_id"]] = row
    assert d.send(lookup=lambda *_: sent)["sent"] == 3
    d.drivers["A"].update(prefers_destination=True, deadhead_km=1)
    assert d.respond("A", 60)["result"] == "ACCEPTED"
    saved = dict(d.conn.execute("SELECT driver_id,feature_snapshot FROM match_candidates").fetchall())
    assert saved.keys() == expected.keys() and len(saved) == 6
    for driver, snapshot in saved.items():
        inputs = snapshot["inputs_by_availability"]
        assert inputs.keys() == snapshot["by_availability"].keys() == expected[driver].keys()
        for shift, values in inputs.items():
            assert not {"driver_id", "availability_id", "data_mode", "approval_status"} & values.keys()
            assert values.items() <= expected[driver][shift].items() and len(values) == len(short) - 4
    assert saved["A"]["by_availability"]["short"] == ["TOO_LATE"]
    assert saved["A"]["inputs_by_availability"]["av-A"]["prefers_destination"] is False


def training_slack(d):
    # 기사 B는 15시에 하차하고 17시 30분에 근무를 마치지만, 15시 30분 예약지까지 20분을 이동해야 한다.
    d.drivers["B"].update(driver_state="RESERVED", next_pickup_at="2026-12-24T15:30:00+09:00", transfer_min=20)
    d.send()
    assert d.respond("B", 0)["result"] == "ACCEPTED"
    assert d.conn.execute("SELECT count(*) FROM auto_training_examples").fetchone() == (0,)
    # 시연 기록은 학습 뷰에 나오지 않는다. 뷰의 값만 보려고 잠깐 실측으로 바꾼다.
    with d.conn.transaction(force_rollback=True):
        d.conn.execute("SET LOCAL session_replication_role=replica")
        d.conn.execute("UPDATE offers SET data_mode='REAL'")
        assert d.conn.execute(
            "SELECT remaining_min,slack_min,label FROM auto_training_examples").fetchall() == [(150, 10, 1)]


CHECKS = [revision_and_retry, atomic_failure, validation, fresh_conditions, changed_vehicle,
          expiry_before_change, renew, fallback, preview_collision, same_grade, cancelled, empty, late_recheck,
          stored_inputs, training_slack]


def exercise(conn, case):
    with conn.transaction(force_rollback=True):
        d = Demo(conn)
        case(d)
        conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
        print("PASS", case.__name__)
        return d.steps


def run(pg_bin, write):
    if not __debug__:
        raise RuntimeError("시험을 실행할 때 Python 최적화를 해제하세요.")
    with temporary_postgres(pg_bin) as connect, connect("postgres") as conn:
        prepare(conn, published=False)
        conn.execute((ROOT / "model/dispatch.sql").read_text(encoding="utf-8"))
        cases = [{"key": fn.__name__, "title": title, "note": note, "steps": exercise(conn, fn)}
                 for fn, title, note in SCENARIOS]
        for fn in CHECKS:
            exercise(conn, fn)
    report = {"cases": cases}
    outputs = {"steps.json": json.dumps(report, ensure_ascii=False, indent=2) + "\n",
               "등급별공개.html": render(report)}
    for name, content in outputs.items():
        path = DEST / name
        if write:
            DEST.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
        else:
            assert path.read_text(encoding="utf-8") == content, name
    print("PASS", len(CHECKS) + len(cases), "cases;", sum(len(c["steps"]) for c in cases), "steps")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pg-bin", required=True, type=Path)
    parser.add_argument("--write", action="store_true", help="검증을 통과한 기록과 HTML을 다시 생성")
    args = parser.parse_args()
    run(args.pg_bin.resolve(), args.write)
