// 저장소 최상위에서 실행. 임시 npm 환경은 model/IO_CHECKS.md와 같다.
// DB 경계 시험 전용. 원본 스키마와 시연 SQL을 메모리에서만 실행한다.
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {readFileSync} from "node:fs";

const read = path => readFileSync(path, "utf8");
const {input, initial, after} = JSON.parse(read("model/fixtures/consolidation/scenario6.json"));
const {trip, requests, rules, rule_version} = input;
const {driver_id, vehicle_id, trip_id, data_mode, route_source, orders, stops, segments} = trip;
const all = [...orders, ...requests];
assert.equal(data_mode, "DEMO");

// DB는 배차 한 건마다 경로를 한 차수씩 확정한다. 기획서가 생략한 1·2차도
// 같은 계산기로 재현한다. 기존 주문을 재생할 때만 추가 비용 5천 원을 가정한다.
const python = `
from copy import deepcopy
from datetime import datetime, timedelta
import json, sys
from model.consolidation import evaluate_add_ons
from model.consolidation_examples import scenario_after

data = json.loads(sys.stdin.buffer.read())
history = []
for n in [1, 2]:
    replay = deepcopy(data)
    t = replay["trip"]
    extra = t["orders"][n]
    t["orders"] = t["orders"][:n]
    t["current_route_revision"] = n
    at = datetime.fromisoformat(data["evaluated_at"]) - timedelta(minutes=3-n)
    replay.update(batch_id=f"history-{n}", evaluated_at=at.isoformat())
    extra.update(status="OPEN", additional_cost_krw=5000, cost_source="DEMO",
                 cost_calculated_at=replay["evaluated_at"])
    replay["requests"] = [extra]
    history.append(evaluate_add_ons(replay))
print(json.dumps([*history, evaluate_add_ons(data), evaluate_add_ons(scenario_after(data))]))
`;
const [first, second, actual, reevaluated] = JSON.parse(execFileSync("uv", [
  "run", "--python", "3.12", "--with-requirements", "model/requirements-io.txt",
  "python", "-B", "-c", python
], {input:JSON.stringify(input), encoding:"utf8"}));
assert.deepEqual(actual, initial);
assert.deepEqual(reevaluated, after);

const insert = (tx, table, row, columns=Object.keys(row).join(",")) => {
  // 테이블과 열은 스크립트 내부의 고정 목록이다. 값만 JSON으로 전달한다.
  assert.match(columns, /^[a-z0-9_,]+$/);
  return tx.query("INSERT INTO " + table + "(" + columns + ") SELECT " + columns +
    " FROM jsonb_populate_record(NULL::" + table + ", $1::jsonb)", [JSON.stringify(row)]);
};
const offset = (at, seconds) => new Date(Date.parse(at) + seconds * 1000).toISOString();
const availability_id = "G-shift";
const source = id => all.find(r => r.request_id === id);

async function seed(tx) {
  for (const {hub_id} of stops)
    await insert(tx, "hubs", {hub_id, hub_type:"WAREHOUSE", name:hub_id, address:hub_id, data_mode});
  await insert(tx, "drivers", trip, "driver_id,approval_status,accepting_calls,data_mode");
  await insert(tx, "vehicles", trip, "vehicle_id,vehicle_type,capacity_kg,capacity_volume_m3," +
    "cargo_bay_length_m,cargo_bay_width_m,cargo_bay_height_m");
  await insert(tx, "driver_availability", {availability_id, driver_id, vehicle_id, data_mode,
    origin_hub_id:stops[0].hub_id, destination_hub_id:stops.at(-1).hub_id,
    available_from:trip.available_from, available_to:trip.available_to, deadhead_km:0, approach_min:0});
  for (const rule of rules)
    await insert(tx, "cargo_compatibility", {...rule, rule_version}, "cargo_category_a,cargo_category_b,decision,rule_version");
  for (const r of all) {
    const {request_id, revision, items} = r;
    const shipper_id = "shipper-" + request_id;
    await insert(tx, "shippers", {shipper_id, display_name:shipper_id});
    await insert(tx, "requests", {request_id, shipper_id, current_revision:r.current_revision, data_mode});
    // 별도 요청의 drive_min은 이동 시간 합으로 채운다. 제외할 역방향도 같은 시간을 가정한다.
    const [i,j] = [r.origin_hub_id,r.destination_hub_id].map(id => stops.findIndex(s => s.hub_id === id));
    const drive_min = segments.slice(Math.min(i,j), Math.max(i,j)).reduce((sum,s) => sum+s.segment_min, 0);
    await insert(tx, "request_revisions", {...r, drive_min, cargo_category:items[0].cargo_category},
      "request_id,revision,origin_hub_id,destination_hub_id,required_type,weight_kg,volume_m3,cargo_category," +
      "allow_consolidation,preferred_at,latest_at,selected_pickup_at,delivery_deadline_at,load_min,drive_min,unload_min,fare_krw");
    for (const [idx, item] of items.entries())
      await insert(tx, "cargo_items", {...item, cargo_item_id:request_id+"-"+idx, request_id, revision},
        "cargo_item_id,request_id,revision,cargo_category,quantity,weight_kg,volume_m3,length_m,width_m,height_m");
  }
}

// 한 조회마다 기사 G 한 명만 평가한다. 기사 내 요청 순위는 v_trip_add_on_ranking으로 얻는다.
async function saveEvaluation(tx, c) {
  const {run_id, request_id, revision, evaluated_at, eligible, reason_codes, route_candidate_id} = c;
  const mode = route_candidate_id ? "ADD_ON" : "INITIAL";
  await insert(tx, "match_runs", {run_id, request_id, revision, evaluated_at, data_mode, match_mode:mode,
    policy:route_candidate_id ? "ADDITIONAL_PROFIT" : "DISTANCE", eligible_count:Number(eligible),
    pickup_at:source(request_id).selected_pickup_at});
  await insert(tx, "match_candidates", {run_id, driver_id, vehicle_id, availability_id, eligible, reason_codes,
    rank:eligible ? 1 : null, route_candidate_id:eligible ? route_candidate_id : null, feature_snapshot:{mode}});
  if (route_candidate_id)
    await insert(tx, "route_candidates", c, "run_id,driver_id,vehicle_id,trip_id,base_route_revision,route_candidate_id," +
      "match_type,eligible,reason_codes,evaluated_at,route_source,proposed_stops,proposed_segments,route_overlap_ratio," +
      "detour_km,detour_min,remaining_capacity_kg,remaining_volume_m3,additional_fare_krw,additional_cost_krw," +
      "cost_source,cost_calculated_at,delivery_slack_min,cargo_compatible,load_factor_gain,rule_version");
}

const offer = (tx, c) => insert(tx, "offers", {
  offer_id:c.run_id, run_id:c.run_id, driver_id, vehicle_id, request_id:c.request_id, revision:c.revision, data_mode,
  match_mode:c.route_candidate_id ? "ADD_ON" : "INITIAL", route_candidate_id:c.route_candidate_id,
  trip_id:c.trip_id, base_route_revision:c.base_route_revision, offered_krw:source(c.request_id).fare_krw,
  offered_at:offset(c.evaluated_at,1), expires_at:offset(c.evaluated_at,601)
});
const respond = async (tx, c) => (await tx.query(
  "SELECT * FROM respond_offer($1,$2,'ACCEPTED',$3)", [c.run_id, driver_id, offset(c.evaluated_at,2)]
)).rows[0];

async function confirm(tx, c, plan) {
  assert.equal((await respond(tx, c)).result_code, "ACCEPTED");
  await saveRoute(tx, c, plan);
}

async function saveRoute(tx, c, {stops, segments}) {
  const route_revision = (c.base_route_revision ?? 0) + 1;
  const route = {trip_id, route_revision};
  const reserved_from = stops[0].planned_arrival_at;
  const reserved_to = stops.at(-1).planned_departure_at;
  if (route_revision === 1)
    await insert(tx, "trips", {trip_id, driver_id, vehicle_id, reserved_from, reserved_to, data_mode});
  else
    await tx.query("UPDATE trips SET reserved_to=$1 WHERE trip_id=$2", [reserved_to, trip_id]);
  const order = {trip_id, request_id:c.request_id, request_revision:c.revision, assignment_id:"as-"+c.request_id};
  const actions = stops.flatMap(s => s.actions).filter(a => a.request_id === c.request_id);
  await insert(tx, "assignments", {...order, driver_id, vehicle_id, offer_id:c.run_id, joined_revision:route_revision,
    assigned_at:offset(c.evaluated_at,2), reserved_from:actions[0].started_at, reserved_to:actions[1].finished_at});
  await insert(tx, "trip_orders", order);
  await insert(tx, "route_revisions", {...route, route_source, total_min:(Date.parse(reserved_to)-Date.parse(reserved_from))/60000});
  const stopId = seq => "stop-" + route_revision + "-" + seq;
  for (const {stop_seq, hub_id, planned_arrival_at, planned_departure_at, actions} of stops) {
    const stop_id = stopId(stop_seq);
    await insert(tx, "trip_stops", {...route, stop_id, stop_seq, hub_id, planned_arrival_at, planned_departure_at});
    for (const {action_seq, request_id, action_type} of actions)
      await insert(tx, "trip_stop_actions", {...route, stop_id, action_seq, request_id, action_type});
  }
  // DB 트리거가 작업 순서로 중량·부피를 독립적으로 재계산하고 하나라도 다르면 거부한다.
  for (const s of segments)
    await insert(tx, "trip_segments", {...route, ...s, from_stop_id:stopId(s.segment_seq), to_stop_id:stopId(s.segment_seq+1)},
      "trip_id,route_revision,segment_seq,from_stop_id,to_stop_id,segment_km,segment_min," +
      "loaded_weight_kg,remaining_capacity_kg,loaded_volume_m3,remaining_volume_m3");
  await tx.query("UPDATE route_revisions SET confirmed=true WHERE trip_id=$1 AND route_revision=$2",
    [trip_id, route_revision]);
}

const start = {request_id:orders[0].request_id, revision:orders[0].revision, evaluated_at:offset(first.evaluated_at,-10),
  eligible:true, reason_codes:[], run_id:"initial"};
const history = [[start, first.baseline], [first.candidates[0], second.baseline],
                 [second.candidates[0], initial.baseline]];

// 같은 시드와 확정 SQL을 두 세션 시험에서도 쓴다. 실행과 수락 결과 검사는 PostgreSQL에서 한다.
if (process.argv.includes("--race-plan")) {
  const setup = [], accept = {};
  const record = commands => ({query(sql, params) {
    commands.push([sql, params]);
    return {rows:[]};
  }});
  const tx = record(setup);
  await seed(tx);
  for (const [c, plan] of history) {
    await saveEvaluation(tx, c);
    await offer(tx, c);
    await respond(tx, c);
    await saveRoute(tx, c, plan);
  }
  for (const c of initial.candidates.filter(c => c.eligible)) {
    await saveEvaluation(tx, c);
    await offer(tx, c);
    const commands = accept[c.request_id] = [];
    await respond(record(commands), c);
    await saveRoute(record(commands), c, {stops:c.proposed_stops, segments:c.proposed_segments});
  }
  // 큰 JSON도 파이프에 모두 기록된 후 종료한다.
  await new Promise(resolve => process.stdout.write(JSON.stringify({setup, accept}), resolve));
  process.exit(0);
}

const {PGlite} = await import("@electric-sql/pglite");
const {btree_gist} = await import("@electric-sql/pglite/contrib/btree_gist");
const {postgis} = await import("@electric-sql/pglite-postgis");
const db = new PGlite({extensions:{btree_gist, postgis}});
const query = async (sql, params) => (await db.query(sql, params)).rows;
const contracts = () => query("SELECT assignment_id,contract_fare_krw::int AS fare,terms FROM contracts ORDER BY assignment_id");
const ranked = () => query("SELECT request_id, trip_rank::int AS rank, additional_profit_krw::int AS profit " +
  "FROM v_trip_add_on_ranking ORDER BY trip_rank");
const candidate = id => initial.candidates.find(c => c.request_id === id);

async function checkBatch(batch) {
  await db.transaction(async tx => {
    for (const c of batch.candidates) await saveEvaluation(tx, c);
  });
  const saved = await query("SELECT to_jsonb(rc) AS item FROM route_candidates rc WHERE base_route_revision=$1",
    [batch.base_route_revision]);
  assert.equal(saved.length, batch.candidates.length);
  for (const {item} of saved) {
    const c = batch.candidates.find(c => c.route_candidate_id === item.route_candidate_id);
    assert.ok(c);
    // additional_profit_krw는 DB 생성 열이다. Python이 계산한 값과 대조한다.
    for (const [key, value] of Object.entries(item)) {
      if (key === "proposed_geom") assert.equal(value, null); // 지도 표시는 시연 범위 밖
      else if (["evaluated_at", "cost_calculated_at"].includes(key))
        assert.equal(Date.parse(value), Date.parse(c[key]), key);
      else assert.deepEqual(value, c[key], c.request_id + "." + key);
    }
  }
  const rank = await ranked();
  assert.deepEqual(rank.map(r => r.request_id), batch.ranked_request_ids);
  assert.deepEqual(rank, batch.candidates.filter(c => c.eligible).sort((a,b) => a.rank-b.rank)
    .map(c => ({request_id:c.request_id, rank:c.rank, profit:c.additional_profit_krw})));
  const routes = await query("SELECT count(*)::int AS n FROM v_add_on_ranking WHERE route_rank=1");
  assert.equal(routes[0].n, rank.length);
}
async function checkTrip(batch, expectedWeights) {
  const result = await query("SELECT to_jsonb(t) AS item FROM v_trip_loads t ORDER BY segment_seq");
  assert.deepEqual(result.map(r => r.item.loaded_weight_kg), expectedWeights);
  for (const {item} of result) {
    assert.equal(item.route_revision, batch.base_route_revision);
    const s = batch.baseline.segments[item.segment_seq - 1];
    for (const k of ["loaded_weight_kg","loaded_volume_m3","remaining_capacity_kg","remaining_volume_m3"])
      assert.equal(item[k], s[k], k);
  }
}

try {
  await db.exec(read("docs/freight_matching_postgis.sql"));
  await db.exec(read("docs/freight_matching_postgis_demo.sql")); // 자체 ROLLBACK
  await db.exec(read("model/consolidation.sql"));
  await db.exec("SET search_path = freight, public");
  assert.deepEqual(await query("SELECT trip_id FROM trips"), []);
  await db.transaction(seed);

  // 최초 주문 1051부터 1052, 1053을 차례대로 넣어 확정 운행을 만든다.
  for (const [c, plan] of history) {
    assert.equal(c.eligible, true, c.request_id);
    await db.transaction(async tx => {
      await saveEvaluation(tx, c);
      await offer(tx, c);
      await confirm(tx, c, plan);
    });
  }
  await checkTrip(initial, [2000,3000,4500,3500]);
  const original = await contracts();
  assert.equal(original.length, 3);
  await checkBatch(initial);
  assert.deepEqual(await ranked(), [{request_id:"1061",rank:1,profit:75000},{request_id:"1062",rank:2,profit:57000}]);
  await assert.rejects(offer(db, candidate("1063")), /INELIGIBLE_CANDIDATE/);
  console.log("PASS 원본 시연 SQL · 1~3차 배차 · 경로 후보 5건 저장 · 순위 1061, 1062 · 1063 제안 거부");

  // 기사가 직접 찾은 요청의 최초 배차 공개 상태는 바꾸지 않는다.
  const chosen = candidate("1061"), other = candidate("1062");
  await db.transaction(async tx => {
    await offer(tx, chosen);
    await offer(tx, other);
  });
  const proposal = {stops:chosen.proposed_stops, segments:chosen.proposed_segments};
  assert.deepEqual(await query("SELECT close_stale_add_ons($1) AS n",[trip_id]), [{n:0}]);
  // 수락 뒤 적재값을 잘못 전송하면 배차·계약·취소를 포함한 트랜잭션 전체가 취소되어야 한다.
  const corrupt = structuredClone(proposal);
  corrupt.segments[1].loaded_weight_kg++;
  await assert.rejects(db.transaction(tx => confirm(tx, chosen, corrupt)), /SEGMENT_LOAD_MISMATCH/);
  await checkTrip(initial, [2000,3000,4500,3500]);
  assert.deepEqual(await contracts(), original);
  assert.deepEqual(await query("SELECT request_id FROM offers WHERE response='PENDING' ORDER BY request_id"),
    [{request_id:"1061"},{request_id:"1062"}]);

  await db.transaction(tx => confirm(tx, chosen, proposal));
  await checkTrip(after, [2000,3500,5000,3500]);
  assert.deepEqual(await query("SELECT close_stale_add_ons($1) AS n",[trip_id]), [{n:0}]);
  const updated = await contracts();
  assert.equal(updated.length, 4);
  assert.deepEqual(updated.slice(0,3), original);
  assert.equal(updated[3].fare, 80000);
  assert.deepEqual(await respond(db, chosen), {result_code:"ALREADY_ACCEPTED",confirmed_assignment_id:"as-1061"});
  assert.equal((await respond(db, other)).result_code, "STALE_ROUTE");
  assert.deepEqual(await ranked(), []);
  console.log("PASS 적재량 불일치 전체 롤백 · 4차 2000/3500/5000/3500kg · 기존 계약 3건 보존 · 중복 수락과 이전 제안 차단");

  await checkBatch(after);
  const late = after.candidates.find(c => c.request_id === "1062");
  assert.ok(late.reason_codes.includes("DELIVERY_DEADLINE"));
  assert.equal(late.delivery_slack_min, -5);
  await assert.rejects(offer(db, late), /INELIGIBLE_CANDIDATE/);
  assert.deepEqual(await ranked(), []);
  assert.deepEqual(await query("SELECT count(*)::int AS n FROM trip_orders"), [{n:4}]);
  console.log("PASS 4차 재검사 · 1062 DELIVERY_DEADLINE · 추천 0건 · 같은 운행에 주문과 계약 각 4건");
} finally {
  await db.close();
}
