-- WBS 3.3 · 서버 내부용 함수. DB v0.5부터 설치본과 이관본의 M절에 들어 있어 따로 적용하지 않아도 된다.
-- 새 함수는 신규 설치 SQL과 새 마이그레이션을 함께 맞춘다. 기존 이관 파일은 수정하지 않는다.
-- 다시 실행해도 결과는 같다.
-- 원본 함수와 테이블은 바꾸지 않는다. 최초 자동 배차에만 사용한다.
-- 발송·재매칭은 Python의 publish()에서 같은 트랜잭션으로 호출한다.
-- 제안이 0건이면 offers만으로 발송과 미리보기를 구분할 수 없다.
CREATE TABLE IF NOT EXISTS freight.initial_publications (
    run_id text PRIMARY KEY REFERENCES freight.match_runs(run_id),
    expected_revision integer NOT NULL CHECK (expected_revision > 0),
    ttl_seconds integer NOT NULL CHECK (ttl_seconds > 0)
);

CREATE OR REPLACE FUNCTION freight.begin_pickup_change(
    p_request text, p_shipper text, p_expected integer, p_pickup timestamptz,
    p_submission text, p_at timestamptz DEFAULT NULL
) RETURNS integer LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE
    q requests%ROWTYPE; r request_revisions%ROWTYPE; item cargo_items%ROWTYPE;
    stamp timestamptz;
BEGIN
    SELECT * INTO q FROM requests WHERE request_id=p_request AND shipper_id=p_shipper FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'REQUEST_NOT_FOUND'; END IF;
    IF q.status NOT IN ('OPEN','OFFERING','ON_HOLD') THEN RAISE EXCEPTION 'REQUEST_LOCKED'; END IF;
    IF q.current_revision IS DISTINCT FROM p_expected THEN RAISE EXCEPTION 'STALE_REQUEST'; END IF;
    IF nullif(btrim(p_submission),'') IS NULL THEN RAISE EXCEPTION 'SUBMISSION_REQUIRED'; END IF;
    stamp := CASE WHEN q.data_mode='DEMO' THEN coalesce(p_at,clock_timestamp()) ELSE clock_timestamp() END;
    SELECT * INTO STRICT r FROM request_revisions WHERE request_id=p_request AND revision=p_expected;
    IF r.dispatch_mode<>'AUTO' OR p_pickup IS NULL OR p_pickup=r.selected_pickup_at
       OR p_pickup NOT BETWEEN r.preferred_at AND r.latest_at OR p_pickup<stamp
       OR mod(extract(epoch FROM p_pickup-r.preferred_at),60::numeric*r.step_min)<>0
       OR p_pickup>r.delivery_deadline_at THEN RAISE EXCEPTION 'INVALID_PICKUP'; END IF;
    IF EXISTS (SELECT FROM offers WHERE request_id=p_request AND offered_at>stamp)
       THEN RAISE EXCEPTION 'INVALID_TIME'; END IF;
    UPDATE offers SET response='EXPIRED' WHERE request_id=p_request AND response='PENDING' AND expires_at<=stamp;

    -- 전체 행을 복사해 단가·화물·연락처 등 시간 외 조건을 보존한다.
    r.revision := p_expected+1;
    r.selected_pickup_at := p_pickup;
    r.submission_id := p_submission;
    r.created_at := stamp;
    INSERT INTO request_revisions SELECT r.*;
    FOR item IN SELECT * FROM cargo_items WHERE request_id=p_request AND revision=p_expected LOOP
        item.cargo_item_id := gen_random_uuid()::text;
        item.revision := r.revision;
        INSERT INTO cargo_items SELECT item.*;
    END LOOP;
    -- 원본 트리거가 이전 차수의 대기 제안만 REVISED로 마감한다.
    UPDATE requests SET current_revision=r.revision,status='OPEN' WHERE request_id=p_request;
    RETURN r.revision;
END $$;

-- 만료 작업이 늦거나 정확히 공개 시각에 상태가 바뀌어도 모든 대기 제안을 검사한다.
-- p_invalid에는 서버가 위치·이전 하차·다음 예약 등을 재검사해 제외한 제안 ID만 넣는다.
CREATE OR REPLACE FUNCTION freight.refresh_initial(
    p_request text, p_at timestamptz DEFAULT NULL, p_invalid text[] DEFAULT '{}'
) RETURNS timestamptz LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE q requests%ROWTYPE; stamp timestamptz;
BEGIN
    SELECT * INTO STRICT q FROM requests WHERE request_id=p_request FOR UPDATE;
    stamp := CASE WHEN q.data_mode='DEMO' THEN coalesce(p_at,clock_timestamp()) ELSE clock_timestamp() END;
    IF q.status NOT IN ('OFFERING','ON_HOLD') THEN RETURN stamp; END IF;
    IF q.status='ON_HOLD' AND NOT EXISTS (
        SELECT FROM offers WHERE request_id=p_request AND revision=q.current_revision
            AND match_mode='INITIAL' AND response='PENDING'
    ) THEN RETURN stamp; END IF;
    IF NOT EXISTS (SELECT FROM request_revisions WHERE request_id=p_request AND revision=q.current_revision
                   AND dispatch_mode='AUTO') THEN RAISE EXCEPTION 'AUTO_ONLY'; END IF;
    IF EXISTS (SELECT FROM offers WHERE request_id=p_request AND response='PENDING' AND match_mode<>'INITIAL')
        THEN RAISE EXCEPTION 'INITIAL_ONLY'; END IF;
    UPDATE offers SET response='EXPIRED'
     WHERE request_id=p_request AND response='PENDING' AND expires_at<=stamp;
    UPDATE offers o SET response='CANCELLED', closed_at=stamp,
           cancel_reason=CASE WHEN offer_overlaps(o.run_id,o.driver_id,o.vehicle_id)
                              THEN 'OVERLAP' ELSE 'INELIGIBLE' END
      FROM match_runs m, match_candidates c, driver_availability a, drivers d, vehicles v, request_revisions r
     WHERE o.request_id=p_request AND o.response='PENDING' AND o.offered_at<=stamp
       AND m.run_id=o.run_id AND (c.run_id,c.driver_id)=(o.run_id,o.driver_id)
       AND a.availability_id=c.availability_id AND d.driver_id=o.driver_id AND v.vehicle_id=o.vehicle_id
       AND (r.request_id,r.revision)=(o.request_id,o.revision)
       AND (o.offer_id=ANY(p_invalid) OR d.approval_status<>'APPROVED'
            OR o.revision<>q.current_revision OR v.vehicle_type<>r.required_type OR v.capacity_kg<r.weight_kg
            OR (r.volume_m3 IS NOT NULL AND (v.capacity_volume_m3 IS NULL OR v.capacity_volume_m3<r.volume_m3))
            OR (a.origin_hub_id,a.destination_hub_id)<>(r.origin_hub_id,r.destination_hub_id)
            OR c.deadhead_km IS NULL OR c.deadhead_km>m.max_deadhead_km OR c.approach_min IS NULL
            OR greatest(a.available_from,stamp)>lower(offer_window(o.run_id,o.driver_id))
            OR upper(offer_window(o.run_id,o.driver_id))>least(a.available_to,r.delivery_deadline_at)
            OR offer_overlaps(o.run_id,o.driver_id,o.vehicle_id));
    IF NOT EXISTS (SELECT FROM offers WHERE request_id=p_request AND response='PENDING' AND offered_at>stamp)
        THEN PERFORM refresh_offers(p_request,stamp); END IF;
    RETURN stamp;
END $$;

-- 시간대 미리보기와 구분한다. 현재 차수의 실제 응답 가능 제안만 기사에게 전달한다.
DROP FUNCTION IF EXISTS freight.active_initial(text,timestamptz,text[]);
CREATE OR REPLACE FUNCTION freight.active_initial(
    p_driver text, p_at timestamptz DEFAULT NULL, p_invalid text[] DEFAULT '{}'
) RETURNS TABLE(offer_id text,request_id text,revision integer,origin_hub_id text,destination_hub_id text,
    required_type text,weight_kg integer,pickup_at timestamptz,expected_unload_at timestamptz,
    offered_krw bigint,expires_at timestamptz)
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE rid text; stamp timestamptz; mode text;
BEGIN
    SELECT d.data_mode INTO mode FROM drivers d WHERE d.driver_id=p_driver;
    FOR rid IN SELECT o.request_id FROM offers o JOIN request_revisions r
               ON (r.request_id,r.revision)=(o.request_id,o.revision)
               WHERE o.driver_id=p_driver AND o.response='PENDING' AND r.dispatch_mode='AUTO'
               AND o.match_mode='INITIAL' ORDER BY o.request_id LOOP
        PERFORM refresh_initial(rid,p_at,p_invalid);
    END LOOP;
    stamp := CASE WHEN mode='DEMO' THEN coalesce(p_at,clock_timestamp()) ELSE clock_timestamp() END;
    RETURN QUERY
    SELECT f.offer_id,f.request_id,f.revision,r.origin_hub_id,r.destination_hub_id,r.required_type,r.weight_kg,
           f.pickup_at,f.pickup_at+make_interval(mins=>r.load_min+r.drive_min+r.unload_min),
           f.offered_krw,f.expires_at
      FROM driver_offers(p_driver,stamp) f
      JOIN requests q ON (q.request_id,q.current_revision)=(f.request_id,f.revision)
      JOIN request_revisions r ON (r.request_id,r.revision)=(f.request_id,f.revision)
     WHERE q.status='OFFERING' AND r.dispatch_mode='AUTO' AND f.match_mode='INITIAL' AND f.response='PENDING'
       AND EXISTS (SELECT FROM drivers d WHERE d.driver_id=p_driver AND d.accepting_calls)
       AND f.open_at<=stamp AND stamp<f.expires_at ORDER BY f.display_order;
END $$;

-- 원본 respond_offer의 ACCEPTED 뒤에 빠질 수 없는 운행·배차·경로를 같은 거래에서 기록한다.
CREATE OR REPLACE FUNCTION freight.respond_initial(
    p_offer_id text,p_driver_id text,p_response text,p_at timestamptz DEFAULT NULL,
    p_invalid text[] DEFAULT '{}'
) RETURNS TABLE(result_code text,confirmed_assignment_id text)
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE o offers%ROWTYPE; r request_revisions%ROWTYPE; stamp timestamptz; answer record;
        tid text; aid text; src text; dst text; window_at tstzrange;
BEGIN
    IF p_response IS NULL OR p_response NOT IN ('ACCEPTED','REJECTED') THEN RAISE EXCEPTION 'INVALID_RESPONSE'; END IF;
    SELECT f.* INTO o FROM offers f JOIN request_revisions x USING(request_id,revision)
     WHERE f.offer_id=p_offer_id AND f.driver_id=p_driver_id AND f.match_mode='INITIAL' AND x.dispatch_mode='AUTO';
    IF NOT FOUND THEN RAISE EXCEPTION 'OFFER_NOT_FOUND'; END IF;
    PERFORM 1 FROM requests WHERE request_id=o.request_id FOR UPDATE;
    SELECT * INTO STRICT o FROM offers WHERE offer_id=p_offer_id FOR UPDATE;
    IF o.response='PENDING' THEN
        -- 잠금을 기다리는 사이에 다른 요청이 확정되거나 마감 시각이 지날 수 있다.
        PERFORM 1 FROM drivers WHERE driver_id=p_driver_id FOR NO KEY UPDATE;
        PERFORM 1 FROM vehicles WHERE vehicle_id=o.vehicle_id FOR NO KEY UPDATE;
        PERFORM 1 FROM driver_availability a JOIN match_candidates c USING(availability_id)
          WHERE c.run_id=o.run_id AND c.driver_id=p_driver_id FOR SHARE OF a;
        stamp := refresh_initial(o.request_id,p_at,p_invalid);
    END IF;
    SELECT * INTO STRICT answer FROM respond_offer(p_offer_id,p_driver_id,p_response,coalesce(stamp,clock_timestamp()));
    IF answer.result_code<>'ACCEPTED' THEN
        RETURN QUERY SELECT answer.result_code,answer.confirmed_assignment_id;
        RETURN;
    END IF;
    SELECT * INTO STRICT o FROM offers WHERE offer_id=p_offer_id;
    SELECT * INTO STRICT r FROM request_revisions WHERE request_id=o.request_id AND revision=o.revision;
    IF r.route_km IS NULL THEN RAISE EXCEPTION 'ROUTE_DISTANCE_REQUIRED'; END IF;
    tid:=gen_random_uuid()::text; aid:=gen_random_uuid()::text;
    src:=gen_random_uuid()::text; dst:=gen_random_uuid()::text;
    window_at:=offer_window(o.run_id,o.driver_id);
    INSERT INTO trips(trip_id,driver_id,vehicle_id,reserved_from,reserved_to,data_mode)
        VALUES(tid,o.driver_id,o.vehicle_id,lower(window_at),upper(window_at),o.data_mode);
    INSERT INTO assignments(assignment_id,request_id,request_revision,offer_id,driver_id,vehicle_id,
                            trip_id,joined_revision,assigned_at,reserved_from,reserved_to)
        VALUES(aid,o.request_id,o.revision,o.offer_id,o.driver_id,o.vehicle_id,tid,1,o.responded_at,
               lower(window_at),upper(window_at));
    INSERT INTO trip_orders(trip_id,request_id,request_revision,assignment_id)
        VALUES(tid,o.request_id,o.revision,aid);
    INSERT INTO route_revisions(trip_id,route_revision,route_source,total_km,total_min)
        VALUES(tid,1,CASE WHEN o.data_mode='DEMO' THEN 'DEMO' ELSE 'REQUEST' END,
               r.route_km,r.load_min+r.drive_min+r.unload_min);
    INSERT INTO trip_stops(stop_id,trip_id,route_revision,stop_seq,hub_id,planned_arrival_at,planned_departure_at)
        VALUES(src,tid,1,1,r.origin_hub_id,r.selected_pickup_at,r.selected_pickup_at+make_interval(mins=>r.load_min)),
              (dst,tid,1,2,r.destination_hub_id,r.selected_pickup_at+make_interval(mins=>r.load_min+r.drive_min),
               upper(window_at));
    INSERT INTO trip_stop_actions(stop_id,action_seq,trip_id,route_revision,request_id,action_type)
        VALUES(src,1,tid,1,o.request_id,'PICKUP'),(dst,1,tid,1,o.request_id,'DROPOFF');
    INSERT INTO trip_segments(trip_id,route_revision,segment_seq,from_stop_id,to_stop_id,segment_km,segment_min)
        VALUES(tid,1,1,src,dst,r.route_km,r.drive_min);
    UPDATE route_revisions SET confirmed=true WHERE trip_id=tid AND route_revision=1;
    RETURN QUERY SELECT 'ACCEPTED'::text,aid;
END $$;

-- 공통 함수 수정: 설치 SQL P절 및 새 마이그레이션과 동기화
CREATE OR REPLACE FUNCTION freight.refresh_offers(p_request_id text,p_at timestamptz) RETURNS void
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE gap interval; auto_initial boolean;
BEGIN
    UPDATE offers f SET response='CANCELLED',closed_at=p_at,
           cancel_reason=CASE WHEN f.match_mode='INITIAL' AND offer_overlaps(f.run_id,f.driver_id,f.vehicle_id)
                              THEN 'OVERLAP' ELSE 'INELIGIBLE' END
     WHERE f.request_id=p_request_id AND f.response='PENDING' AND f.open_at>p_at
       AND (NOT EXISTS (SELECT FROM drivers d WHERE d.driver_id=f.driver_id AND d.approval_status='APPROVED'
            AND (d.accepting_calls OR (f.match_mode='INITIAL' AND EXISTS (
                SELECT FROM request_revisions r WHERE (r.request_id,r.revision)=(f.request_id,f.revision)
                AND r.dispatch_mode='AUTO'))))
            OR (f.match_mode='INITIAL' AND (offer_overlaps(f.run_id,f.driver_id,f.vehicle_id)
                OR p_at>lower(offer_window(f.run_id,f.driver_id)))));
    -- 최초 자동 콜은 OFF 제안을 보존하지만 응답 가능한 공개 그룹 계산에서는 제외한다.
    SELECT EXISTS (
        SELECT FROM requests q JOIN request_revisions r ON
            (r.request_id,r.revision)=(q.request_id,q.current_revision)
        WHERE q.request_id=p_request_id AND r.dispatch_mode='AUTO'
          AND q.status IN ('OFFERING','ON_HOLD')
    ) AND NOT EXISTS (
        SELECT FROM offers WHERE request_id=p_request_id AND response='PENDING' AND match_mode<>'INITIAL'
    ) INTO auto_initial;
    IF auto_initial THEN
        IF NOT EXISTS (
            SELECT FROM offers o JOIN drivers d USING(driver_id)
            JOIN requests q ON q.request_id=o.request_id AND q.current_revision=o.revision
            WHERE o.request_id=p_request_id AND o.response='PENDING' AND o.expires_at>p_at
              AND d.accepting_calls AND d.approval_status='APPROVED'
        ) THEN
            -- 모든 유효한 콜이 OFF일 때도 원래 만료까지 보존한다. 화면은 즉시 보류.
            UPDATE requests SET status='ON_HOLD'
             WHERE request_id=p_request_id AND status='OFFERING'
               AND NOT EXISTS (SELECT FROM offers WHERE request_id=p_request_id AND response='ACCEPTED');
            RETURN;
        END IF;
        -- ON 복원: 최신 차수의 응답 가능 콜이 남아 있을 때만 재공개.
        UPDATE requests SET status='OFFERING' WHERE request_id=p_request_id AND status='ON_HOLD';
        IF NOT EXISTS (
            SELECT FROM offers o JOIN drivers d USING(driver_id)
            JOIN requests q ON q.request_id=o.request_id AND q.current_revision=o.revision
            WHERE o.request_id=p_request_id AND o.response='PENDING' AND o.expires_at>p_at
              AND o.open_at<=p_at AND d.accepting_calls AND d.approval_status='APPROVED'
        ) THEN
            SELECT min(o.open_at)-p_at INTO gap FROM offers o JOIN drivers d USING(driver_id)
            JOIN requests q ON q.request_id=o.request_id AND q.current_revision=o.revision
             WHERE o.request_id=p_request_id AND o.response='PENDING' AND o.expires_at>p_at
               AND d.accepting_calls AND d.approval_status='APPROVED';
            IF gap IS NOT NULL AND gap>interval '0' THEN
                -- 이미 공개된 콜은 변경하지 않는다. 뒤의 등급은 간격을 유지하고
                -- 먼저 예정되었던 OFF 콜은 현재 시각보다 전으로 당기지 않는다.
                UPDATE offers SET open_at=greatest(p_at,open_at-gap)
                 WHERE request_id=p_request_id AND response='PENDING' AND open_at>p_at
                   AND expires_at>p_at;
            END IF;
        END IF;
        RETURN;
    END IF;
    -- 혼적 등 기존 경로의 공개 규칙은 수정하지 않는다.
    IF NOT EXISTS (SELECT FROM offers WHERE request_id=p_request_id AND response='PENDING' AND open_at<=p_at) THEN
        SELECT min(open_at)-p_at INTO gap FROM offers WHERE request_id=p_request_id AND response='PENDING';
        IF gap IS NOT NULL THEN
            UPDATE offers SET open_at=open_at-gap WHERE request_id=p_request_id AND response='PENDING';
        END IF;
    END IF;
    UPDATE requests SET status='ON_HOLD' WHERE request_id=p_request_id AND status='OFFERING'
       AND NOT EXISTS (SELECT FROM offers WHERE request_id=p_request_id AND response IN ('PENDING','ACCEPTED'));
END $$;

CREATE OR REPLACE FUNCTION freight.driver_offers(p_driver_id text,p_as_of timestamptz DEFAULT clock_timestamp())
RETURNS TABLE (offer_id text,request_id text,revision integer,match_mode text,pickup_at timestamptz,offered_krw bigint,
               open_at timestamptz,expires_at timestamptz,response text,cancel_reason text,
               recommend_reasons text[],priority_until timestamptz,display_order bigint)
LANGUAGE sql STABLE SET search_path=freight,pg_catalog AS $$
    SELECT o.offer_id,o.request_id,o.revision,o.match_mode,m.pickup_at,o.offered_krw,o.open_at,o.expires_at,
           o.response,o.cancel_reason,c.recommend_reasons,
           CASE WHEN o.response='PENDING' THEN (SELECT min(z.open_at) FROM offers z
                WHERE z.request_id=o.request_id AND z.response='PENDING' AND z.open_at>p_as_of) END,
           row_number() OVER (PARTITION BY o.response
               ORDER BY c.model_score DESC NULLS LAST,c.deadhead_km NULLS LAST,o.offer_id)
      FROM offers o JOIN match_runs m ON m.run_id=o.run_id
      JOIN match_candidates c ON c.run_id=o.run_id AND c.driver_id=o.driver_id
     WHERE o.driver_id=p_driver_id AND o.open_at<=p_as_of
          AND NOT (o.response='PENDING' AND o.match_mode='INITIAL'
              AND EXISTS (SELECT FROM request_revisions r WHERE (r.request_id,r.revision)=(o.request_id,o.revision) AND r.dispatch_mode='AUTO')
              AND NOT EXISTS (SELECT FROM drivers d WHERE d.driver_id=o.driver_id AND d.accepting_calls)) AND (o.closed_at IS NULL OR o.closed_at>=o.open_at)
$$;

CREATE OR REPLACE FUNCTION freight.respond_offer(p_offer_id text,p_driver_id text,p_response text,p_at timestamptz DEFAULT clock_timestamp())
RETURNS TABLE (result_code text,confirmed_assignment_id text)
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE o offers%ROWTYPE; rid text; at_time timestamptz:=p_at;
BEGIN
    IF p_response IS NULL OR p_response NOT IN ('ACCEPTED','REJECTED') THEN RAISE EXCEPTION 'INVALID_RESPONSE'; END IF;
    SELECT request_id INTO rid FROM offers WHERE offer_id=p_offer_id AND driver_id=p_driver_id;
    IF NOT FOUND THEN RAISE EXCEPTION 'OFFER_NOT_FOUND 본인에게 온 제안에만 응답할 수 있습니다.'; END IF;
    PERFORM 1 FROM requests WHERE request_id=rid FOR UPDATE;
    SELECT * INTO STRICT o FROM offers WHERE offer_id=p_offer_id FOR UPDATE;
    IF o.response='ACCEPTED' THEN
        RETURN QUERY SELECT 'ALREADY_ACCEPTED'::text,b.assignment_id FROM assignments b WHERE b.offer_id=p_offer_id;
        RETURN;
    ELSIF o.response='CANCELLED' THEN
        RETURN QUERY SELECT o.cancel_reason,NULL::text; RETURN;
    ELSIF o.response<>'PENDING' THEN
        RETURN QUERY SELECT o.response,NULL::text; RETURN;
    END IF;
    IF o.data_mode='REAL' THEN at_time:=clock_timestamp(); END IF;
    IF at_time>=o.expires_at THEN
        UPDATE offers SET response='EXPIRED' WHERE offer_id=p_offer_id;
        PERFORM refresh_offers(rid,at_time);
        RETURN QUERY SELECT 'EXPIRED'::text,NULL::text; RETURN;
    END IF;
    IF at_time<o.open_at THEN
        RETURN QUERY SELECT 'NOT_OPEN'::text,NULL::text; RETURN;
    END IF;
    -- 한 기사가 겹치는 두 요청을 동시에 수락하면 기사 행에서 기다렸다가 앞선 배차를 보고 판단한다.
    -- 자동 최초 콜은 OFF 중에는 대기 제안을 유지하되 응답을 막는다.
    -- 기사 행 잠금 뒤에 상태를 다시 읽어 ON/OFF와 수락의 순서를 보장한다.
    IF o.match_mode='INITIAL' AND EXISTS (
        SELECT FROM request_revisions r WHERE (r.request_id,r.revision)=(o.request_id,o.revision)
        AND r.dispatch_mode='AUTO') THEN
        PERFORM 1 FROM drivers WHERE driver_id=o.driver_id FOR NO KEY UPDATE;
        IF NOT EXISTS (SELECT FROM drivers WHERE driver_id=o.driver_id AND accepting_calls) THEN
            RETURN QUERY SELECT 'OFF_DUTY'::text,NULL::text; RETURN;
        END IF;
    ELSIF p_response='ACCEPTED' THEN
        PERFORM 1 FROM drivers WHERE driver_id=o.driver_id FOR NO KEY UPDATE;
    END IF;
    IF p_response='ACCEPTED' AND o.match_mode='INITIAL' AND offer_overlaps(o.run_id,o.driver_id,o.vehicle_id) THEN
        UPDATE offers SET response='CANCELLED',cancel_reason='OVERLAP',closed_at=at_time WHERE offer_id=p_offer_id;
        PERFORM refresh_offers(rid,at_time);
        RETURN QUERY SELECT 'OVERLAP'::text,NULL::text; RETURN;
    END IF;
    UPDATE offers SET response=p_response,responded_at=at_time WHERE offer_id=p_offer_id;
    IF p_response='REJECTED' THEN PERFORM refresh_offers(rid,at_time); END IF;
    RETURN QUERY SELECT p_response,NULL::text;
END $$;

-- 수동 SQL 설치에서도 보류된 자동 콜의 원래 만료와 복원 규칙이 적용된다.
CREATE OR REPLACE FUNCTION freight.expire_offers(p_as_of timestamptz DEFAULT clock_timestamp()) RETURNS integer
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE x record; n integer:=0;
BEGIN
    FOR x IN SELECT q.request_id,r.dispatch_mode FROM requests q
       JOIN request_revisions r ON (r.request_id,r.revision)=(q.request_id,q.current_revision)
       WHERE (
           q.status='OFFERING' AND (
               EXISTS (SELECT FROM offers f WHERE f.request_id=q.request_id AND f.response='PENDING'
                       AND (f.expires_at<=p_as_of OR f.open_at>p_as_of))
               OR NOT EXISTS (SELECT FROM offers f WHERE f.request_id=q.request_id AND f.response IN ('PENDING','ACCEPTED'))
           )
       ) OR (
           q.status IN ('OFFERING','ON_HOLD') AND r.dispatch_mode='AUTO'
           AND EXISTS (SELECT FROM offers f JOIN drivers d USING(driver_id)
                       WHERE f.request_id=q.request_id AND f.revision=q.current_revision
                         AND f.match_mode='INITIAL' AND f.response='PENDING'
                         AND (q.status='ON_HOLD' OR NOT d.accepting_calls))
       ) FOR UPDATE OF q SKIP LOCKED
    LOOP
        IF x.dispatch_mode='AUTO' AND NOT EXISTS (
            SELECT FROM offers WHERE request_id=x.request_id AND response='PENDING' AND match_mode<>'INITIAL'
        ) THEN
            PERFORM refresh_initial(x.request_id,p_as_of);
        ELSE
            UPDATE offers SET response='EXPIRED'
             WHERE request_id=x.request_id AND response='PENDING' AND expires_at<=p_as_of;
            PERFORM refresh_offers(x.request_id,p_as_of);
        END IF;
        n:=n+1;
    END LOOP;
    RETURN n;
END $$;
