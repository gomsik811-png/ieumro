// 저장소 루트에서 실행한다. model/IO_CHECKS.md와 같은 두 패키지만 임시 폴더에 설치한다.
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { PGlite } from "@electric-sql/pglite";
import { btree_gist } from "@electric-sql/pglite/contrib/btree_gist";
import { postgis } from "@electric-sql/pglite-postgis";

// 정답표는 계산이 끝난 뒤에만 대조한다. 실제 서버나 사용자의 DB에는 접속하지 않는다.
const python = `
import json
from model.demo_data import demo_inputs, expected_slots
from model.recommendation import to_db_rows
from model.schedule import snapshot_lookup
from model.slots import compare_slots

orders, rows = [], []
for payload, shifts in demo_inputs():
    orders.append(payload["request"])
    comparison = compare_slots(payload, snapshot_lookup(shifts, []))
    rows.extend(to_db_rows(s["result"]) for s in comparison["slots"])
expected = [[rid, at, ids] for (rid, at), ids in expected_slots().items()]
print(json.dumps([orders, shifts, rows, expected]))
`;
const [orders, shifts, rows, expected] = JSON.parse(execFileSync("uv", [
  "run", "--python", "3.12", "--with-requirements", "model/requirements-io.txt",
  "python", "-B", "-c", python
], {encoding: "utf8"}));
assert.equal(orders.length, 3);
assert.equal(shifts.length, 8);
assert.equal(expected.length, 7);

const db = new PGlite({extensions: {btree_gist, postgis}});
try {
  await db.exec(readFileSync("docs/freight_matching_postgis.sql", "utf8"));
  await db.exec("SET search_path = freight, public");
  const query = async sql => (await db.query(sql)).rows;
  const state = () => query(`SELECT q.request_id, q.status, q.current_revision, r.revision, r.selected_pickup_at
    FROM requests q JOIN request_revisions r USING (request_id) ORDER BY q.request_id, r.revision`);
  // 표 이름과 열 이름은 아래 고정 목록 및 내부 출력 스키마에서만 가져온다.
  const insert = (tx, table, obj, cols = Object.keys(obj).join(",")) => {
    assert.match(cols, /^[a-z0-9_,]+$/);
    return tx.query(`INSERT INTO ${table} (${cols}) SELECT ${cols}
      FROM jsonb_populate_record(NULL::${table}, $1::jsonb)`, [JSON.stringify(obj)]);
  };
  await db.transaction(async tx => {
    await tx.exec("INSERT INTO shippers(shipper_id,display_name) VALUES ('S','시연 화주')");
    for (const id of new Set(orders.flatMap(r => [r.origin_hub_id, r.destination_hub_id])))
      await insert(tx, "hubs", {hub_id:id, hub_type:"APC", name:id, address:id, data_mode:"DEMO"});
    for (const r of orders) {
      await insert(tx, "requests", {request_id:r.request_id, shipper_id:"S", current_revision:r.revision, data_mode:"DEMO"});
      await insert(tx, "request_revisions", r);
      await insert(tx, "cargo_items", {cargo_item_id:"item-" + r.request_id, request_id:r.request_id,
        revision:r.revision, cargo_category:"DEMO", quantity:1, weight_kg:r.weight_kg});
    }
    for (const c of shifts) {
      await insert(tx, "drivers", c, "driver_id,approval_status,accepting_calls,data_mode");
      await insert(tx, "vehicles", c, "vehicle_id,vehicle_type,capacity_kg,capacity_volume_m3");
      await insert(tx, "driver_availability", c, "availability_id,driver_id,vehicle_id,origin_hub_id,destination_hub_id," +
        "available_from,available_to,deadhead_km,approach_min,prefers_destination,data_mode");
    }
  });

  const before = await state();
  assert.equal(before.length, 3);
  await db.transaction(async tx => {
    for (const [run, candidates] of rows) {
      await insert(tx, "match_runs", run);
      for (const c of candidates) await insert(tx, "match_candidates", c);
    }
  });
  assert.deepEqual(await state(), before);
  const saved = await query(`SELECT m.request_id, m.pickup_at, m.eligible_count, count(c.driver_id)::int AS tested,
    array_agg(c.driver_id ORDER BY c.driver_id) FILTER (WHERE c.eligible) AS ids
    FROM match_runs m LEFT JOIN match_candidates c USING (run_id)
    GROUP BY m.run_id ORDER BY m.request_id, m.pickup_at`);
  assert.equal(saved.length, 7);
  for (const [id, pickup, ids] of expected) {
    const entry = saved.find(s => s.request_id === id && s.pickup_at.getTime() === Date.parse(pickup));
    assert.ok(entry, id + " " + pickup);
    assert.equal(entry.tested, 8);
    assert.equal(entry.eligible_count, ids.length);
    assert.deepEqual(entry.ids ?? [], ids);
  }
  // DB 기본 열을 제외하고 근무별 원본 사유, 점수, 등급을 포함한 전달 필드 전체를 대조한다.
  const stored = await query("SELECT to_jsonb(c) AS item FROM match_candidates c");
  assert.equal(stored.length, 56);
  for (const [run, candidates] of rows) {
    for (const c of candidates) {
      const item = stored.find(r => r.item.run_id === run.run_id && r.item.driver_id === c.driver_id)?.item;
      assert.equal(item?.feature_snapshot.purpose, "PREVIEW");
      for (const [key, value] of Object.entries(c))
        assert.deepEqual(item[key], value, [run.run_id, c.driver_id, key].join("."));
    }
  }
  const [counts] = await query(`SELECT (SELECT count(*) FROM offers)::int AS offers,
    (SELECT count(*) FROM assignments)::int AS assignments, (SELECT count(*) FROM trips)::int AS trips`);
  assert.deepEqual(counts, {offers:0, assignments:0, trips:0});
  console.log("PASS 3 requests unchanged / 7 preview runs / 56 candidates / 0 offers, assignments, trips");
} finally {
  await db.close();
}
