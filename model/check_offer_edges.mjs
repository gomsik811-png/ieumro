// 저장소 루트에서 실행한다. 임시 npm 환경은 model/IO_CHECKS.md와 같다.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { PGlite } from "@electric-sql/pglite";
import { btree_gist } from "@electric-sql/pglite/contrib/btree_gist";
import { postgis } from "@electric-sql/pglite-postgis";

const fixture = part => JSON.parse(readFileSync("model/fixtures/io_v1/1042." + part + ".json", "utf8"));
const {request, candidates} = fixture("input");
const {run, candidates: decisions} = fixture("output");
const db = new PGlite({extensions: {btree_gist, postgis}});
const rows = async (sql, args) => (await db.query(sql, args)).rows;
const one = async (sql, args) => {
  const result = await rows(sql, args);
  assert.equal(result.length, 1);
  return result[0].v;
};
// 10:15:01 발송을 0초로 두고 실제 대기 없이 시연 시각을 넘긴다.
const at = sec => new Date(Date.parse(run.evaluated_at) + (sec + 1) * 1000).toISOString();
const send = (ttl=600) => one("SELECT send_offers($1,$2,$3) AS v", [run.run_id, at(ttl), at(0)]);
const tick = sec => one("SELECT expire_offers($1) AS v", [at(sec)]);
const status = () => one("SELECT status AS v FROM requests");
const respond = (id, sec, answer="REJECTED", actor=id) => one(
  "SELECT result_code AS v FROM respond_offer($1,$2,$3,$4)", [run.run_id + ":" + id, actor, answer, at(sec)]
);
const visible = (id, sec) => one(
  "SELECT count(*)::int AS v FROM driver_offers($1,$2) WHERE response='PENDING'", [id, at(sec)]
);
const schedule = async () => (await rows(
  "SELECT driver_id,extract(epoch FROM open_at-offered_at)::int AS sec FROM offers WHERE response='PENDING' ORDER BY driver_id"
)).map(r => [r.driver_id, r.sec]);

async function seed() {
  await db.exec(readFileSync("docs/freight_matching_postgis.sql", "utf8"));
  await db.exec("SET search_path = freight, public");
  await db.transaction(async tx => {
    const insert = (table, obj, cols=Object.keys(obj).join(",")) => {
      assert.match(cols, /^[a-z0-9_,]+$/);
      return tx.query("INSERT INTO " + table + "(" + cols + ") SELECT " + cols +
        " FROM jsonb_populate_record(NULL::" + table + ",$1::jsonb)", [JSON.stringify(obj)]);
    };
    await tx.exec("INSERT INTO shippers(shipper_id,display_name) VALUES ('S','시연 화주')");
    for (const id of [request.origin_hub_id, request.destination_hub_id])
      await insert("hubs", {hub_id:id, hub_type:"APC", name:id, address:id, data_mode:"DEMO"});
    await insert("requests", {request_id:request.request_id, shipper_id:"S", current_revision:request.revision, data_mode:"DEMO"});
    await insert("request_revisions", {...request, route_km:260});
    await insert("cargo_items", {cargo_item_id:"food", request_id:request.request_id, revision:request.revision,
      cargo_category:"FOOD", quantity:1, weight_kg:request.weight_kg});
    for (const c of candidates) {
      await insert("drivers", c, "driver_id,approval_status,accepting_calls,data_mode");
      await insert("vehicles", c, "vehicle_id,vehicle_type,capacity_kg,capacity_volume_m3");
      await insert("driver_availability", c, "availability_id,driver_id,vehicle_id,origin_hub_id,destination_hub_id," +
        "available_from,available_to,deadhead_km,approach_min,prefers_destination,data_mode");
    }
    await insert("match_runs", run);
    for (const {score, ...c} of decisions) await insert("match_candidates", {...c, model_score:score});
  });
}

let total = 0;
// 각 사례를 초기 상태에서 시작한다. 롤백 전 지연 제약도 검사한다.
async function test(name, check) {
  await db.exec("BEGIN");
  try {
    await check();
    await db.exec("SET CONSTRAINTS ALL IMMEDIATE");
    total++;
    console.log("PASS", name);
  } finally {
    await db.exec("ROLLBACK");
  }
}

async function rejected(action, reason) {
  await db.exec("SAVEPOINT attempt");
  await assert.rejects(action, reason);
  await db.exec("ROLLBACK TO SAVEPOINT attempt; RELEASE SAVEPOINT attempt");
}

try {
  await seed();
  // 등급과 기사 기호를 구별한다. A등급은 기사 B, B등급은 기사 A, C등급은 기사 H다.
  for (const [grades, expected] of [
    ["ABC", [["A",60],["B",0],["H",180]]],
    ["AB",  [["A",60],["B",0]]],
    ["AC",  [["B",0],["H",60]]],
    ["BC",  [["A",0],["H",120]]],
    ["A",   [["B",0]]],
    ["B",   [["A",0]]],
    ["C",   [["H",0]]],
    ["",    []],
  ]) {
    await test("등급 조합 " + (grades || "후보 없음"), async () => {
      await rows("DELETE FROM match_candidates WHERE eligible AND strpos($1,grade)=0", [grades]);
      await rows("UPDATE match_runs SET eligible_count=$1", [expected.length]);
      assert.equal(await send(), expected.length);
      assert.deepEqual(await schedule(), expected);
      assert.equal(await status(), grades ? "OFFERING" : "ON_HOLD");
    });
  }

  await test("공개 경계와 앞 등급의 수락 기회 유지", async () => {
    await send();
    for (const [driver, when] of [["B",0],["A",60],["H",180]]) {
      assert.equal(await visible(driver, when - 1), 0);
      assert.equal(await visible(driver, when), 1);
      assert.equal(await visible(driver, 181), 1);
    }
    assert.equal(await respond("A",59,"ACCEPTED"), "NOT_OPEN");
    assert.equal(await respond("H",179), "NOT_OPEN");
    assert.equal(await one("SELECT count(*)::int AS v FROM offers WHERE response='PENDING'"), 3);
  });

  await test("조기 공개와 전원 거절 보류, 학습 시간은 실제 공개부터", async () => {
    await send();
    assert.equal(await respond("B",30), "REJECTED");
    assert.deepEqual(await schedule(), [["A",30],["H",150]]);
    assert.equal(await respond("B",31,"ACCEPTED"), "REJECTED");
    assert.equal(await respond("A",40), "REJECTED");
    assert.deepEqual(await schedule(), [["H",40]]);
    assert.equal(await status(), "OFFERING");
    assert.equal(await respond("H",43), "REJECTED");
    assert.equal(await status(), "ON_HOLD");
    assert.deepEqual(await rows("SELECT driver_id,label,response_sec::int AS sec FROM offer_training_examples ORDER BY driver_id"), [
      {driver_id:"A", label:0, sec:10}, {driver_id:"B", label:0, sec:30}, {driver_id:"H", label:0, sec:3},
    ]);
  });

  await test("공개 중인 기사가 남으면 다음 등급을 당기지 않음", async () => {
    await send();
    assert.equal(await respond("A",80), "REJECTED");
    assert.deepEqual(await schedule(), [["B",0],["H",180]]);
    assert.equal(await respond("B",91), "REJECTED");
    assert.deepEqual(await schedule(), [["H",91]]);
  });

  await test("공개 1초 전 콜 중단은 일시 보류, 응답하지 않으면 학습에서 제외", async () => {
    await send();
    await db.exec("UPDATE drivers SET accepting_calls=false WHERE driver_id='A'");
    await tick(59);
    assert.equal(await visible("A",60), 0);
    assert.equal(await respond("A",61,"ACCEPTED"), "OFF_DUTY");
    assert.equal(await one("SELECT count(*)::int AS v FROM offer_training_examples"), 0);
    assert.equal(await respond("B",70), "REJECTED");
    assert.deepEqual(await schedule(), [["A",60],["H",70]]);
    await db.exec("UPDATE drivers SET accepting_calls=true WHERE driver_id='A'");
    assert.equal(await visible("A",71), 1);
  });

  await test("만료 직전과 정각의 응답, 중복 만료 처리", async () => {
    await send();
    assert.equal(await respond("A",599), "REJECTED");
    assert.equal(await respond("B",600,"ACCEPTED"), "EXPIRED");
    assert.equal(await tick(600), 1);
    assert.equal(await tick(601), 0);
    assert.equal(await status(), "ON_HOLD");
    assert.equal(await respond("H",602), "EXPIRED");
    assert.equal(await one("SELECT count(*)::int AS v FROM offers WHERE response='EXPIRED' AND closed_at=expires_at"), 2);
    assert.deepEqual(await rows("SELECT driver_id,label FROM offer_training_examples"), [{driver_id:"A", label:0}]);
  });

  await test("다른 기사 응답·알 수 없는 응답·중복 발송 차단", async () => {
    await send();
    await rejected(() => respond("A",64,"ACCEPTED","H"), /OFFER_NOT_FOUND/);
    await rejected(() => respond("B",65,"UNKNOWN"), /INVALID_RESPONSE/);
    await rejected(() => send(), /ALREADY_OFFERING/);
    assert.deepEqual(await schedule(), [["A",60],["B",0],["H",180]]);
  });

  await test("발송 직전 기사 상태가 바뀌면 일부만 발송하지 않음", async () => {
    await db.exec("UPDATE drivers SET accepting_calls=false WHERE driver_id='H'");
    await rejected(() => send(), /OFF_DUTY/);
    assert.equal(await one("SELECT count(*)::int AS v FROM offers"), 0);
    assert.equal(await status(), "OPEN");
  });

  await test("취소한 요청의 이전 조회로 발송 불가", async () => {
    await db.exec("UPDATE requests SET status='CANCELLED'");
    await rejected(() => send(), /STALE_REQUEST/);
    assert.equal(await one("SELECT count(*)::int AS v FROM offers"), 0);
  });

  await test("점수식의 등급 누락과 점수 역전 차단", async () => {
    // v0.5는 등급이 빠진 평가를 발송 전에 저장 단계에서 막는다.
    await rejected(() => db.exec("UPDATE match_candidates SET grade=NULL WHERE driver_id='H'"), /GRADE_MISMATCH/);
    await db.exec("UPDATE match_candidates SET grade='A' WHERE driver_id='H'");
    await rejected(() => send(), /GRADE_ORDER/);
    assert.equal(await status(), "OPEN");
  });

  await test("거리순 대체 시 전원 즉시 공개", async () => {
    await db.exec("UPDATE match_runs SET policy='DISTANCE',model_version=NULL,fallback_reason='SCORE_UNAVAILABLE';" +
      "UPDATE match_candidates SET grade=NULL,score_parts=NULL,model_score=NULL");
    assert.equal(await send(), 3);
    assert.deepEqual(await schedule(), [["A",0],["B",0],["H",0]]);
  });

  await test("최종 등급 공개 시각이 만료와 같으면 발송 실패", async () => {
    await rejected(() => send(180), err => err.code === "23514" && err.table === "offers");
    assert.equal(await status(), "OPEN");
    assert.equal(await send(181), 3);
    assert.equal(await visible("H",180), 1);
  });

  await test("수락과 배차 저장이 분리되면 커밋 차단", async () => {
    await send();
    await rejected(async () => {
      assert.equal(await respond("B",10,"ACCEPTED"), "ACCEPTED");
      await db.exec("SET CONSTRAINTS ALL IMMEDIATE");
    }, /MISSING_ASSIGNMENT/);
    assert.deepEqual(await schedule(), [["A",60],["B",0],["H",180]]);
  });
  const baseline = total;
  // 원본만 검사한 뒤 별도 서버 함수를 추가한다. 아래 사례는 주기 작업을 실행하지 않는다.
  await db.exec(readFileSync("model/dispatch.sql", "utf8"));
  const active = (id, sec) => rows("SELECT * FROM active_initial($1,$2)", [id, at(sec)]);
  const accept = async (id, sec) => (await rows(
    "SELECT * FROM respond_initial($1,$2,'ACCEPTED',$3)", [run.run_id + ":" + id, id, at(sec)]
  ))[0];
  const noAssignment = async () => assert.equal(await one(
    "SELECT (SELECT count(*) FROM assignments)::int + (SELECT count(*) FROM contracts)::int AS v"
  ), 0);

  await test("기사 화면은 공개 정각부터 본인 제안의 허용된 필드만 표시", async () => {
    await send();
    assert.deepEqual(await active("A",59), []);
    assert.equal((await accept("A",59)).result_code, "NOT_OPEN");
    const cards = await active("A",60);
    assert.equal(cards.length, 1);
    const [card] = cards;
    assert.deepEqual(Object.keys(card).sort(), [
      "offer_id", "request_id", "revision", "origin_hub_id", "destination_hub_id", "required_type",
      "weight_kg", "pickup_at", "expected_unload_at", "offered_krw", "expires_at"
    ].sort());
    assert.equal(card.offer_id, run.run_id + ":A");
    assert.equal(card.request_id, request.request_id);
    assert.equal(card.revision, request.revision);
    assert.equal(card.expected_unload_at.getTime(), Date.parse(fixture("output").expected_unload_at));
    assert.equal((await active("B",60)).length, 1);
    assert.deepEqual(await active("H",60), []);
    await noAssignment();
  });

  for (const fromList of [true, false]) {
    await test("공개 정각 콜 수신 중단 · " + (fromList ? "목록에서 제외" : "목록을 거치지 않은 수락 차단"), async () => {
      await send();
      await db.exec("UPDATE drivers SET accepting_calls=false WHERE driver_id='A'");
      if (fromList) assert.deepEqual(await active("A",60), []);
      assert.equal((await accept("A",60)).result_code, "OFF_DUTY");
      await db.exec("UPDATE drivers SET accepting_calls=true WHERE driver_id='A'");
      assert.equal((await active("A",61)).length, 1);
      assert.deepEqual(await schedule(), [["A",60],["B",0],["H",180]]);
      assert.equal(await one("SELECT count(*)::int AS v FROM offer_training_examples"), 0);
      await noAssignment();
    });
  }

  await test("최상위 등급 OFF 후 다음 등급 즉시 공개, 모두 OFF면 즉시 보류 후 같은 콜 복원", async () => {
    await send();
    await db.exec("UPDATE drivers SET accepting_calls=false WHERE driver_id='B'");
    assert.equal((await active("A",5)).length, 1);
    assert.deepEqual(await schedule(), [["A",5],["B",0],["H",125]]);
    await db.exec("UPDATE drivers SET accepting_calls=false WHERE driver_id IN ('A','H')");
    await active("A",6);
    assert.equal(await status(), "ON_HOLD");
    assert.equal(await one("SELECT count(*)::int AS v FROM offers WHERE response='PENDING'"), 3);
    await db.exec("UPDATE drivers SET accepting_calls=true WHERE driver_id='A'");
    assert.equal((await active("A",7)).length, 1);
    assert.equal(await status(), "OFFERING");
    assert.equal(await one("SELECT count(*)::int AS v FROM offers"), 3);
    await noAssignment();
  });

  await test("모두 OFF 보류 중 수동 만료 후 다시 켜도 복원 안 됨", async () => {
    await send();
    await db.exec("UPDATE drivers SET accepting_calls=false WHERE driver_id IN ('A','B','H')");
    await active("B",5);
    assert.equal(await status(), "ON_HOLD");
    await tick(600);
    await db.exec("UPDATE drivers SET accepting_calls=true WHERE driver_id='B'");
    assert.deepEqual(await active("B",601), []);
    assert.equal(await status(), "ON_HOLD");
    assert.equal(await one("SELECT count(*)::int AS v FROM offers WHERE response='EXPIRED'"), 3);
  });

  await test("OFF 도중 만료된 제안은 ON 후에도 부활하지 않음", async () => {
    await send();
    await db.exec("UPDATE drivers SET accepting_calls=false WHERE driver_id='A'");
    assert.deepEqual(await active("A",60), []);
    assert.equal((await accept("A",599)).result_code, "OFF_DUTY");
    await tick(600);
    await db.exec("UPDATE drivers SET accepting_calls=true WHERE driver_id='A'");
    assert.deepEqual(await active("A",601), []);
    assert.equal((await accept("A",601)).result_code, "EXPIRED");
    await noAssignment();
  });

  await test("만료 작업이 지연돼도 600초 정각에 전체 제안 종료", async () => {
    await send();
    assert.equal((await active("A",599)).length, 1);
    assert.deepEqual(await active("A",600), []);
    assert.equal((await accept("B",600)).result_code, "EXPIRED");
    assert.equal(await status(), "ON_HOLD");
    assert.equal(await one("SELECT count(*)::int AS v FROM offers WHERE response='EXPIRED'"), 3);
    await noAssignment();
  });

  await test("서버의 일정 재검사로 첫 등급 제외 시 다음 등급 조기 공개", async () => {
    await send();
    await rows("SELECT refresh_initial($1,$2,$3::text[])", [request.request_id, at(20), [run.run_id + ":B"]]);
    assert.deepEqual(await schedule(), [["A",20],["H",140]]);
    assert.deepEqual(await active("B",20), []);
    assert.equal((await active("A",20)).length, 1);
    await noAssignment();
  });

  await test("먼저 수락한 기사 한 명만 확정하고 공개 전 마감된 제안은 이력에 남기지 않음", async () => {
    await send();
    const first = await accept("A",80);
    assert.equal(first.result_code, "ACCEPTED");
    assert.ok(first.confirmed_assignment_id);
    assert.deepEqual(await accept("A",81), {result_code:"ALREADY_ACCEPTED", confirmed_assignment_id:first.confirmed_assignment_id});
    assert.equal((await accept("B",82)).result_code, "TAKEN");
    assert.equal(await status(), "ASSIGNED");
    assert.deepEqual(await active("H",180), []);
    assert.equal(await one("SELECT count(*)::int AS v FROM driver_offers('H',$1)", [at(180)]), 0);
    assert.deepEqual(await rows("SELECT request_id,request_revision,driver_id FROM assignments"), [
      {request_id:request.request_id, request_revision:request.revision, driver_id:"A"}
    ]);
    assert.equal(await one("SELECT count(*)::int AS v FROM contracts"), 1);
    assert.deepEqual(await rows("SELECT driver_id,label FROM offer_training_examples"), [{driver_id:"A",label:1}]);
  });
  console.log("PASS", baseline, "base +", total - baseline, "guarded cases / no persistent DB");
} finally {
  await db.close();
}
