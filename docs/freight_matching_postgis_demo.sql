-- 이음로 DB v0.5 시연. 신규 설치 또는 v0.4 이관 후 실행한다.
-- PostgreSQL에서 전체 실행. 마지막에 ROLLBACK 하므로 시연용 주문과 차량은 남지 않는다.
-- 시간·거리·운임·부피는 시연을 위해 가정했다. 실제 지도 또는 외부 API를 호출하지 않는다.
-- SQL 도구에서 오류로 중단되면 같은 연결에서 ROLLBACK 후 오류를 확인한다.
BEGIN;
SET LOCAL search_path = freight, public, extensions;
SET LOCAL TIME ZONE 'Asia/Seoul';

-- 1. 서울 → 천안 → 대전 → 대구 → 부산, 최대 적재 5톤
INSERT INTO hubs(hub_id,hub_type,name,address,data_mode)
SELECT 'ex-h'||n,'WAREHOUSE',city,city||' 시연 거점','DEMO'
FROM unnest(ARRAY['서울','천안','대전','대구','부산']) WITH ORDINALITY AS u(city,n);
INSERT INTO drivers(driver_id,display_name,approval_status,accepting_calls,data_mode)
VALUES ('ex-d','시연 기사','APPROVED',true,'DEMO'), ('ex-d2','다른 기사','APPROVED',true,'DEMO');
INSERT INTO vehicles(vehicle_id,vehicle_type,capacity_kg,capacity_volume_m3,cargo_bay_length_m,cargo_bay_width_m,cargo_bay_height_m)
VALUES ('ex-v','DRY',5000,30,6,2.4,2.2),('ex-v2','DRY',5000,30,6,2.4,2.2);
INSERT INTO driver_availability(availability_id,driver_id,vehicle_id,origin_hub_id,destination_hub_id,
                                available_from,available_to,deadhead_km,approach_min,data_mode)
VALUES ('ex-a','ex-d','ex-v','ex-h1','ex-h5','2026-12-24 07:00+09','2026-12-24 18:00+09',5,15,'DEMO');
INSERT INTO cargo_compatibility VALUES ('BOX','BOX','EX-v1','ALLOW');

-- PostGIS 검증용 가상 좌표. 예시 선은 거점을 이은 선이며 실제 도로 경로가 아니다.
INSERT INTO sources(source_id,title,snapshot_id,collected_at)
VALUES ('ex-geo','시연 좌표','DEMO-1','2026-12-23 00:00+09');
INSERT INTO hubs(hub_id,hub_type,name,address,data_mode) VALUES
 ('ex-far','WAREHOUSE','원거리','경로 밖 거점','DEMO'),
 ('ex-near','WAREHOUSE','경로 인근','천안 인근 가상 출입구','DEMO'),
 ('ex-null','WAREHOUSE','좌표 없음','미확인','DEMO');
UPDATE hubs h SET lon=p.x,lat=p.y,coordinate_status='VERIFIED',coordinate_source_id='ex-geo'
FROM (VALUES ('ex-h1',126.98,37.56),('ex-h2',127.15,36.81),('ex-h3',127.38,36.35),
             ('ex-h4',128.60,35.87),('ex-h5',129.07,35.18),('ex-far',126.45,35.15),
             ('ex-near',126.45,35.15)) p(id,x,y) WHERE h.hub_id=p.id;
UPDATE hubs SET access_lon=127.151,access_lat=36.81,access_status='VERIFIED' WHERE hub_id='ex-near';
UPDATE driver_availability SET location_lon=126.985,location_lat=37.56,location_at='2026-12-24 07:25+09'
WHERE availability_id='ex-a';

-- 2. 최초 주문 1건과 추가 주문 3건. 주문 4에 한도 초과·마감 위반·혼적 불가 조건을 차례로 적용한다.
DO $demo$
DECLARE
    k integer; n integer; rid text; mode_code text; w integer;
    src integer; dst integer; fare bigint; start_at timestamptz:='2026-12-24 08:00+09';
    pickup timestamptz; sent timestamptz; stop_plan jsonb; leg_plan jsonb;
    loads integer[]; weights integer[]:=ARRAY[2000,1000,1500,500];
    origins integer[]:=ARRAY[1,2,3,2]; destinations integer[]:=ARRAY[5,4,5,4];
    expected_error text;
BEGIN
    FOR k IN 1..8 LOOP
        n:=least(k,4);
        expected_error:=CASE k WHEN 4 THEN 'SEGMENT_CAPACITY' WHEN 5 THEN 'SEGMENT_VOLUME'
                              WHEN 6 THEN 'DELIVERY_DEADLINE' WHEN 7 THEN 'CARGO_INCOMPATIBLE' END;
        w:=CASE WHEN k=4 THEN 501 ELSE weights[n] END;
        src:=origins[n]; dst:=destinations[n]; rid:='ex-r'||n;
        mode_code:=CASE WHEN n=1 THEN 'INITIAL' ELSE 'ADD_ON' END;
        fare:=50000+n*10000; pickup:=start_at+make_interval(hours=>src-1);
        sent:=start_at-interval '50 minutes'+make_interval(mins=>n*3);
        BEGIN
            IF k=7 THEN UPDATE cargo_compatibility SET decision='DENY' WHERE rule_version='EX-v1'; END IF;
            INSERT INTO shippers(shipper_id,display_name) VALUES ('ex-s'||n,'시연 화주 '||n);
            INSERT INTO requests(request_id,shipper_id,data_mode,created_at)
            VALUES (rid,'ex-s'||n,'DEMO',start_at-interval '2 hours');
            INSERT INTO request_revisions(request_id,revision,origin_hub_id,destination_hub_id,required_type,weight_kg,volume_m3,
              cargo_category,allow_consolidation,preferred_at,latest_at,selected_pickup_at,delivery_deadline_at,
              load_min,drive_min,unload_min,route_km,fare_krw,time_source)
            VALUES (rid,1,'ex-h'||src,'ex-h'||dst,'DRY',w,CASE WHEN k=5 THEN 15 ELSE w/250.0 END,'BOX',true,
              pickup,pickup+interval '15 minutes',pickup,CASE WHEN k=6 THEN start_at+interval '2 hours' ELSE start_at+interval '6 hours' END,
              5,60*(dst-src)-15,5,80*(dst-src),fare,'DEMO');
            INSERT INTO cargo_items(cargo_item_id,request_id,revision,cargo_category,quantity,weight_kg,volume_m3)
            VALUES ('ex-i'||n,rid,1,'BOX',1,w,CASE WHEN k=5 THEN 15 ELSE w/250.0 END);
            INSERT INTO match_runs(run_id,request_id,revision,pickup_at,evaluated_at,match_mode,policy,eligible_count,data_mode)
            VALUES ('ex-run'||n,rid,1,pickup,sent-interval '1 minute',mode_code,
               CASE WHEN n=1 THEN 'DISTANCE' ELSE 'ADDITIONAL_PROFIT' END,1,'DEMO');
            INSERT INTO match_candidates(run_id,driver_id,availability_id,vehicle_id,eligible,feature_snapshot,rank,load_ratio)
            VALUES ('ex-run'||n,'ex-d','ex-a','ex-v',true,jsonb_build_object('weight_kg',w),1,w/5000.0);
            IF n>1 THEN
                SELECT jsonb_agg(jsonb_build_object('stop_seq',j,'hub_id','ex-h'||j) ORDER BY j)
                  INTO stop_plan FROM generate_series(1,5) j;
                SELECT jsonb_agg(jsonb_build_object('segment_seq',segment_seq,'loaded_weight_kg',
                  loaded_weight_kg+CASE WHEN segment_seq>=src AND segment_seq<dst THEN w ELSE 0 END) ORDER BY segment_seq)
                  INTO leg_plan FROM v_trip_loads WHERE trip_id='ex-t';
                INSERT INTO route_candidates(route_candidate_id,run_id,driver_id,vehicle_id,trip_id,base_route_revision,
                  match_type,eligible,route_source,proposed_stops,proposed_segments,route_overlap_ratio,
                  detour_km,detour_min,remaining_capacity_kg,remaining_volume_m3,additional_fare_krw,additional_cost_krw,
                  cost_source,cost_calculated_at,delivery_slack_min,cargo_compatible,rule_version)
                SELECT 'ex-rc'||n,'ex-run'||n,'ex-d','ex-v','ex-t',n-1,
                  CASE WHEN dst=5 THEN 'SAME_DESTINATION' ELSE 'ON_ROUTE' END,true,'DEMO',stop_plan,leg_plan,
                  1,0,0,
                  -- 4~7번째 반복은 잘못 계산한 추천을 가정한다. 저장 직전에 중량·부피·마감·혼적을 다시 검사한다.
                  CASE WHEN k=4 THEN 700 ELSE min(remaining_capacity_kg) END,CASE WHEN k=5 THEN 20 ELSE min(remaining_volume_m3) END,
                  fare,5000,'DEMO',sent,105,true,'EX-v1'
                FROM v_trip_loads WHERE trip_id='ex-t' AND segment_seq>=src AND segment_seq<dst;
                UPDATE match_candidates SET route_candidate_id='ex-rc'||n WHERE run_id='ex-run'||n AND driver_id='ex-d';
                IF NOT EXISTS (SELECT FROM v_add_on_ranking WHERE route_candidate_id='ex-rc'||n AND route_rank=1) THEN
                    RAISE EXCEPTION '경로 후보 순위 오류';
                END IF;
            END IF;
            INSERT INTO offers(offer_id,run_id,request_id,revision,driver_id,vehicle_id,match_mode,data_mode,
                 route_candidate_id,trip_id,base_route_revision,offered_krw,offered_at,expires_at)
            VALUES ('ex-o'||n,'ex-run'||n,rid,1,'ex-d','ex-v',mode_code,'DEMO',
                CASE WHEN n>1 THEN 'ex-rc'||n END,CASE WHEN n>1 THEN 'ex-t' END,
                CASE WHEN n>1 THEN n-1 END,fare,sent,sent+interval '2 minutes');
            UPDATE requests SET status='OFFERING' WHERE request_id=rid;
            INSERT INTO order_exposures(exposure_id,run_id,driver_id,shown_at,offer_id)
            VALUES ('ex-view'||n,'ex-run'||n,'ex-d',sent,'ex-o'||n);
            -- 수락 직전에 현재 요청과 운행을 잠근다. 실서비스에서는 이미 수락한 제안에 기존 배차 번호를 반환한다.
            PERFORM 1 FROM requests WHERE request_id=rid FOR UPDATE;
            IF n>1 THEN PERFORM 1 FROM trips WHERE trip_id='ex-t' FOR UPDATE; END IF;
            UPDATE offers SET response='ACCEPTED',responded_at=sent+interval '30 seconds'
            WHERE offer_id='ex-o'||n AND response='PENDING';
            IF n=1 THEN
                INSERT INTO trips(trip_id,driver_id,vehicle_id,reserved_from,reserved_to,data_mode)
                VALUES ('ex-t','ex-d','ex-v',start_at-interval '15 minutes',start_at+interval '5 hours','DEMO');
            END IF;
            INSERT INTO assignments(assignment_id,request_id,request_revision,offer_id,driver_id,vehicle_id,
                                    trip_id,joined_revision,assigned_at,reserved_from,reserved_to)
            VALUES ('ex-b'||n,rid,1,'ex-o'||n,'ex-d','ex-v','ex-t',n,sent+interval '31 seconds',
                 CASE WHEN n=1 THEN pickup-interval '15 minutes' ELSE pickup END,
                 start_at+make_interval(hours=>dst-1,mins=>15));
            INSERT INTO trip_orders(trip_id,request_id,request_revision,assignment_id) VALUES ('ex-t',rid,1,'ex-b'||n);
            INSERT INTO route_revisions(trip_id,route_revision,route_source,total_km,total_min)
            VALUES ('ex-t',n,'DEMO',320,255);
            INSERT INTO trip_stops(stop_id,trip_id,route_revision,stop_seq,hub_id,planned_arrival_at,planned_departure_at)
            SELECT 'ex-p'||n||'-'||j,'ex-t',n,j,'ex-h'||j,start_at+make_interval(hours=>j-1),
                   start_at+make_interval(hours=>j-1,mins=>15)
              FROM generate_series(1,5) j;
            INSERT INTO trip_stop_actions(stop_id,action_seq,trip_id,route_revision,request_id,action_type)
            SELECT 'ex-p'||n||'-'||leg.j,row_number() OVER (PARTITION BY leg.j ORDER BY leg.act,leg.i),
                   'ex-t',n,'ex-r'||leg.i,leg.act
            FROM (SELECT i,origins[i] AS j,'PICKUP' AS act FROM generate_series(1,n) i
                  UNION ALL SELECT i,destinations[i],'DROPOFF' FROM generate_series(1,n) i) leg;
            -- 출발지의 마지막 작업 결과에서 자동 계산한다.
            INSERT INTO trip_segments(trip_id,route_revision,segment_seq,from_stop_id,to_stop_id,segment_km,segment_min)
            SELECT 'ex-t',n,j,'ex-p'||n||'-'||j,'ex-p'||n||'-'||(j+1),80,45 FROM generate_series(1,4) j;
            UPDATE route_revisions SET route_geom=(SELECT ST_MakeLine(h.routing_geog::geometry ORDER BY s.stop_seq) FROM trip_stops s JOIN hubs h USING(hub_id) WHERE s.trip_id='ex-t' AND s.route_revision=n) WHERE trip_id='ex-t' AND route_revision=n;
            UPDATE route_revisions SET confirmed=true WHERE trip_id='ex-t' AND route_revision=n;
            IF expected_error IS NOT NULL THEN RAISE EXCEPTION '실패가 예상된 사례 %번이 승인됨',k; END IF;
            SELECT array_agg(loaded_weight_kg ORDER BY segment_seq) INTO loads FROM v_trip_loads WHERE trip_id='ex-t';
            IF n=3 AND loads IS DISTINCT FROM ARRAY[2000,3000,4500,3500] THEN RAISE EXCEPTION '추가 전 적재 오류 %',loads; END IF;
            IF n=4 AND loads IS DISTINCT FROM ARRAY[2000,3500,5000,3500] THEN RAISE EXCEPTION '추가 후 적재 오류 %',loads; END IF;
            RAISE NOTICE 'PASS 경로 %차 적재량 %',n,loads;
        EXCEPTION WHEN raise_exception THEN
            IF expected_error IS NULL OR SQLERRM NOT LIKE expected_error||'%' THEN RAISE; END IF;
            RAISE NOTICE 'PASS % 거부 및 해당 변경 롤백', expected_error;
        END;
    END LOOP;
END $demo$;

-- 2-1. 1차 후보 검색만 검증한다. 적재량과 배송 마감 검증은 경로 확정 단계에서 별도로 실행된다.
DO $geo$
DECLARE
    k integer; req text; moment1 timestamptz:='2026-12-24 07:30+09'; moment2 timestamptz:='2026-12-24 10:20+09';
    origins text[]:=ARRAY['ex-h1','ex-h2','ex-h4','ex-far','ex-near','ex-null','ex-h4'];
    destinations text[]:=ARRAY['ex-h5','ex-h4','ex-h2','ex-h4','ex-h4','ex-h4','ex-h5'];
    at_time timestamptz; found_routes integer; index_count integer;
BEGIN
    FOR k IN 1..7 LOOP
        req:='ex-gis-'||k;
        at_time:=CASE WHEN k=1 THEN '2026-12-24 08:00+09'::timestamptz ELSE '2026-12-24 11:00+09'::timestamptz END;
        INSERT INTO requests(request_id,shipper_id,data_mode,created_at) VALUES(req,'ex-s1','DEMO',moment1-interval '1 hour');
        INSERT INTO request_revisions(request_id,revision,origin_hub_id,destination_hub_id,required_type,weight_kg,
                  volume_m3,cargo_category,allow_consolidation,preferred_at,latest_at,selected_pickup_at,
                  delivery_deadline_at,load_min,drive_min,unload_min,route_km,fare_krw,time_source)
        VALUES(req,1,origins[k],destinations[k],'DRY',100,0.4,'BOX',true,at_time,at_time+interval '1 hour',at_time,
               '2026-12-24 15:00+09',5,60,5,80,60000,'DEMO');
        INSERT INTO cargo_items(cargo_item_id,request_id,revision,cargo_category,quantity,weight_kg,volume_m3)
        VALUES(req||'-i',req,1,'BOX',1,100,0.4);
        SELECT count(*) INTO found_routes FROM nearby_add_on_routes(req,moment1,500,interval '15 minutes')
          WHERE trip_id='ex-t' AND pickup_fraction<dropoff_fraction AND base_route_revision=4;
        IF found_routes<>(CASE WHEN k IN (1,2,5,7) THEN 1 ELSE 0 END) THEN
            RAISE EXCEPTION '경로 검색 오류 요청 % 후보 수 %',req,found_routes;
        END IF;
    END LOOP;
    RAISE NOTICE 'PASS 동일 노선, 중간 구간, 역방향, 반경 밖, 출입구 우선, 좌표 미확인, 도착지 일치';
    IF NOT EXISTS (SELECT FROM nearby_drivers('ex-gis-1',moment1,1000,interval '15 minutes')
                   WHERE driver_id='ex-d' AND distance_m BETWEEN 400 AND 500)
       OR EXISTS (SELECT FROM nearby_drivers('ex-gis-1',moment1,100,interval '15 minutes') WHERE driver_id='ex-d')
       OR EXISTS (SELECT FROM nearby_drivers('ex-gis-1',moment1,1000,interval '1 minute') WHERE driver_id='ex-d')
       OR EXISTS (SELECT FROM nearby_add_on_routes('ex-gis-5',moment1,5,interval '15 minutes') WHERE trip_id='ex-t') THEN
        RAISE EXCEPTION '반경, 위치 시각 또는 경로 거리 판정 오류';
    END IF;
    RAISE NOTICE 'PASS 상차지 기사 반경 100m·1km, 오래된 기사 위치, 경로 허용 거리';
    UPDATE trips SET status='IN_TRANSIT' WHERE trip_id='ex-t';
    IF EXISTS (SELECT FROM nearby_add_on_routes('ex-gis-7',moment2,500,interval '15 minutes') WHERE trip_id='ex-t') THEN
        RAISE EXCEPTION '위치 미확인 운행을 포함했습니다.';
    END IF;
    INSERT INTO transport_events(event_id,assignment_id,event_type,occurred_at,recorded_at,lon,lat,data_mode)
    VALUES ('ex-gps','ex-b1','LOCATION',moment2-interval '1 minute',moment2,127.38,36.35,'DEMO');
    IF EXISTS (SELECT FROM nearby_add_on_routes('ex-gis-2',moment2,500,interval '15 minutes') WHERE trip_id='ex-t')
       OR NOT EXISTS (SELECT FROM nearby_add_on_routes('ex-gis-7',moment2,500,interval '15 minutes') WHERE trip_id='ex-t')
       OR EXISTS (SELECT FROM nearby_add_on_routes('ex-gis-7',moment2+interval '20 minutes',500,interval '15 minutes') WHERE trip_id='ex-t') THEN
        RAISE EXCEPTION '현재 위치 기준 경로 필터 오류';
    END IF;
    RAISE NOTICE 'PASS 대전 통과 후 천안 상차 제외, 대구 상차 유지, GPS 미확인·만료 제외';
    SELECT count(*) INTO index_count FROM pg_indexes WHERE schemaname='freight' AND indexname LIKE 'ix%gist'
       AND indexdef LIKE '%USING gist%';
    IF index_count<6 THEN RAISE EXCEPTION '공간 인덱스 누락'; END IF;
    RAISE NOTICE 'PASS PostgreSQL %, PostGIS %, 공간 인덱스 %개',current_setting('server_version'),postgis_lib_version(),index_count;
END $geo$;
SELECT * FROM freight.nearby_drivers('ex-gis-1','2026-12-24 07:30+09',1000,interval '15 minutes');
SELECT * FROM freight.nearby_add_on_routes('ex-gis-7','2026-12-24 10:20+09',500,interval '15 minutes');

-- 3. 지연 외래 키와 총중량 검사도 실제로 실행한 다음 예외 사례를 검증한다.
SET CONSTRAINTS ALL IMMEDIATE;
DO $verify$
BEGIN
    IF (SELECT count(*) FROM trip_orders WHERE trip_id='ex-t')<>4
       OR (SELECT count(*) FROM assignments WHERE trip_id='ex-t')<>4
       OR (SELECT count(*) FROM offer_training_examples WHERE driver_id='ex-d' AND label=1)<>4
       OR (SELECT count(*) FROM trip_stop_actions WHERE stop_id='ex-p4-2')<>2 THEN
        RAISE EXCEPTION '주문 연결, 학습 정답 또는 천안 상차 작업 수 불일치';
    END IF;
    BEGIN
        INSERT INTO trips(trip_id,driver_id,vehicle_id,reserved_from,reserved_to,data_mode)
        VALUES ('ex-clash','ex-d2','ex-v','2026-12-24 09:00+09','2026-12-24 10:00+09','DEMO');
        RAISE EXCEPTION '차량 중복 허용';
    EXCEPTION WHEN exclusion_violation THEN RAISE NOTICE 'PASS 별도 운행 차량 중복 방지'; END;
    BEGIN
        INSERT INTO trips(trip_id,driver_id,vehicle_id,reserved_from,reserved_to,data_mode)
        VALUES ('ex-clash','ex-d','ex-v2','2026-12-24 09:00+09','2026-12-24 10:00+09','DEMO');
        RAISE EXCEPTION '기사 중복 허용';
    EXCEPTION WHEN exclusion_violation THEN RAISE NOTICE 'PASS 별도 운행 기사 중복 방지'; END;
    BEGIN
        UPDATE trips SET current_route_revision=2 WHERE trip_id='ex-t';
        RAISE EXCEPTION '과거 경로 복원 허용';
    EXCEPTION WHEN raise_exception THEN
        IF SQLERRM NOT LIKE 'CURRENT_ROUTE%' THEN RAISE; END IF;
        RAISE NOTICE 'PASS 이전 경로 차수로 되돌리기 방지';
    END;
    BEGIN
        UPDATE trip_segments SET segment_min=1 WHERE trip_id='ex-t' AND route_revision=4 AND segment_seq=1;
        RAISE EXCEPTION '확정 경로 수정 허용';
    EXCEPTION WHEN raise_exception THEN
        IF SQLERRM NOT LIKE 'CONFIRMED_ROUTE%' THEN RAISE; END IF;
        RAISE NOTICE 'PASS 확정한 경로 변경 방지';
    END;
    BEGIN
        INSERT INTO reviews(review_id,assignment_id,author_role,rating) VALUES ('ex-review','ex-b1','SHIPPER',5);
        RAISE EXCEPTION '완료 전 후기 허용';
    EXCEPTION WHEN raise_exception THEN
        IF SQLERRM NOT LIKE 'NOT_COMPLETED%' THEN RAISE; END IF;
        RAISE NOTICE 'PASS 운송 완료 전 후기 방지';
    END;
END $verify$;
SELECT segment_seq AS "구간", from_hub AS "출발", to_hub AS "도착",
       loaded_weight_kg AS "적재_kg", remaining_capacity_kg AS "잔여_kg",load_ratio*100 AS "적재율_pct"
  FROM v_trip_loads WHERE trip_id='ex-t' ORDER BY segment_seq;

-- 4. 최초 배차 등급별 공개. 기획서 v0.7 시나리오 2-1(1042, 11:00)과 4(계약·정산)의 값을 쓴다.
--    점수는 기사 B 91.5(A등급), 기사 A 67.3(B등급), 기사 H 29.8(C등급)이다. 점수는 서버가 계산한 값으로 보고 직접 넣는다.
--    B에게 먼저, 1분 뒤 A에게 공개한다. A가 1분 20초에 먼저 수락하면 B와 아직 공개 전인 H의 제안이 마감된다.
--    H의 앞선 운행은 입력을 생략하고 출발 가능 시각 10:20으로 대신한다. 40km 떨어진 기사는 거리 기준으로 제외한다.
--    한 연결에서 차례로 실행하므로 두 연결의 동시 수락은 여기서 검증하지 않는다.
SET CONSTRAINTS ALL DEFERRED;
INSERT INTO shippers(shipper_id,display_name,contact_phone,account_id) VALUES ('ex-cs','시연 화주','000-0000-0000','ex-acc-s');
INSERT INTO drivers(driver_id,display_name,approval_status,accepting_calls,account_id,data_mode) VALUES
 ('ex-A','기사 A','APPROVED',true,'ex-acc-a','DEMO'),('ex-B','기사 B','APPROVED',true,'ex-acc-b','DEMO'),
 ('ex-H','기사 H','APPROVED',true,'ex-acc-h','DEMO'),('ex-far-d','먼 기사','APPROVED',true,'ex-acc-f','DEMO');
INSERT INTO vehicles(vehicle_id,plate_no,vehicle_type,capacity_kg) VALUES
 ('ex-vA','시연 가 0001','COLD',1000),('ex-vB','시연 가 0002','COLD',1000),('ex-vF','시연 가 0003','COLD',1000),('ex-vH','시연 가 0004','COLD',1000);
INSERT INTO driver_availability(availability_id,driver_id,vehicle_id,origin_hub_id,destination_hub_id,
                                available_from,available_to,deadhead_km,approach_min,prefers_destination,data_mode) VALUES
 ('ex-avA','ex-A','ex-vA','ex-h3','ex-h5','2026-12-24 10:20+09','2026-12-24 15:10+09',4,10,false,'DEMO'),
 ('ex-avB','ex-B','ex-vB','ex-h3','ex-h5','2026-12-24 10:40+09','2026-12-24 17:30+09',9,20,true,'DEMO'),
 ('ex-avF','ex-far-d','ex-vF','ex-h3','ex-h5','2026-12-24 08:00+09','2026-12-24 18:00+09',40,60,NULL,'DEMO'),
 ('ex-avH','ex-H','ex-vH','ex-h3','ex-h5','2026-12-24 10:20+09','2026-12-24 15:45+09',26,35,NULL,'DEMO');
INSERT INTO fare_rules(fare_rule_id,rule_version,vehicle_type,over_km,up_to_km,krw_per_km,valid_from,data_mode) VALUES
 ('ex-f1','EX-v1','DRY',0,100,2000,'2026-12-01','DEMO'),('ex-f2','EX-v1','DRY',100,NULL,1200,'2026-12-01','DEMO'),
 ('ex-f3','EX-v1','COLD',0,100,2000,'2026-12-01','DEMO'),('ex-f4','EX-v1','COLD',100,NULL,1200,'2026-12-01','DEMO');
-- c1: 본 사례, c2: A의 시간과 겹치는 다른 요청, c3: 거절과 만료, c4: 상차 시각 변경
INSERT INTO requests(request_id,shipper_id,data_mode,created_at)
SELECT 'ex-c'||n,'ex-cs','DEMO','2026-12-24 08:00+09' FROM generate_series(1,4) n;
INSERT INTO request_revisions(request_id,revision,origin_hub_id,destination_hub_id,required_type,weight_kg,preferred_at,latest_at,
                              selected_pickup_at,load_min,drive_min,unload_min,route_km,fare_krw,time_source)
SELECT id,1,'ex-h3','ex-h5','COLD',800,at_time,at_time+interval '1 hour',at_time,15,drive,15,260,312000,'DEMO'
FROM (VALUES ('ex-c1','2026-12-24 11:00+09'::timestamptz,210),('ex-c2','2026-12-24 11:30+09',120),
             ('ex-c3','2026-12-24 15:30+09',60),('ex-c4','2026-12-24 15:30+09',60)) v(id,at_time,drive);
INSERT INTO cargo_items(cargo_item_id,request_id,revision,cargo_category,quantity,weight_kg)
SELECT 'ex-ci'||n,'ex-c'||n,1,'FOOD',1,800 FROM generate_series(1,4) n;
INSERT INTO match_runs(run_id,request_id,revision,pickup_at,evaluated_at,match_mode,policy,model_version,eligible_count,data_mode)
SELECT v.run,v.req,1,r.selected_pickup_at,'2026-12-24 09:00+09','INITIAL','SCORE','score-v1.1',v.cnt,'DEMO'
FROM (VALUES ('ex-cr1','ex-c1',3),('ex-cr2','ex-c2',1),('ex-cr3','ex-c3',2),('ex-cr4','ex-c4',1)) v(run,req,cnt)
JOIN request_revisions r ON r.request_id=v.req AND r.revision=1;
-- 기사 근무에 등록된 선호값을 평가 당시 값으로 복사한다. 0분과 미확인을 구분한다.
WITH evaluated(run_id,driver_id,availability_id,eligible,codes,rank,state,score,grade,parts,reasons,remaining,slack) AS (
    VALUES
    ('ex-cr1','ex-B','ex-avB',true,'{}'::text[],1,'EMPTY',91.5,'A',
     '{"state":40,"distance":17.5,"slack":20,"load":4,"preference":10}'::jsonb,ARRAY['빈 차','운송 후 여유 150분'],150,150),
    ('ex-cr1','ex-A','ex-avA',true,'{}',2,'EMPTY',67.3,'B',
     '{"state":40,"distance":21.6667,"slack":1.6667,"load":4,"preference":0}',ARRAY['빈 차','상차지까지 4km'],10,10),
    ('ex-cr1','ex-H','ex-avH',true,'{}',3,'DRIVING',29.8,'C',
     '{"state":10,"distance":3.3333,"slack":7.5,"load":4,"preference":5}',ARRAY['적재율 80%'],45,45),
    ('ex-cr1','ex-far-d','ex-avF',false,ARRAY['DISTANCE_LIMIT'],NULL,'EMPTY',NULL,NULL,NULL,'{}',180,180),
    ('ex-cr2','ex-A','ex-avA',true,'{}',1,'EMPTY',77.3,'A',
     '{"state":40,"distance":21.6667,"slack":11.6667,"load":4,"preference":0}',ARRAY['빈 차','상차지까지 4km'],70,70),
    ('ex-cr3','ex-B','ex-avB',true,'{}',1,'EMPTY',76.5,'A',
     '{"state":40,"distance":17.5,"slack":5,"load":4,"preference":10}',ARRAY['빈 차','선호 도착지'],30,30),
    ('ex-cr4','ex-B','ex-avB',true,'{}',1,'EMPTY',76.5,'A',
     '{"state":40,"distance":17.5,"slack":5,"load":4,"preference":10}',ARRAY['빈 차','선호 도착지'],30,30)
)
INSERT INTO match_candidates(run_id,driver_id,availability_id,vehicle_id,eligible,reason_codes,feature_snapshot,rank,
          driver_state,model_score,grade,score_parts,recommend_reasons,deadhead_km,approach_min,remaining_min,load_ratio,prefers_destination)
SELECT e.run_id,e.driver_id,e.availability_id,a.vehicle_id,e.eligible,e.codes,
       jsonb_build_object('schema_version','recommendation.v1','purpose','SELECTED',
            'weight_kg',r.weight_kg,'capacity_kg',v.capacity_kg,'slack_min',e.slack,
            'by_availability',jsonb_build_object(a.availability_id,e.codes),
            'available_from',a.available_from,'available_to',a.available_to,'delivery_deadline_at',r.delivery_deadline_at,
            'expected_unload_at',m.pickup_at+make_interval(mins=>r.load_min+r.drive_min+r.unload_min),
            'next_pickup_at',NULL,'transfer_min',NULL,'has_overlap',false),
       e.rank,e.state,e.score,e.grade,e.parts,e.reasons,a.deadhead_km,a.approach_min,e.remaining,
       r.weight_kg::numeric/v.capacity_kg,a.prefers_destination
FROM evaluated e JOIN driver_availability a USING(availability_id,driver_id)
JOIN vehicles v USING(vehicle_id) JOIN match_runs m USING(run_id)
JOIN request_revisions r ON (r.request_id,r.revision)=(m.request_id,m.revision);

-- 4-0. 11시 상차의 별도 미리보기. 배송 후 근무 150분, 다음 예약까지 이동을 빼면 10분.
INSERT INTO match_runs(run_id,request_id,revision,pickup_at,evaluated_at,match_mode,policy,model_version,eligible_count,data_mode)
SELECT 'ex-preview',request_id,revision,pickup_at,evaluated_at,match_mode,policy,model_version,1,data_mode
  FROM match_runs WHERE run_id='ex-cr1';
INSERT INTO match_candidates(run_id,driver_id,availability_id,vehicle_id,eligible,feature_snapshot,rank,
                             driver_state,model_score,grade,score_parts,recommend_reasons,deadhead_km,approach_min,
                             remaining_min,load_ratio,prefers_destination)
SELECT 'ex-preview',driver_id,availability_id,vehicle_id,true,
       feature_snapshot || jsonb_build_object('purpose','PREVIEW','slack_min',10,
               'next_pickup_at','2026-12-24T15:30:00+09:00','transfer_min',20),
       1,'RESERVED',58.2,'B','{"state":25,"distance":17.5,"slack":1.6666667,"load":4,"preference":10}',
       ARRAY['선호 도착지','적재율 80%'],deadhead_km,approach_min,remaining_min,load_ratio,prefers_destination
  FROM match_candidates WHERE run_id='ex-cr1' AND driver_id='ex-B';

DO $snapshot$
BEGIN
    IF (SELECT (remaining_min,snapshot_slack_min(feature_snapshot),model_score,grade) FROM match_candidates
         WHERE run_id='ex-preview') IS DISTINCT FROM (150,10::bigint,58.2,'B'::text)
       OR (SELECT array_agg(prefers_destination ORDER BY rank) FROM match_candidates WHERE run_id='ex-cr1' AND eligible)
          IS DISTINCT FROM ARRAY[true,false,NULL] THEN RAISE EXCEPTION '여유 또는 선호 구분 오류'; END IF;
    BEGIN
        PERFORM send_offers('ex-preview','2026-12-24 09:15+09','2026-12-24 09:05+09');
        RAISE EXCEPTION '미리보기 발송 허용';
    EXCEPTION WHEN check_violation THEN IF SQLERRM NOT LIKE 'PREVIEW_ONLY%' THEN RAISE; END IF; END;
    BEGIN
        UPDATE match_candidates SET feature_snapshot='{}' WHERE run_id='ex-preview';
        RAISE EXCEPTION '빈 평가 허용';
    EXCEPTION WHEN check_violation THEN IF SQLERRM NOT LIKE 'INVALID_SNAPSHOT%' THEN RAISE; END IF; END;
    BEGIN
        UPDATE match_candidates SET score_parts=jsonb_set(score_parts,'{slack}','null') WHERE run_id='ex-preview';
        RAISE EXCEPTION '항목 점수 null 허용';
    EXCEPTION WHEN check_violation THEN IF SQLERRM NOT LIKE 'INVALID_SCORE_PART%' THEN RAISE; END IF; END;
    BEGIN
        UPDATE match_candidates SET model_score=90 WHERE run_id='ex-cr1' AND NOT eligible;
        RAISE EXCEPTION '탈락 후보 점수 허용';
    EXCEPTION WHEN check_violation THEN IF SQLERRM NOT LIKE 'REJECTED_CANDIDATE%' THEN RAISE; END IF; END;
    RAISE NOTICE 'PASS 150분과 10분 분리, 선호 3상태, 미리보기 발송·빈 입력·무효 점수 차단';
END $snapshot$;

DO $broadcast$
DECLARE
    code text; booked text; n integer; hash text; x record; waits integer[]; sent timestamptz:='2026-12-24 09:05+09'; due timestamptz:='2026-12-24 09:15+09';
BEGIN
    IF reference_fare('EX-v1','COLD',260,'2026-12-24')<>312000 OR reference_fare('EX-v1','DRY',55,'2026-12-24')<>110000
       OR reference_fare('EX-v1','DRY',100,'2026-12-24')<>200000 THEN RAISE EXCEPTION '참고 운임 오류'; END IF;
    RAISE NOTICE 'PASS 참고 운임 1041 110,000원, 1042 312,000원, 100km 경계';

    -- 4-1. 거리 기준과 콜 받기
    BEGIN
        UPDATE match_candidates SET eligible=true,reason_codes='{}',rank=4,driver_state='EMPTY',model_score=69.0,grade='B',
               feature_snapshot=jsonb_set(feature_snapshot,'{by_availability,ex-avF}','[]'), score_parts='{"state":40,"distance":0,"slack":20,"load":4,"preference":5}' WHERE run_id='ex-cr1' AND driver_id='ex-far-d';
        PERFORM send_offers('ex-cr1',due,sent);
        RAISE EXCEPTION '거리 기준을 넘은 기사에게 제안함';
    EXCEPTION WHEN raise_exception THEN
        IF SQLERRM NOT LIKE 'DISTANCE_LIMIT%' THEN RAISE; END IF;
        RAISE NOTICE 'PASS 30km 초과 기사 제외, 발송 전체 롤백';
    END;
    BEGIN
        UPDATE drivers SET accepting_calls=false WHERE driver_id='ex-A';
        PERFORM send_offers('ex-cr1',due,sent);
        RAISE EXCEPTION '콜 받기를 끈 기사에게 제안함';
    EXCEPTION WHEN raise_exception THEN
        IF SQLERRM NOT LIKE 'OFF_DUTY%' THEN RAISE; END IF;
        RAISE NOTICE 'PASS 콜 받기를 끈 기사 제외';
    END;
    BEGIN
        INSERT INTO offers(offer_id,run_id,request_id,revision,driver_id,vehicle_id,match_mode,data_mode,offered_krw,offered_at,expires_at)
        VALUES ('ex-only-a','ex-cr1','ex-c1',1,'ex-A','ex-vA','INITIAL','DEMO',312000,sent,due);
        SET CONSTRAINTS broadcast_check IMMEDIATE;
        RAISE EXCEPTION '일부 기사에게만 제안함';
    EXCEPTION WHEN raise_exception THEN
        IF SQLERRM NOT LIKE 'BROADCAST_INCOMPLETE%' THEN RAISE; END IF;
        RAISE NOTICE 'PASS 일부 기사에게만 보내는 제안 차단';
    END;
    SET CONSTRAINTS broadcast_check DEFERRED;

    BEGIN
        UPDATE match_candidates SET grade='C' WHERE run_id='ex-cr1' AND driver_id='ex-B';
        PERFORM send_offers('ex-cr1',due,sent);
        RAISE EXCEPTION '점수와 등급 순서가 어긋난 발송 허용';
    EXCEPTION WHEN raise_exception THEN
        IF SQLERRM NOT LIKE 'GRADE_ORDER%' THEN RAISE; END IF;
        RAISE NOTICE 'PASS 점수와 등급 순서가 어긋나면 차단';
    END;
    BEGIN
        UPDATE match_candidates SET model_score=95.0 WHERE run_id='ex-cr1' AND driver_id='ex-B';
        RAISE EXCEPTION '항목별 점수와 다른 합계 허용';
    EXCEPTION WHEN check_violation THEN RAISE NOTICE 'PASS 항목별 점수의 합과 다른 합계 차단'; END;

    -- 4-2. 있는 등급에 따라 달라지는 공개 시각. 사례마다 발송을 되돌린다.
    FOR x IN SELECT * FROM (VALUES ('A,B,C','{}'::text[],ARRAY[0,60,180]),('A,C',ARRAY['ex-A'],ARRAY[0,60]),
                                   ('B,C',ARRAY['ex-B'],ARRAY[0,120]),('C',ARRAY['ex-A','ex-B'],ARRAY[0])) v(label,dropped,expected) LOOP
        BEGIN
            DELETE FROM match_candidates WHERE run_id='ex-cr1' AND driver_id=ANY(x.dropped);
            PERFORM send_offers('ex-cr1',due,sent);
            SELECT array_agg(extract(epoch FROM open_at-offered_at)::integer ORDER BY open_at) INTO waits FROM offers WHERE run_id='ex-cr1';
            IF waits IS DISTINCT FROM x.expected THEN RAISE EXCEPTION '등급 % 공개 시각 %',x.label,waits; END IF;
            RAISE EXCEPTION 'UNDO_CASE';
        EXCEPTION WHEN raise_exception THEN IF SQLERRM<>'UNDO_CASE' THEN RAISE; END IF; END;
    END LOOP;
    RAISE NOTICE 'PASS 등급 구성 4가지의 공개 시각, 빈 등급은 기다리지 않음';

    BEGIN
        PERFORM send_offers('ex-cr1',due,sent);
        PERFORM respond_offer('ex-cr1:ex-B','ex-B','REJECTED',sent+interval '30 seconds');
        SELECT array_agg(extract(epoch FROM open_at-offered_at)::integer ORDER BY open_at) INTO waits
          FROM offers WHERE run_id='ex-cr1' AND response='PENDING';
        IF waits IS DISTINCT FROM ARRAY[30,150] THEN RAISE EXCEPTION 'A등급 거절 후 공개 시각 %',waits; END IF;
        PERFORM respond_offer('ex-cr1:ex-A','ex-A','REJECTED',sent+interval '40 seconds');
        IF (SELECT open_at FROM offers WHERE offer_id='ex-cr1:ex-H')<>sent+interval '40 seconds' THEN RAISE EXCEPTION 'B등급 거절 후 공개 시각 오류'; END IF;
        PERFORM respond_offer('ex-cr1:ex-H','ex-H','REJECTED',sent+interval '50 seconds');
        IF (SELECT status FROM requests WHERE request_id='ex-c1')<>'ON_HOLD' THEN RAISE EXCEPTION '모두 거절 후 보류 오류'; END IF;
        RAISE EXCEPTION 'UNDO_CASE';
    EXCEPTION WHEN raise_exception THEN IF SQLERRM<>'UNDO_CASE' THEN RAISE; END IF; END;
    RAISE NOTICE 'PASS 공개된 기사가 모두 거절하면 다음 등급을 바로 공개, 마지막 등급까지 거절하면 보류';

    BEGIN
        PERFORM send_offers('ex-cr1',due,sent);
        UPDATE drivers SET accepting_calls=false WHERE driver_id='ex-A';
        PERFORM expire_offers(sent+interval '50 seconds');
        IF (SELECT response FROM offers WHERE offer_id='ex-cr1:ex-A') IS DISTINCT FROM 'PENDING'
           OR (SELECT open_at FROM offers WHERE offer_id='ex-cr1:ex-H')<>sent+interval '180 seconds'
           OR EXISTS (SELECT FROM driver_offers('ex-A',sent+interval '5 minutes')) THEN RAISE EXCEPTION '공개 전 일시 중단 오류'; END IF;
        RAISE EXCEPTION 'UNDO_CASE';
    EXCEPTION WHEN raise_exception THEN IF SQLERRM<>'UNDO_CASE' THEN RAISE; END IF; END;
    RAISE NOTICE 'PASS 공개 전에 OFF된 콜 보존과 목록 제외';

    BEGIN
        PERFORM send_offers('ex-cr1',due,sent);
        UPDATE drivers SET accepting_calls=false WHERE driver_id='ex-B';
        PERFORM expire_offers(sent+interval '5 seconds');
        IF (SELECT open_at FROM offers WHERE offer_id='ex-cr1:ex-A')<>sent+interval '5 seconds' THEN RAISE EXCEPTION '다음 등급 즉시 공개 오류'; END IF;
        UPDATE drivers SET accepting_calls=false WHERE driver_id IN ('ex-A','ex-H');
        PERFORM expire_offers(sent+interval '6 seconds');
        IF (SELECT status FROM requests WHERE request_id='ex-c1')<>'ON_HOLD' OR (SELECT count(*) FROM offers WHERE run_id='ex-cr1' AND response='PENDING')<>3 THEN RAISE EXCEPTION '전체 OFF 보류 오류'; END IF;
        UPDATE drivers SET accepting_calls=true WHERE driver_id='ex-A';
        PERFORM expire_offers(sent+interval '7 seconds');
        IF (SELECT status FROM requests WHERE request_id='ex-c1')<>'OFFERING' OR NOT EXISTS (SELECT FROM active_initial('ex-A',sent+interval '7 seconds')) THEN RAISE EXCEPTION 'ON 복원 오류'; END IF;
        UPDATE drivers SET accepting_calls=false WHERE driver_id='ex-A';
        PERFORM expire_offers(sent+interval '8 seconds');
        PERFORM expire_offers(due);
        UPDATE drivers SET accepting_calls=true WHERE driver_id IN ('ex-A','ex-B','ex-H');
        IF EXISTS (SELECT FROM active_initial('ex-A',due+interval '1 second')) OR (SELECT count(*) FROM offers WHERE run_id='ex-cr1' AND response='EXPIRED')<>3 THEN RAISE EXCEPTION '만료 콜 복원 오류'; END IF;
        RAISE EXCEPTION 'UNDO_CASE';
    EXCEPTION WHEN raise_exception THEN IF SQLERRM<>'UNDO_CASE' THEN RAISE; END IF; END;
    RAISE NOTICE 'PASS Q5 다음 등급 즉시 공개, 전체 OFF 즉시 보류, 동일 콜 복원, 만료 후 복원 금지';

    BEGIN
        UPDATE match_runs SET policy='DISTANCE',model_version=NULL,fallback_reason='SCORE_UNAVAILABLE' WHERE run_id='ex-cr1';
        UPDATE match_candidates SET grade=NULL,model_score=NULL,score_parts=NULL,recommend_reasons='{}' WHERE run_id='ex-cr1';
        PERFORM send_offers('ex-cr1',due,sent);
        IF (SELECT count(*) FROM offers WHERE run_id='ex-cr1' AND open_at=sent)<>3 THEN RAISE EXCEPTION '거리순 전환 오류'; END IF;
        RAISE EXCEPTION 'UNDO_CASE';
    EXCEPTION WHEN raise_exception THEN IF SQLERRM<>'UNDO_CASE' THEN RAISE; END IF; END;
    RAISE NOTICE 'PASS 점수를 계산하지 못하면 등급 없이 모두에게 바로 공개';

    -- 4-3. 등급 순서대로 공개한다. A는 다른 요청 c2에서는 A등급이라 바로 제안을 받는다.
    n:=send_offers('ex-cr1',due,sent);
    IF EXISTS (SELECT FROM offer_training_examples WHERE run_id='ex-cr1') OR n<>3 OR (SELECT count(*) FROM offers WHERE request_id='ex-c1' AND response='PENDING')<>3
       OR (SELECT count(DISTINCT (offered_at,expires_at)) FROM offers WHERE run_id='ex-cr1')<>1
       OR (SELECT status FROM requests WHERE request_id='ex-c1')<>'OFFERING' THEN RAISE EXCEPTION '제안 저장 오류'; END IF;
    PERFORM send_offers('ex-cr2',due,sent);
    IF (SELECT array_agg(request_id ORDER BY display_order) FROM driver_offers('ex-A',sent+interval '59 seconds')) IS DISTINCT FROM ARRAY['ex-c2']
       OR (SELECT array_agg(request_id ORDER BY display_order) FROM driver_offers('ex-A',sent+interval '60 seconds'))
          IS DISTINCT FROM ARRAY['ex-c2','ex-c1']
       OR (SELECT priority_until FROM driver_offers('ex-B',sent)) IS DISTINCT FROM sent+interval '60 seconds' THEN
        RAISE EXCEPTION '기사 화면 공개 오류';
    END IF;
    SELECT result_code INTO code FROM respond_offer('ex-cr1:ex-A','ex-A','ACCEPTED',sent+interval '59 seconds');
    IF code<>'NOT_OPEN' THEN RAISE EXCEPTION '공개 1초 전 수락 결과 %',code; END IF;
    SELECT result_code INTO code FROM respond_offer('ex-cr1:ex-H','ex-H','ACCEPTED',sent+interval '70 seconds');
    IF code<>'NOT_OPEN' OR (SELECT count(*) FROM offers WHERE request_id='ex-c1' AND response='PENDING')<>3 THEN
        RAISE EXCEPTION '공개 전 C등급 수락 결과 %',code;
    END IF;
    RAISE NOTICE 'PASS 공개된 제안만 표시, 공개 전 수락 거부, 한 기사가 여러 요청의 제안 수신';

    -- 4-4. 점수는 B가 높지만 먼저 수락한 A로 확정한다.
    SELECT result_code INTO code FROM respond_offer('ex-cr1:ex-A','ex-A','ACCEPTED',sent+interval '80 seconds');
    IF code<>'ACCEPTED' THEN RAISE EXCEPTION '첫 수락 결과 %',code; END IF;
    INSERT INTO trips(trip_id,driver_id,vehicle_id,reserved_from,reserved_to,data_mode)
    VALUES ('ex-ct','ex-A','ex-vA','2026-12-24 10:50+09','2026-12-24 15:00+09','DEMO');
    INSERT INTO assignments(assignment_id,request_id,request_revision,offer_id,driver_id,vehicle_id,trip_id,joined_revision,
                            assigned_at,reserved_from,reserved_to)
    VALUES ('ex-cb','ex-c1',1,'ex-cr1:ex-A','ex-A','ex-vA','ex-ct',1,sent+interval '80 seconds','2026-12-24 10:50+09','2026-12-24 15:00+09');
    INSERT INTO trip_orders(trip_id,request_id,request_revision,assignment_id) VALUES ('ex-ct','ex-c1',1,'ex-cb');
    INSERT INTO route_revisions(trip_id,route_revision,route_source,total_km,total_min) VALUES ('ex-ct',1,'DEMO',260,240);
    INSERT INTO trip_stops(stop_id,trip_id,route_revision,stop_seq,hub_id,planned_arrival_at,planned_departure_at) VALUES
     ('ex-cp1','ex-ct',1,1,'ex-h3','2026-12-24 11:00+09','2026-12-24 11:15+09'),
     ('ex-cp2','ex-ct',1,2,'ex-h5','2026-12-24 14:45+09','2026-12-24 15:00+09');
    INSERT INTO trip_stop_actions(stop_id,action_seq,trip_id,route_revision,request_id,action_type) VALUES
     ('ex-cp1',1,'ex-ct',1,'ex-c1','PICKUP'),('ex-cp2',1,'ex-ct',1,'ex-c1','DROPOFF');
    INSERT INTO trip_segments(trip_id,route_revision,segment_seq,from_stop_id,to_stop_id,segment_km,segment_min)
    VALUES ('ex-ct',1,1,'ex-cp1','ex-cp2',260,210);
    UPDATE route_revisions SET confirmed=true WHERE trip_id='ex-ct' AND route_revision=1;

    SELECT result_code INTO code FROM respond_offer('ex-cr1:ex-B','ex-B','ACCEPTED',sent+interval '2 minutes');
    IF code<>'TAKEN' OR (SELECT count(*) FROM assignments WHERE request_id='ex-c1')<>1 THEN RAISE EXCEPTION '늦은 수락 결과 %',code; END IF;
    SELECT result_code,confirmed_assignment_id INTO code,booked
      FROM respond_offer('ex-cr1:ex-A','ex-A','ACCEPTED',sent+interval '3 minutes');
    IF code<>'ALREADY_ACCEPTED' OR booked<>'ex-cb' THEN RAISE EXCEPTION '같은 제안 재수락 결과 %',code; END IF;
    IF (SELECT cancel_reason FROM offers WHERE offer_id='ex-cr2:ex-A') IS DISTINCT FROM 'OVERLAP'
       OR (SELECT status FROM v_driver_status WHERE driver_id='ex-A')<>'RESERVED'
       OR EXISTS (SELECT FROM offer_training_examples WHERE offer_id='ex-cr1:ex-B')
       OR (SELECT response_sec FROM offer_training_examples WHERE offer_id='ex-cr1:ex-A') IS DISTINCT FROM 20
       OR (SELECT cancel_reason FROM driver_offers('ex-B',sent+interval '5 minutes')) IS DISTINCT FROM 'TAKEN'
       OR EXISTS (SELECT FROM driver_offers('ex-H',sent+interval '5 minutes'))
       OR (SELECT (sent_count,never_opened_count,accepted_driver_id) FROM v_request_offer_summary WHERE run_id='ex-cr1')
          IS DISTINCT FROM (3::bigint,1::bigint,'ex-A'::text) THEN RAISE EXCEPTION '제안 마감 처리 오류'; END IF;
    RAISE NOTICE 'PASS 먼저 수락한 A 확정, B 마감, 공개 전인 H에게는 알리지 않음, 재수락 시 기존 배차 반환, 겹치는 제안 취소, 마감은 거절로 학습하지 않음';

    -- 4-5. 거절해도 나머지 제안은 유지하고, 공개된 기사가 모두 거절했으므로 다음 등급을 바로 연다. 모두 끝나면 보류한다.
    UPDATE driver_availability SET deadhead_km=20 WHERE availability_id='ex-avF';
    INSERT INTO match_candidates(run_id,driver_id,availability_id,vehicle_id,eligible,feature_snapshot,rank,driver_state,
                                 model_score,grade,score_parts,recommend_reasons,deadhead_km,approach_min,remaining_min,load_ratio,prefers_destination)
    SELECT 'ex-cr3',driver_id,availability_id,vehicle_id,true,
           jsonb_build_object('schema_version','recommendation.v1','purpose','SELECTED','weight_kg',800,
               'capacity_kg',1000,'slack_min',60,'by_availability',jsonb_build_object(availability_id,'[]'::jsonb),
               'available_from',available_from,'available_to',available_to,'expected_unload_at','2026-12-24T17:00:00+09:00',
               'delivery_deadline_at',NULL,'next_pickup_at',NULL,'transfer_min',NULL,'has_overlap',false),
           2,'EMPTY',67.3,'B','{"state":40,"distance":8.3333,"slack":10,"load":4,"preference":5}',
           ARRAY['빈 차','적재율 80%'],deadhead_km,approach_min,60,0.8,prefers_destination
      FROM driver_availability WHERE availability_id='ex-avF';
    PERFORM send_offers('ex-cr3',due,sent);
    SELECT result_code INTO code FROM respond_offer('ex-cr3:ex-B','ex-B','REJECTED',sent+interval '20 seconds');
    IF code<>'REJECTED' OR (SELECT response FROM offers WHERE offer_id='ex-cr3:ex-far-d')<>'PENDING'
       OR (SELECT open_at FROM offers WHERE offer_id='ex-cr3:ex-far-d')<>sent+interval '20 seconds'
       OR (SELECT status FROM requests WHERE request_id='ex-c3')<>'OFFERING' THEN RAISE EXCEPTION '거절 후 나머지 제안 유지 오류'; END IF;
    PERFORM expire_offers(due);
    IF (SELECT response FROM offers WHERE offer_id='ex-cr3:ex-far-d')<>'EXPIRED'
       OR (SELECT count(*) FROM requests WHERE request_id IN ('ex-c2','ex-c3') AND status='ON_HOLD')<>2 THEN
        RAISE EXCEPTION '만료 또는 보류 처리 오류';
    END IF;
    RAISE NOTICE 'PASS 거절해도 다른 제안 유지와 조기 공개, 모두 거절·만료되면 보류';

    -- 4-6. 화주가 상차 시각을 바꾸면 이전 차수의 제안을 수락할 수 없다.
    PERFORM send_offers('ex-cr4',due,sent);
    INSERT INTO request_revisions(request_id,revision,origin_hub_id,destination_hub_id,required_type,weight_kg,preferred_at,latest_at,
                                  selected_pickup_at,load_min,drive_min,unload_min,route_km,fare_krw,time_source,created_at)
    SELECT request_id,2,origin_hub_id,destination_hub_id,required_type,weight_kg,preferred_at,latest_at,
           selected_pickup_at+interval '30 minutes',load_min,drive_min,unload_min,route_km,fare_krw,time_source,sent+interval '30 seconds'
      FROM request_revisions WHERE request_id='ex-c4' AND revision=1;
    INSERT INTO cargo_items(cargo_item_id,request_id,revision,cargo_category,quantity,weight_kg) VALUES ('ex-ci4-2','ex-c4',2,'FOOD',1,800);
    UPDATE requests SET current_revision=2 WHERE request_id='ex-c4';
    SELECT result_code INTO code FROM respond_offer('ex-cr4:ex-B','ex-B','ACCEPTED',sent+interval '1 minute');
    IF code<>'REVISED' OR EXISTS (SELECT FROM assignments WHERE request_id='ex-c4') THEN RAISE EXCEPTION '이전 차수 수락 결과 %',code; END IF;
    RAISE NOTICE 'PASS 상차 시각 변경 후 이전 제안 취소';

    -- 4-7. 계약 1버전, 양쪽 서명, 추가 비용 승인과 정산
    SELECT content_sha256 INTO hash FROM contracts WHERE assignment_id='ex-cb' AND version=1 AND contract_fare_krw=312000
       AND (terms->>'pickup_at')::timestamptz='2026-12-24 11:00+09';
    IF hash IS NULL THEN RAISE EXCEPTION '계약서 1버전 오류'; END IF;
    INSERT INTO contract_signatures(signature_id,contract_id,content_sha256,signer_role,signer_account_id)
    VALUES ('ex-sg1','ex-cb:c1',hash,'SHIPPER','ex-acc-s');
    BEGIN
        INSERT INTO transport_events(event_id,assignment_id,event_type,occurred_at,data_mode)
        VALUES ('ex-load','ex-cb','LOADED','2026-12-24 11:15+09','DEMO');
        RAISE EXCEPTION '한 명만 서명한 계약에서 상차 허용';
    EXCEPTION WHEN raise_exception THEN
        IF SQLERRM NOT LIKE 'CONTRACT_NOT_SIGNED%' THEN RAISE; END IF;
        RAISE NOTICE 'PASS 한 명만 서명하면 상차 완료 차단';
    END;
    INSERT INTO contract_signatures(signature_id,contract_id,content_sha256,signer_role,signer_account_id)
    VALUES ('ex-sg2','ex-cb:c1',hash,'DRIVER','ex-acc-a');
    INSERT INTO transport_events(event_id,assignment_id,event_type,occurred_at,data_mode)
    VALUES ('ex-load','ex-cb','LOADED','2026-12-24 11:15+09','DEMO');
    UPDATE requests SET status='LOADED' WHERE request_id='ex-c1';
    IF (SELECT status FROM v_driver_status WHERE driver_id='ex-A')<>'DRIVING' THEN RAISE EXCEPTION '기사 상태 오류'; END IF;
    UPDATE drivers SET display_name='이름 변경' WHERE driver_id='ex-A';
    IF (SELECT terms->'driver'->>'name' FROM contracts WHERE contract_id='ex-cb:c1')<>'기사 A' THEN RAISE EXCEPTION '계약 사본 변경됨'; END IF;
    BEGIN
        UPDATE contracts SET contract_fare_krw=1 WHERE contract_id='ex-cb:c1';
        RAISE EXCEPTION '서명한 계약 수정 허용';
    EXCEPTION WHEN raise_exception THEN
        IF SQLERRM NOT LIKE 'CONTRACT_IMMUTABLE%' THEN RAISE; END IF;
    END;
    INSERT INTO fare_items(fare_item_id,assignment_id,item_type,amount_krw,reason,registered_by) VALUES
     ('ex-fi1','ex-cb','대기료',20000,'가상 대기','ex-acc-a'),('ex-fi2','ex-cb','수작업비',10000,'가상 작업','ex-acc-a');
    INSERT INTO settlements(settlement_id,assignment_id,amount_krw,data_mode) VALUES ('ex-st','ex-cb',NULL,'DEMO');
    UPDATE fare_items SET status='APPROVED',decided_at=now() WHERE fare_item_id='ex-fi1';
    UPDATE fare_items SET status='REJECTED',decided_at=now(),reject_reason='증빙 없음' WHERE fare_item_id='ex-fi2';
    IF (SELECT amount_krw FROM settlements WHERE settlement_id='ex-st')<>332000 THEN RAISE EXCEPTION '정산액 오류'; END IF;
    BEGIN
        UPDATE settlements SET amount_krw=1 WHERE settlement_id='ex-st';
        RAISE EXCEPTION '정산액 직접 수정 허용';
    EXCEPTION WHEN raise_exception THEN
        IF SQLERRM NOT LIKE 'SETTLEMENT_MISMATCH%' THEN RAISE; END IF;
    END;
    RAISE NOTICE 'PASS 계약 사본 보존, 계약 수정 차단, 승인한 비용만 반영한 정산액 332,000원';
END $broadcast$;
SET CONSTRAINTS ALL IMMEDIATE;
SELECT driver_id AS "기사",response AS "응답",cancel_reason AS "마감_사유",
       c.model_score AS "점수",c.grade AS "등급",open_at AS "공개",closed_at AS "마감"
  FROM offers JOIN match_candidates c USING(run_id,driver_id) WHERE request_id='ex-c1' ORDER BY c.rank;
DO $history$
BEGIN
    IF (SELECT count(*) FROM offer_training_examples WHERE request_id IN ('ex-c1','ex-c2','ex-c3','ex-c4'))<>2
       OR NOT EXISTS (SELECT FROM offer_training_examples WHERE offer_id='ex-cr1:ex-A' AND label=1 AND response_sec=20
                      AND prefers_destination IS FALSE AND slack_min=10 AND remaining_min=10 AND dispatch_mode='AUTO')
       OR NOT EXISTS (SELECT FROM offer_training_examples WHERE offer_id='ex-cr3:ex-B' AND label=0 AND prefers_destination)
       OR EXISTS (SELECT FROM auto_training_examples WHERE run_id IN ('ex-cr1','ex-cr3')) THEN
        RAISE EXCEPTION '학습 행 또는 실측 분리 오류';
    END IF;
    BEGIN
        UPDATE match_candidates SET prefers_destination=true WHERE run_id='ex-cr1' AND driver_id='ex-A';
        RAISE EXCEPTION '확정 평가 수정 허용';
    EXCEPTION WHEN check_violation THEN IF SQLERRM NOT LIKE 'EVALUATION_LOCKED%' THEN RAISE; END IF; END;
    BEGIN
        UPDATE match_runs SET model_version='changed' WHERE run_id='ex-cr1';
        RAISE EXCEPTION '확정 버전 수정 허용';
    EXCEPTION WHEN check_violation THEN IF SQLERRM NOT LIKE 'EVALUATION_LOCKED%' THEN RAISE; END IF; END;
    BEGIN
        DELETE FROM offers WHERE offer_id='ex-cr3:ex-B';
        RAISE EXCEPTION '거절 이력 삭제 허용';
    EXCEPTION WHEN check_violation THEN IF SQLERRM NOT LIKE 'PUBLICATION_LOCKED%' THEN RAISE; END IF; END;
    RAISE NOTICE 'PASS 수락 1·거절 0, 취소·만료 제외, 평가 당시 값과 버전 보존';
END $history$;

SELECT driver_id,remaining_min,snapshot_slack_min(feature_snapshot) AS slack_min,model_score,grade
FROM match_candidates WHERE run_id='ex-preview';
SELECT offer_id,run_id,dispatch_mode,label,prefers_destination,remaining_min,slack_min,response_sec
FROM offer_training_examples WHERE request_id IN ('ex-c1','ex-c2','ex-c3','ex-c4') ORDER BY offer_id;
ROLLBACK;
