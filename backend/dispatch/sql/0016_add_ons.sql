-- 혼적 수락에 필요한 두 가지.
-- 1) 차량의 문 크기. 비어 있으면 혼적을 제안하지 않는다.
ALTER TABLE freight.vehicles ADD COLUMN IF NOT EXISTS door_width_m numeric(8,3) CHECK (door_width_m > 0);
ALTER TABLE freight.vehicles ADD COLUMN IF NOT EXISTS door_height_m numeric(8,3) CHECK (door_height_m > 0);
COMMENT ON COLUMN freight.vehicles.door_width_m IS '적재함 문의 너비(m). 화물이 문을 지날 수 있는지 확인한다.';
COMMENT ON COLUMN freight.vehicles.door_height_m IS '적재함 문의 높이(m)';

-- 2) 경로를 확정할 때 혼적 규칙을 종류 코드(category_code)로 찾는다. CARGO-v1이 코드로 적혀 있기 때문이다.
--    코드가 없는 화물은 예전처럼 품명(cargo_category)으로 찾는다. 규칙이 없으면 확정할 수 없다. 나머지는 처음과 같다.
CREATE OR REPLACE FUNCTION freight.confirm_route() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE
    tid text := NEW.trip_id; rev integer := NEW.route_revision; tr trips%ROWTYPE;
    v vehicles%ROWTYPE; n integer; z record; p trip_stops%ROWTYPE; d trip_stops%ROWTYPE;
    ver text; first_at timestamptz; last_at timestamptz;
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.confirmed THEN RAISE EXCEPTION 'DRAFT_REQUIRED 먼저 방문지와 작업을 작성하세요.'; END IF;
        RETURN NEW;
    END IF;
    IF OLD.confirmed OR (tid,rev)<>(OLD.trip_id,OLD.route_revision) THEN RAISE EXCEPTION 'CONFIRMED_ROUTE'; END IF;
    IF NOT NEW.confirmed THEN RETURN NEW; END IF;
    SELECT * INTO STRICT tr FROM trips WHERE trip_id=tid FOR UPDATE;
    SELECT * INTO STRICT v FROM vehicles WHERE vehicle_id=tr.vehicle_id FOR SHARE;
    IF tr.status='COMPLETED' OR tr.current_route_revision<>greatest(1,rev-1)
       OR NOT EXISTS (SELECT FROM assignments WHERE trip_id=tid AND joined_revision=rev) THEN
        RAISE EXCEPTION 'STALE_ROUTE 현재 운행과 이번에 추가한 배차를 확인하세요.';
    END IF;
    SELECT count(*),min(planned_arrival_at),max(planned_departure_at) INTO n,first_at,last_at
      FROM trip_stops WHERE trip_id=tid AND route_revision=rev;
    IF n<2 OR first_at<tr.reserved_from OR last_at>tr.reserved_to
       OR (SELECT count(*) FROM trip_segments WHERE trip_id=tid AND route_revision=rev)<>n-1 THEN
        RAISE EXCEPTION 'ROUTE_INCOMPLETE 방문지, 연결 구간 수 또는 운행 예약 시간을 확인하세요.';
    END IF;
    IF NOT EXISTS (SELECT FROM trip_stops WHERE trip_id=tid AND route_revision=rev AND stop_seq=1)
       OR EXISTS (SELECT FROM trip_segments g JOIN trip_stops s ON s.stop_id=g.from_stop_id
                  JOIN trip_stops e ON e.stop_id=g.to_stop_id
                  WHERE g.trip_id=tid AND g.route_revision=rev
                    AND e.planned_arrival_at < s.planned_departure_at + make_interval(mins=>g.segment_min)) THEN
        RAISE EXCEPTION 'ROUTE_TIME 잘못된 시작 순서 또는 구간 이동 시간입니다.';
    END IF;
    IF rev>1 THEN
        SELECT rc.rule_version INTO STRICT ver FROM assignments a JOIN offers o USING(offer_id)
        JOIN route_candidates rc ON rc.route_candidate_id=o.route_candidate_id
        WHERE a.trip_id=tid AND a.joined_revision=rev;
        IF EXISTS (
            SELECT FROM trip_stops s LEFT JOIN trip_stops u
              ON u.trip_id=tid AND u.route_revision=rev AND u.stop_seq=s.stop_seq
             WHERE s.trip_id=tid AND s.route_revision=rev-1 AND s.actual_departure_at IS NOT NULL
               AND (s.hub_id,s.actual_arrival_at,s.actual_departure_at) IS DISTINCT FROM
                   (u.hub_id,u.actual_arrival_at,u.actual_departure_at)
        ) OR EXISTS (
            SELECT FROM trip_stops prev JOIN trip_stop_actions old_action ON old_action.stop_id=prev.stop_id
            WHERE prev.trip_id=tid AND prev.route_revision=rev-1 AND prev.actual_departure_at IS NOT NULL
              AND NOT EXISTS (
                SELECT FROM trip_stops cur JOIN trip_stop_actions cur_action ON cur_action.stop_id=cur.stop_id
                WHERE cur.trip_id=tid AND cur.route_revision=rev AND cur.stop_seq=prev.stop_seq
                AND (cur_action.action_seq,cur_action.request_id,cur_action.action_type)=
                    (old_action.action_seq,old_action.request_id,old_action.action_type)
              )
        ) THEN RAISE EXCEPTION 'PAST_STOP 완료한 방문의 위치, 작업과 실적을 보존하세요.'; END IF;
    END IF;
    FOR z IN
        SELECT r.*,a.joined_revision,av.available_from,av.available_to
        FROM trip_orders o JOIN assignments a USING(assignment_id)
        JOIN request_revisions r ON (r.request_id,r.revision)=(o.request_id,o.request_revision)
        JOIN offers f ON f.offer_id=a.offer_id JOIN match_candidates c ON (c.run_id,c.driver_id)=(f.run_id,f.driver_id)
        JOIN driver_availability av USING(availability_id)
        WHERE o.trip_id=tid AND a.joined_revision<=rev
    LOOP
        SELECT s.* INTO p FROM trip_stop_actions x JOIN trip_stops s USING(stop_id)
          WHERE x.trip_id=tid AND x.route_revision=rev AND x.request_id=z.request_id AND x.action_type='PICKUP';
        SELECT s.* INTO d FROM trip_stop_actions x JOIN trip_stops s USING(stop_id)
          WHERE x.trip_id=tid AND x.route_revision=rev AND x.request_id=z.request_id AND x.action_type='DROPOFF';
        IF p.stop_id IS NULL OR d.stop_id IS NULL OR p.stop_seq>=d.stop_seq
           OR p.hub_id<>z.origin_hub_id OR d.hub_id<>z.destination_hub_id THEN
            RAISE EXCEPTION 'STOP_ORDER 요청 %의 상하차 순서 또는 거점이 잘못됐습니다.',z.request_id;
        END IF;
        IF z.joined_revision=rev AND (p.actual_departure_at IS NOT NULL OR
            EXISTS (SELECT FROM trip_stops WHERE trip_id=tid AND route_revision=rev
                    AND actual_departure_at IS NOT NULL AND stop_seq>=p.stop_seq)) THEN
            RAISE EXCEPTION 'PAST_PICKUP 이미 지난 방문에는 화물을 추가할 수 없습니다.';
        END IF;
        IF greatest(p.planned_arrival_at,z.selected_pickup_at)>z.latest_at
           OR p.planned_departure_at<greatest(p.planned_arrival_at,z.selected_pickup_at)+make_interval(mins=>z.load_min)
           OR d.planned_departure_at<d.planned_arrival_at+make_interval(mins=>z.unload_min)
           OR tr.reserved_from<z.available_from OR tr.reserved_to>z.available_to THEN
            RAISE EXCEPTION 'TIME_WINDOW 상차 시간, 작업 소요 시간 또는 근무 범위 위반';
        END IF;
        IF d.planned_departure_at>z.delivery_deadline_at THEN RAISE EXCEPTION 'DELIVERY_DEADLINE'; END IF;
        IF v.vehicle_type<>z.required_type THEN RAISE EXCEPTION 'VEHICLE_TYPE'; END IF;
        IF rev>1 AND (NOT z.allow_consolidation OR z.delivery_deadline_at IS NULL OR z.volume_m3 IS NULL
                      OR v.capacity_volume_m3 IS NULL) THEN
            RAISE EXCEPTION 'REVIEW_REQUIRED 요청 %의 혼적 동의, 부피 또는 배송 마감 미확인',z.request_id;
        END IF;
    END LOOP;
    IF EXISTS (SELECT FROM v_action_loads WHERE trip_id=tid AND route_revision=rev
               AND (weight_after_kg NOT BETWEEN 0 AND v.capacity_kg)) THEN RAISE EXCEPTION 'SEGMENT_CAPACITY'; END IF;
    IF EXISTS (SELECT FROM v_action_loads WHERE trip_id=tid AND route_revision=rev
               AND (volume_after_m3 NOT BETWEEN 0 AND v.capacity_volume_m3)) THEN RAISE EXCEPTION 'SEGMENT_VOLUME'; END IF;
    IF EXISTS (
        SELECT FROM trip_segments g JOIN v_expected_segments x USING(trip_id,route_revision,segment_seq)
         WHERE g.trip_id=tid AND g.route_revision=rev AND
          (g.loaded_weight_kg,g.remaining_capacity_kg,g.loaded_volume_m3,g.remaining_volume_m3)
          IS DISTINCT FROM (x.loaded_weight_kg,x.remaining_capacity_kg,x.loaded_volume_m3,x.remaining_volume_m3)
    ) THEN RAISE EXCEPTION 'SEGMENT_LOAD_MISMATCH 작업 변경 후 구간을 다시 작성하세요.'; END IF;
    -- 같은 구간에 동시에 실리는 서로 다른 주문의 모든 품목 쌍만 확인한다.
    IF rev>1 AND EXISTS (
        WITH on_board AS (
            SELECT x.request_id,COALESCE(i.category_code,i.cargo_category) AS category,
                   int4range(sp.stop_seq,sd.stop_seq,'[)') AS covered
            FROM trip_stop_actions x JOIN trip_stops sp USING(stop_id)
            JOIN trip_stop_actions y ON (y.trip_id,y.route_revision,y.request_id)=(x.trip_id,x.route_revision,x.request_id)
            JOIN trip_stops sd ON sd.stop_id=y.stop_id
            JOIN trip_orders o ON (o.trip_id,o.request_id)=(tid,x.request_id)
            JOIN cargo_items i ON (i.request_id,i.revision)=(o.request_id,o.request_revision)
            WHERE x.trip_id=tid AND x.route_revision=rev AND x.action_type='PICKUP' AND y.action_type='DROPOFF'
        )
        SELECT FROM on_board a JOIN on_board b ON a.request_id<b.request_id AND a.covered && b.covered
        LEFT JOIN cargo_compatibility k ON k.rule_version=ver
          AND k.cargo_category_a=least(a.category COLLATE "C",b.category COLLATE "C")
          AND k.cargo_category_b=greatest(a.category COLLATE "C",b.category COLLATE "C")
        WHERE k.decision IS DISTINCT FROM 'ALLOW'
    ) THEN RAISE EXCEPTION 'CARGO_INCOMPATIBLE 혼적 금지 또는 미확인 규칙입니다.'; END IF;
    UPDATE trips SET current_route_revision=rev WHERE trip_id=tid;
    RETURN NEW;
END $$;
