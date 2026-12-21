// 저장소 루트에서 실행. 이 파일만 임시 npm 폴더에 복사하고 아래 패키지를 설치한다.
// npm install @electric-sql/pglite@0.6.3 @electric-sql/pglite-postgis@0.3.3
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { PGlite } from "@electric-sql/pglite";
import { btree_gist } from "@electric-sql/pglite/contrib/btree_gist";
import { postgis } from "@electric-sql/pglite-postgis";

const read = path => readFileSync(path, "utf8");
const fixture = part => JSON.parse(read(`model/fixtures/io_v1/1042.${part}.json`));
const input = fixture("input");
const python = `
import json, sys
from model.recommendation import recommend, to_db_rows
result = recommend(json.load(sys.stdin))
print(json.dumps([result, *to_db_rows(result)]))
`;
const [actual, run, rows] = JSON.parse(execFileSync("uv", [
  "run", "--python", "3.12", "--with-requirements", "model/requirements-io.txt",
  "python", "-B", "-c", python
], {input: JSON.stringify(input), encoding: "utf8"}));
assert.deepEqual(actual, fixture("output"));

const db = new PGlite({extensions: {btree_gist, postgis}});
try {
  await db.exec(read("docs/freight_matching_postgis.sql"));
  await db.exec("SET search_path = freight, public");
  await db.transaction(async tx => {
    // 키는 검증된 모델 또는 아래 고정 목록에서, 값은 JSON 파라미터에서 가져온다.
    const insert = (table, obj, columns = Object.keys(obj).join(",")) => {
      assert.match(columns, /^[a-z0-9_,]+$/);
      return tx.query(`INSERT INTO ${table} (${columns}) SELECT ${columns}
        FROM jsonb_populate_record(NULL::${table}, $1::jsonb)`, [JSON.stringify(obj)]);
    };
    const r = input.request;
    await tx.exec("INSERT INTO shippers(shipper_id,display_name) VALUES ('S','시연 화주')");
    for (const id of [r.origin_hub_id, r.destination_hub_id])
      await insert("hubs", {hub_id:id, hub_type:"APC", name:id, address:id, data_mode:"DEMO"});
    await insert("requests", {request_id:r.request_id, shipper_id:"S", current_revision:r.revision, data_mode:"DEMO"});
    // 운임 단가용 주행 거리는 요청 DB가 보관한다. 점수 함수에는 보내지 않는다.
    await insert("request_revisions", {...r, route_km:260});
    await insert("cargo_items", {cargo_item_id:"food", request_id:r.request_id, revision:r.revision,
      cargo_category:"FOOD", quantity:1, weight_kg:r.weight_kg});
    for (const c of input.candidates) {
      await insert("drivers", c, "driver_id,approval_status,accepting_calls,data_mode");
      await insert("vehicles", c, "vehicle_id,vehicle_type,capacity_kg,capacity_volume_m3");
      await insert("driver_availability", c, "availability_id,driver_id,vehicle_id,origin_hub_id,destination_hub_id," +
        "available_from,available_to,deadhead_km,approach_min,prefers_destination,data_mode");
    }
    await insert("match_runs", run);
    for (const row of rows) await insert("match_candidates", row);
  });

  const query = async (sql, params) => (await db.query(sql, params)).rows;
  const saved = (await query("SELECT to_jsonb(c) AS item FROM match_candidates c")).map(r => r.item);
  assert.equal(saved.length, 6);
  for (const row of rows) {
    const stored = saved.find(c => c.driver_id === row.driver_id);
    for (const key of Object.keys(row))
      assert.deepEqual(stored[key], row[key], row.driver_id + "." + key);
  }
  // 평가 1초 후 발송. 이후 공개와 응답은 모두 발송 시각 기준이다.
  const after = seconds => new Date(Date.parse(run.evaluated_at) + (1 + seconds) * 1000).toISOString();
  const sent = await query("SELECT send_offers($1,$2,$3) AS n", [run.run_id, after(600), after(0)]);
  assert.equal(sent[0].n, 3);
  const offers = await query(`SELECT driver_id, extract(epoch FROM open_at - $1::timestamptz)::int AS seconds
    FROM offers ORDER BY open_at`, [after(0)]);
  assert.deepEqual(offers.map(o => [o.driver_id, o.seconds]), [["B",0],["A",60],["H",180]]);
  const accept = async (conn, driver, seconds) => (await conn.query(
    "SELECT * FROM respond_offer($1,$2,'ACCEPTED',$3)",
    [run.run_id + ":" + driver, driver, after(seconds)]
  )).rows[0];
  assert.equal((await accept(db, "A", 59)).result_code, "NOT_OPEN");
  assert.equal((await query("SELECT * FROM offers WHERE response='PENDING'")).length, 3);
  assert.equal((await query("SELECT * FROM assignments")).length, 0);
  assert.equal((await query("SELECT * FROM driver_offers('A',$1)", [after(60)])).length, 1);

  // 시연 SQL 4-4. 수락과 운행·배차·확정 경로를 함께 저장하면 DB가 계약서를 만든다.
  // 시연 구간 260km는 추천 입력에 없어 기획서의 고정값을 사용한다.
  await db.transaction(async tx => {
    assert.equal((await accept(tx, "A", 80)).result_code, "ACCEPTED");
    await tx.exec(`
      INSERT INTO trips(trip_id,driver_id,vehicle_id,reserved_from,reserved_to,data_mode)
        SELECT 'T',driver_id,vehicle_id,lower(offer_window(run_id,driver_id)),
               upper(offer_window(run_id,driver_id)),data_mode FROM offers WHERE response='ACCEPTED';
      INSERT INTO assignments(assignment_id,request_id,request_revision,offer_id,driver_id,vehicle_id,
                              trip_id,joined_revision,assigned_at,reserved_from,reserved_to)
        SELECT 'AS',request_id,revision,offer_id,driver_id,vehicle_id,t.trip_id,1,responded_at,
               reserved_from,reserved_to FROM offers o JOIN trips t USING(driver_id,vehicle_id)
         WHERE response='ACCEPTED';
      INSERT INTO trip_orders(trip_id,request_id,request_revision,assignment_id)
        SELECT trip_id,request_id,request_revision,assignment_id FROM assignments;
      INSERT INTO route_revisions(trip_id,route_revision,route_source,total_km,total_min)
        SELECT 'T',1,'DEMO',260,load_min+drive_min+unload_min FROM request_revisions;
      INSERT INTO trip_stops(stop_id,trip_id,route_revision,stop_seq,hub_id,planned_arrival_at,planned_departure_at)
        SELECT 'P','T',1,1,origin_hub_id,selected_pickup_at,selected_pickup_at+make_interval(mins=>load_min)
          FROM request_revisions
        UNION ALL
        SELECT 'D','T',1,2,destination_hub_id,selected_pickup_at+make_interval(mins=>load_min+drive_min),
               selected_pickup_at+make_interval(mins=>load_min+drive_min+unload_min) FROM request_revisions;
      INSERT INTO trip_stop_actions(stop_id,action_seq,trip_id,route_revision,request_id,action_type)
        SELECT 'P',1,'T',1,request_id,'PICKUP' FROM requests
        UNION ALL SELECT 'D',1,'T',1,request_id,'DROPOFF' FROM requests;
      INSERT INTO trip_segments(trip_id,route_revision,segment_seq,from_stop_id,to_stop_id,segment_km,segment_min)
        SELECT 'T',1,1,'P','D',260,drive_min FROM request_revisions;
      UPDATE route_revisions SET confirmed=true WHERE trip_id='T' AND route_revision=1;
    `);
  });
  assert.equal((await accept(db, "B", 120)).result_code, "TAKEN");
  assert.deepEqual(await accept(db, "A", 180), {result_code:"ALREADY_ACCEPTED", confirmed_assignment_id:"AS"});
  assert.equal((await query("SELECT * FROM driver_offers('H',$1)", [after(300)])).length, 0);
  for (const table of ["trips", "assignments", "contracts"])
    assert.equal((await query(`SELECT count(*)::int AS n FROM ${table}`))[0].n, 1, table);
  const [contract] = await query("SELECT terms FROM contracts WHERE version=1 AND assignment_id='AS'");
  assert.equal(contract.terms.request_revision, run.revision);
  assert.equal(Date.parse(contract.terms.pickup_at), Date.parse(run.pickup_at));
  assert.equal(contract.terms.fare_krw, input.request.fare_krw);
  assert.deepEqual(await query(`SELECT driver_id,label,response_sec::int,prefers_destination,
    fare_per_km::int FROM offer_training_examples`),
    [{driver_id:"A", label:1, response_sec:20, prefers_destination:false, fare_per_km:1200}]);
  const [version] = await query("SELECT current_setting('server_version') AS pg, postgis_lib_version() AS gis");
  console.log(`PASS PostgreSQL ${version.pg} / PostGIS ${version.gis} · 1042 후보 6명 · 평가 1초 뒤 발송 · B 0초, A 60초, H 180초 예정`);
  console.log("PASS A 59초 NOT_OPEN, 80초 ACCEPTED · 운행·배차·계약 각 1건 · B TAKEN · A ALREADY_ACCEPTED · H 미노출");
  console.log("PASS 학습 행 1건 · A label=1 response_sec=20 prefers_destination=false");
} finally {
  await db.close();
}
