-- 이음로 v0.4 → v0.5. 기존 테이블과 평가 원본을 보존한다.
-- Django에서는 0004와 0005 마이그레이션으로 적용한다. 수동 실행은 psql -X -v ON_ERROR_STOP=1 사용.
BEGIN;
SET LOCAL search_path = freight, public, extensions;
DO $check$
BEGIN
    IF to_regclass('freight.match_runs') IS NULL OR to_regclass('freight.match_candidates') IS NULL
       OR to_regclass('freight.offer_training_examples') IS NULL
       OR NOT EXISTS (SELECT FROM information_schema.columns WHERE table_schema='freight'
                      AND table_name='match_candidates' AND column_name='score_parts')
       OR NOT EXISTS (SELECT FROM pg_extension WHERE extname='postgis') THEN
        RAISE EXCEPTION '이음로 PostGIS v0.4 스키마를 먼저 확인하세요.';
    END IF;
END $check$;
LOCK TABLE freight.match_runs, freight.match_candidates, freight.offers IN SHARE ROW EXCLUSIVE MODE;

-- M. 자동 배차 발송·시각 변경·응답 (feat/명현-offer_rematch, 325a0a6)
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
    IF q.status<>'OFFERING' THEN RETURN stamp; END IF;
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
       AND (o.offer_id=ANY(p_invalid) OR d.approval_status<>'APPROVED' OR NOT d.accepting_calls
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
    offered_krw bigint,expires_at timestamptz,recommend_reasons text[])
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
           f.offered_krw,f.expires_at,f.recommend_reasons
      FROM driver_offers(p_driver,stamp) f
      JOIN requests q ON (q.request_id,q.current_revision)=(f.request_id,f.revision)
      JOIN request_revisions r ON (r.request_id,r.revision)=(f.request_id,f.revision)
     WHERE q.status='OFFERING' AND r.dispatch_mode='AUTO' AND f.match_mode='INITIAL' AND f.response='PENDING'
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

COMMENT ON TABLE freight.initial_publications IS '실제 자동 배차 발송 기록. 적격 기사 0명인 재시도도 run_id로 식별한다.';

-- N. v0.5 평가 기록. v0.4 행은 소급해서 현재 선호나 일정으로 채우지 않는다.
COMMENT ON COLUMN freight.match_candidates.remaining_min IS '근무 종료에서 예상 하차 완료를 뺀 정수 분. 탈락 시 음수 가능.';
COMMENT ON COLUMN freight.driver_availability.prefers_destination IS '도착지 선호 true, 비선호 false, 미설정 NULL.';
COMMENT ON COLUMN freight.match_candidates.prefers_destination IS '평가 시점의 도착지 선호. 미설정은 NULL, 비선호는 false.';
COMMENT ON COLUMN freight.match_candidates.feature_snapshot IS '추천 입력 기록. slack_min은 마감과 다음 예약 이동까지 고려한 점수용 분, by_availability는 근무별 사유.';

-- 기존 JSON에 빠진 키나 다른 형식이 있어도 조회 전체가 실패하지 않는다.
CREATE OR REPLACE FUNCTION freight.snapshot_slack_min(snapshot jsonb)
RETURNS bigint LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
    SELECT CASE WHEN jsonb_typeof(snapshot->'slack_min')='number'
                      AND snapshot->>'slack_min' ~ '^-?[0-9]{1,18}$'
                THEN (snapshot->>'slack_min')::bigint END
$$;

CREATE OR REPLACE FUNCTION freight.validate_evaluation(m freight.match_runs, c freight.match_candidates)
RETURNS void LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE
    s jsonb := c.feature_snapshot;
    slack bigint := snapshot_slack_min(s);
    part text;
    score_run boolean := m.policy='SCORE';
BEGIN
    IF NOT c.eligible AND (c.rank IS NOT NULL OR c.model_score IS NOT NULL OR c.grade IS NOT NULL
       OR c.score_parts IS NOT NULL OR cardinality(c.recommend_reasons)<>0
       OR cardinality(c.reason_codes)=0
       OR EXISTS (SELECT FROM unnest(c.reason_codes) code WHERE nullif(btrim(code),'') IS NULL)) THEN
        RAISE EXCEPTION 'REJECTED_CANDIDATE 탈락 사유만 남기고 점수·등급·순위·추천 이유를 비우세요.' USING ERRCODE='23514';
    END IF;

    -- 직접 배차와 별도 혼적 계산은 각각의 입력 규격을 쓴다.
    IF score_run OR (m.match_mode='INITIAL' AND (m.fallback_reason='SCORE_UNAVAILABLE'
                         OR s->>'schema_version'='recommendation.v1')) THEN
        IF (s->>'schema_version'='recommendation.v1' AND s->>'purpose' IN ('PREVIEW','SELECTED')
            AND jsonb_typeof(s->'weight_kg')='number' AND (s->>'weight_kg') ~ '^[1-9][0-9]*$'
            AND jsonb_typeof(s->'capacity_kg')='number' AND (s->>'capacity_kg') ~ '^[1-9][0-9]*$'
            AND jsonb_typeof(s->'by_availability')='object'
            AND jsonb_typeof(s->'by_availability'->c.availability_id)='array'
            AND c.remaining_min IS NOT NULL
            AND ((slack IS NOT NULL AND slack<=c.remaining_min AND (NOT c.eligible OR slack>=0))
                OR (NOT c.eligible AND 'MISSING_DATA'=ANY(c.reason_codes) AND s->'slack_min'='null'::jsonb))
           ) IS NOT TRUE THEN
            RAISE EXCEPTION 'INVALID_SNAPSHOT 평가 입력과 근무별 사유, 근무 여유 및 점수용 여유를 확인하세요.' USING ERRCODE='23514';
        END IF;
        IF c.eligible AND (cardinality(c.reason_codes)>0 OR s->'by_availability'->c.availability_id<>'[]'::jsonb) THEN
            RAISE EXCEPTION 'ELIGIBLE_REASON 적격인 대표 근무에 탈락 사유가 있습니다.' USING ERRCODE='23514';
        END IF;
        IF c.eligible AND score_run AND c.grade IS NULL THEN
            RAISE EXCEPTION 'GRADE_MISMATCH 적격 SCORE 후보의 등급이 누락됐습니다.' USING ERRCODE='23514';
        END IF;
    END IF;

    IF c.grade IS NOT NULL THEN
        FOREACH part IN ARRAY ARRAY['state','distance','slack','load','preference'] LOOP
            IF jsonb_typeof(c.score_parts->part) IS DISTINCT FROM 'number' OR (c.score_parts->>part)::numeric<0 THEN
                RAISE EXCEPTION 'INVALID_SCORE_PART % 항목에 0 이상의 숫자가 필요합니다.',part USING ERRCODE='23514';
            END IF;
        END LOOP;
        IF m.model_version='score-v1.1' AND (cardinality(c.recommend_reasons)>2 OR
           (c.score_parts->>'preference')::numeric <>
               CASE WHEN c.prefers_destination THEN 10 WHEN NOT c.prefers_destination THEN 0 ELSE 5 END) THEN
            RAISE EXCEPTION 'SCORE_V11 선호값과 선호 점수 또는 추천 이유 개수를 확인하세요.' USING ERRCODE='23514';
        END IF;
    END IF;
END $$;

-- 발송과 후보 변경이 같은 실행 행에서 직렬화되도록 한다.
CREATE OR REPLACE FUNCTION freight.guard_evaluation()
RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE
    m match_runs%ROWTYPE;
    rid text;
BEGIN
    IF TG_OP='UPDATE' AND NEW.run_id IS DISTINCT FROM OLD.run_id THEN
        RAISE EXCEPTION 'RUN_ID_LOCKED 재평가는 새 조회에 저장하세요.' USING ERRCODE='23514';
    END IF;
    rid := CASE WHEN TG_OP='DELETE' THEN OLD.run_id ELSE NEW.run_id END;
    SELECT * INTO STRICT m FROM match_runs WHERE run_id=rid FOR UPDATE;
    IF EXISTS (SELECT FROM offers WHERE run_id=rid) OR EXISTS (SELECT FROM initial_publications WHERE run_id=rid) THEN
        RAISE EXCEPTION 'EVALUATION_LOCKED 발송한 평가 %의 이력은 변경할 수 없습니다.',rid USING ERRCODE='23514';
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    IF TG_TABLE_NAME='match_candidates' THEN PERFORM validate_evaluation(m,NEW); END IF;
    RETURN NEW;
END $$;

-- 한 트랜잭션에서 점수식을 거리순 대체로 전환하는 경우 최종 상태를 검사한다.
CREATE OR REPLACE FUNCTION freight.check_run_policy()
RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE
    m match_runs%ROWTYPE;
    c match_candidates%ROWTYPE;
BEGIN
    SELECT * INTO m FROM match_runs WHERE run_id=NEW.run_id;
    IF NOT FOUND THEN RETURN NULL; END IF;
    FOR c IN SELECT * FROM match_candidates WHERE run_id=m.run_id LOOP
        PERFORM validate_evaluation(m,c);
    END LOOP;
    RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION freight.lock_publication_run()
RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE
    m match_runs%ROWTYPE;
    c match_candidates%ROWTYPE;
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'PUBLICATION_LOCKED 발송 근거를 유지하고 취소·만료는 제안 상태로 기록하세요.' USING ERRCODE='23514';
    END IF;
    SELECT * INTO STRICT m FROM match_runs WHERE run_id=NEW.run_id FOR UPDATE;
    IF TG_TABLE_NAME='offers' THEN
        SELECT * INTO STRICT c FROM match_candidates WHERE run_id=m.run_id AND driver_id=NEW.driver_id;
        IF c.feature_snapshot->>'purpose'='PREVIEW' THEN
            RAISE EXCEPTION 'PREVIEW_ONLY 미리보기는 재평가 후 발송하세요.' USING ERRCODE='23514';
        END IF;
        PERFORM validate_evaluation(m,c);
    END IF;
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS protect_candidate ON freight.match_candidates;
CREATE TRIGGER protect_candidate BEFORE INSERT OR UPDATE OR DELETE ON freight.match_candidates
    FOR EACH ROW EXECUTE FUNCTION freight.guard_evaluation();
DROP TRIGGER IF EXISTS protect_run ON freight.match_runs;
CREATE TRIGGER protect_run BEFORE UPDATE OR DELETE ON freight.match_runs
    FOR EACH ROW EXECUTE FUNCTION freight.guard_evaluation();
DROP TRIGGER IF EXISTS run_policy_check ON freight.match_runs;
CREATE CONSTRAINT TRIGGER run_policy_check AFTER UPDATE ON freight.match_runs
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW WHEN
    (OLD.policy IS DISTINCT FROM NEW.policy OR OLD.model_version IS DISTINCT FROM NEW.model_version
     OR OLD.fallback_reason IS DISTINCT FROM NEW.fallback_reason OR OLD.match_mode IS DISTINCT FROM NEW.match_mode)
    EXECUTE FUNCTION freight.check_run_policy();
DROP TRIGGER IF EXISTS offer_run_lock ON freight.offers;
CREATE TRIGGER offer_run_lock BEFORE INSERT OR DELETE ON freight.offers
    FOR EACH ROW EXECUTE FUNCTION freight.lock_publication_run();
DROP TRIGGER IF EXISTS publication_run_lock ON freight.initial_publications;
CREATE TRIGGER publication_run_lock BEFORE INSERT OR UPDATE OR DELETE ON freight.initial_publications
    FOR EACH ROW EXECUTE FUNCTION freight.lock_publication_run();

-- O. 0.4 열의 이름·형식·순서를 유지하고 분석용 열만 뒤에 붙인다.
CREATE OR REPLACE VIEW freight.offer_training_examples AS
SELECT o.offer_id,o.request_id,o.revision,o.driver_id,o.data_mode,o.offered_at,o.match_mode,
       o.trip_id,o.base_route_revision,m.policy,m.model_version,c.rank,c.deadhead_km,c.approach_min,
       c.remaining_min,c.load_ratio,c.prefers_destination,c.driver_state,c.feature_snapshot,
       o.offered_krw/NULLIF(r.route_km,0) AS fare_per_km,
       rc.route_overlap_ratio,rc.detour_km,rc.detour_min,rc.additional_profit_krw,
       CASE o.response WHEN 'ACCEPTED' THEN 1 WHEN 'REJECTED' THEN 0 END AS label,
       o.open_at,c.grade,extract(epoch FROM o.responded_at-o.open_at) AS response_sec,
       o.run_id,r.dispatch_mode,snapshot_slack_min(c.feature_snapshot) AS slack_min,c.model_score,c.score_parts
FROM offers o JOIN match_runs m USING(run_id) JOIN match_candidates c USING(run_id,driver_id)
JOIN request_revisions r ON (r.request_id,r.revision)=(o.request_id,o.revision)
LEFT JOIN route_candidates rc ON rc.route_candidate_id=o.route_candidate_id
WHERE o.response IN ('ACCEPTED','REJECTED');
COMMENT ON VIEW offer_training_examples IS '명시적으로 수락 또는 거절한 제안만 포함. response_sec는 공개 후 응답까지 걸린 초로 분석에만 쓰고 학습 입력에서 제외한다. 실측 학습 시 data_mode=REAL을 사용한다.';
-- 실측 최초 자동 추천 학습의 기본 입력 5개와 그룹 분할·추적용 키, 점수 계산에 쓴 실제 여유(slack_min).
-- 이미 만든 뷰에도 다시 적용되도록 slack_min은 맨 뒤에 붙인다.
CREATE OR REPLACE VIEW freight.auto_training_examples AS
SELECT offer_id,request_id,revision,run_id,deadhead_km,fare_per_km,remaining_min,load_ratio,prefers_destination,label,slack_min
FROM freight.offer_training_examples
WHERE data_mode='REAL' AND dispatch_mode='AUTO' AND match_mode='INITIAL';
COMMENT ON VIEW freight.auto_training_examples IS '실측 최초 자동 제안 중 명시적 응답만. 식별자는 추적·분할용이며 학습 피처에서 제외한다. slack_min은 배송 마감과 다음 예약까지 고려한 여유(분)이고 기록이 없으면 NULL이다.';

-- R. 화물 치수와 부피 (Django 0009와 같음)
-- 화물 치수는 셋 다 넣거나 비우고, 치수가 있으면 부피는 계산값과 같아야 한다.
-- 부피만 직접 입력한 화물은 그대로 저장된다.
ALTER TABLE freight.cargo_items
    DROP CONSTRAINT IF EXISTS cargo_size_complete,
    DROP CONSTRAINT IF EXISTS cargo_volume_matches_size;
ALTER TABLE freight.cargo_items
    ADD CONSTRAINT cargo_size_complete CHECK (num_nonnulls(length_m,width_m,height_m) IN (0,3)),
    ADD CONSTRAINT cargo_volume_matches_size CHECK (num_nonnulls(length_m,width_m,height_m) < 3
        OR volume_m3 IS NOT DISTINCT FROM ceil(length_m*width_m*height_m*quantity*10000)/10000);
COMMENT ON COLUMN freight.cargo_items.length_m IS '화물 한 개의 길이(m). 너비와 높이도 한 개 기준이다.';
COMMENT ON COLUMN freight.cargo_items.volume_m3 IS '품목 전체 부피(m³). 수량을 다시 곱하지 않는다. 치수가 있으면 소수 넷째 자리에서 올린 계산값과 같아야 한다.';

-- S. 화물 종류 코드표 (Django 0010과 같음)
-- 화물 종류 코드표(이슈 #32). 목록은 첫 버전이며 이름, 순서, 사용 여부는 행을 고쳐 바꾼다.
-- 이미 기사를 조회한 화물은 고칠 수 없으므로(REVISION_IN_USE) 기존 행은 채우지 않는다.
CREATE TABLE IF NOT EXISTS freight.cargo_categories (
    code text PRIMARY KEY CHECK (code ~ '^[A-Z][A-Z0-9_]*$'),
    name text NOT NULL UNIQUE CHECK (btrim(name) <> ''),
    default_mixing text NOT NULL DEFAULT 'REVIEW' CHECK (default_mixing IN ('ALLOW','DENY','REVIEW')),
    sort_order integer NOT NULL, active boolean NOT NULL DEFAULT true
);
INSERT INTO freight.cargo_categories(code,name,default_mixing,sort_order) VALUES
    ('PRODUCE','상온 농산물','REVIEW',10),('FRESH_PRODUCE','신선 농산물','REVIEW',20),
    ('FROZEN_FOOD','냉동식품','REVIEW',30),('PROCESSED_FOOD','가공식품','REVIEW',40),
    ('HOUSEHOLD','생활용품','REVIEW',50),('LIQUID','액체류','REVIEW',60),
    ('HAZARDOUS','위험물','DENY',70),('OTHER','기타','REVIEW',80)
ON CONFLICT (code) DO NOTHING;
ALTER TABLE freight.cargo_items ADD COLUMN IF NOT EXISTS category_code text REFERENCES freight.cargo_categories;
COMMENT ON TABLE freight.cargo_categories IS '화물 종류 · 등록 화면에서 고르는 종류 하나';
COMMENT ON COLUMN freight.cargo_categories.default_mixing IS 'cargo_compatibility에 쌍이 없을 때의 혼적 판정. 두 화물 중 더 엄격한 값(DENY, REVIEW, ALLOW 순)을 쓴다.';
COMMENT ON COLUMN freight.cargo_categories.active IS 'false면 새 요청에서 고를 수 없다. 이미 쓴 코드는 지우지 않고 숨긴다.';
COMMENT ON COLUMN freight.cargo_items.category_code IS '화물 종류 코드. 비어 있으면 종류를 고르지 않은 화물이며 혼적은 REVIEW로 본다. 자세한 품명은 cargo_category에 둔다.';

-- T. 화물 종류 14개와 혼적 규칙 (Django 0011과 같음)
-- 화물 종류를 이수성 초안의 14개로 바꾸고 혼적 규칙 CARGO-v1을 넣는다(이슈 #32).
ALTER TABLE freight.cargo_categories ADD COLUMN IF NOT EXISTS group_name text CHECK (btrim(group_name) <> '');
COMMENT ON COLUMN freight.cargo_categories.group_name IS '등록 화면에서 종류를 묶어 보여 주는 이름';
INSERT INTO freight.cargo_categories(code,name,group_name,default_mixing,sort_order) VALUES
    ('AMBIENT_FOOD','상온 식품','식품','REVIEW',10),
    ('PRODUCE','상온 농산물','식품','REVIEW',20),
    ('CHILLED_FOOD','냉장 식품','식품','REVIEW',30),
    ('FROZEN_FOOD','냉동식품','식품','REVIEW',40),
    ('SEAFOOD','수산물','식품','REVIEW',50),
    ('GENERAL','생활용품·잡화','공산품','REVIEW',60),
    ('APPLIANCE','가전·전자제품','공산품','REVIEW',70),
    ('FURNITURE','가구·대형 물품','공산품','REVIEW',80),
    ('MACHINERY','기계·금속 부품','산업·자재','REVIEW',90),
    ('BUILDING','건축자재','산업·자재','REVIEW',100),
    ('FEED_FERTILIZER','비료·사료','산업·자재','REVIEW',110),
    ('CHEMICAL','일반 화학제품','주의 화물','REVIEW',120),
    ('HAZARDOUS','위험물','주의 화물','DENY',130),
    ('OTHER','기타','주의 화물','REVIEW',140)
ON CONFLICT (code) DO UPDATE SET (name,group_name,default_mixing,sort_order)
    = (EXCLUDED.name,EXCLUDED.group_name,EXCLUDED.default_mixing,EXCLUDED.sort_order);

-- 0010의 임시 종류 4개. 이미 화물에 쓴 코드는 지울 수 없으므로 새 요청에서만 숨긴다.
UPDATE freight.cargo_categories SET active=false
 WHERE code IN ('FRESH_PRODUCE','PROCESSED_FOOD','HOUSEHOLD','LIQUID');
DELETE FROM freight.cargo_categories c
 WHERE code IN ('FRESH_PRODUCE','PROCESSED_FOOD','HOUSEHOLD','LIQUID')
   AND NOT EXISTS (SELECT FROM freight.cargo_items i WHERE i.category_code=c.code);

-- 같은 종류끼리를 포함한 105쌍. 주석은 판정을 정한 규칙 번호이며 docs/협업/수성_화물종류_혼적규칙_초안.md 3장을 따른다.
INSERT INTO freight.cargo_compatibility(cargo_category_a,cargo_category_b,rule_version,decision) VALUES
    ('AMBIENT_FOOD','AMBIENT_FOOD','CARGO-v1','ALLOW'),
    ('AMBIENT_FOOD','PRODUCE','CARGO-v1','ALLOW'),
    ('AMBIENT_FOOD','CHILLED_FOOD','CARGO-v1','REVIEW'),  -- R4
    ('AMBIENT_FOOD','FROZEN_FOOD','CARGO-v1','DENY'),  -- R3
    ('AMBIENT_FOOD','SEAFOOD','CARGO-v1','REVIEW'),  -- R4,R7
    ('AMBIENT_FOOD','GENERAL','CARGO-v1','ALLOW'),
    ('AMBIENT_FOOD','APPLIANCE','CARGO-v1','ALLOW'),
    ('AMBIENT_FOOD','FURNITURE','CARGO-v1','ALLOW'),
    ('AMBIENT_FOOD','MACHINERY','CARGO-v1','ALLOW'),
    ('AMBIENT_FOOD','BUILDING','CARGO-v1','REVIEW'),  -- R8
    ('AMBIENT_FOOD','FEED_FERTILIZER','CARGO-v1','DENY'),  -- R6
    ('AMBIENT_FOOD','CHEMICAL','CARGO-v1','DENY'),  -- R5
    ('AMBIENT_FOOD','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('AMBIENT_FOOD','OTHER','CARGO-v1','REVIEW'),  -- R2
    ('PRODUCE','PRODUCE','CARGO-v1','ALLOW'),
    ('CHILLED_FOOD','PRODUCE','CARGO-v1','REVIEW'),  -- R4
    ('FROZEN_FOOD','PRODUCE','CARGO-v1','DENY'),  -- R3
    ('PRODUCE','SEAFOOD','CARGO-v1','REVIEW'),  -- R4,R7
    ('GENERAL','PRODUCE','CARGO-v1','ALLOW'),
    ('APPLIANCE','PRODUCE','CARGO-v1','ALLOW'),
    ('FURNITURE','PRODUCE','CARGO-v1','ALLOW'),
    ('MACHINERY','PRODUCE','CARGO-v1','ALLOW'),
    ('BUILDING','PRODUCE','CARGO-v1','REVIEW'),  -- R8
    ('FEED_FERTILIZER','PRODUCE','CARGO-v1','DENY'),  -- R6
    ('CHEMICAL','PRODUCE','CARGO-v1','DENY'),  -- R5
    ('HAZARDOUS','PRODUCE','CARGO-v1','DENY'),  -- R1
    ('OTHER','PRODUCE','CARGO-v1','REVIEW'),  -- R2
    ('CHILLED_FOOD','CHILLED_FOOD','CARGO-v1','ALLOW'),
    ('CHILLED_FOOD','FROZEN_FOOD','CARGO-v1','DENY'),  -- R3
    ('CHILLED_FOOD','SEAFOOD','CARGO-v1','REVIEW'),  -- R7
    ('CHILLED_FOOD','GENERAL','CARGO-v1','REVIEW'),  -- R4
    ('APPLIANCE','CHILLED_FOOD','CARGO-v1','REVIEW'),  -- R4
    ('CHILLED_FOOD','FURNITURE','CARGO-v1','REVIEW'),  -- R4
    ('CHILLED_FOOD','MACHINERY','CARGO-v1','REVIEW'),  -- R4
    ('BUILDING','CHILLED_FOOD','CARGO-v1','REVIEW'),  -- R4,R8
    ('CHILLED_FOOD','FEED_FERTILIZER','CARGO-v1','DENY'),  -- R6
    ('CHEMICAL','CHILLED_FOOD','CARGO-v1','DENY'),  -- R5
    ('CHILLED_FOOD','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('CHILLED_FOOD','OTHER','CARGO-v1','REVIEW'),  -- R2,R4
    ('FROZEN_FOOD','FROZEN_FOOD','CARGO-v1','ALLOW'),
    ('FROZEN_FOOD','SEAFOOD','CARGO-v1','DENY'),  -- R3
    ('FROZEN_FOOD','GENERAL','CARGO-v1','DENY'),  -- R3
    ('APPLIANCE','FROZEN_FOOD','CARGO-v1','DENY'),  -- R3
    ('FROZEN_FOOD','FURNITURE','CARGO-v1','DENY'),  -- R3
    ('FROZEN_FOOD','MACHINERY','CARGO-v1','DENY'),  -- R3
    ('BUILDING','FROZEN_FOOD','CARGO-v1','DENY'),  -- R3
    ('FEED_FERTILIZER','FROZEN_FOOD','CARGO-v1','DENY'),  -- R3,R6
    ('CHEMICAL','FROZEN_FOOD','CARGO-v1','DENY'),  -- R3,R5
    ('FROZEN_FOOD','HAZARDOUS','CARGO-v1','DENY'),  -- R1,R3
    ('FROZEN_FOOD','OTHER','CARGO-v1','DENY'),  -- R3
    ('SEAFOOD','SEAFOOD','CARGO-v1','ALLOW'),
    ('GENERAL','SEAFOOD','CARGO-v1','REVIEW'),  -- R4,R7
    ('APPLIANCE','SEAFOOD','CARGO-v1','REVIEW'),  -- R4,R7
    ('FURNITURE','SEAFOOD','CARGO-v1','REVIEW'),  -- R4,R7
    ('MACHINERY','SEAFOOD','CARGO-v1','REVIEW'),  -- R4,R7
    ('BUILDING','SEAFOOD','CARGO-v1','REVIEW'),  -- R4,R7,R8
    ('FEED_FERTILIZER','SEAFOOD','CARGO-v1','DENY'),  -- R6
    ('CHEMICAL','SEAFOOD','CARGO-v1','DENY'),  -- R5
    ('HAZARDOUS','SEAFOOD','CARGO-v1','DENY'),  -- R1
    ('OTHER','SEAFOOD','CARGO-v1','REVIEW'),  -- R2,R4,R7
    ('GENERAL','GENERAL','CARGO-v1','ALLOW'),
    ('APPLIANCE','GENERAL','CARGO-v1','ALLOW'),
    ('FURNITURE','GENERAL','CARGO-v1','ALLOW'),
    ('GENERAL','MACHINERY','CARGO-v1','ALLOW'),
    ('BUILDING','GENERAL','CARGO-v1','ALLOW'),
    ('FEED_FERTILIZER','GENERAL','CARGO-v1','REVIEW'),  -- R10
    ('CHEMICAL','GENERAL','CARGO-v1','ALLOW'),
    ('GENERAL','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('GENERAL','OTHER','CARGO-v1','REVIEW'),  -- R2
    ('APPLIANCE','APPLIANCE','CARGO-v1','ALLOW'),
    ('APPLIANCE','FURNITURE','CARGO-v1','ALLOW'),
    ('APPLIANCE','MACHINERY','CARGO-v1','REVIEW'),  -- R9
    ('APPLIANCE','BUILDING','CARGO-v1','REVIEW'),  -- R8
    ('APPLIANCE','FEED_FERTILIZER','CARGO-v1','REVIEW'),  -- R10
    ('APPLIANCE','CHEMICAL','CARGO-v1','ALLOW'),
    ('APPLIANCE','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('APPLIANCE','OTHER','CARGO-v1','REVIEW'),  -- R2
    ('FURNITURE','FURNITURE','CARGO-v1','ALLOW'),
    ('FURNITURE','MACHINERY','CARGO-v1','REVIEW'),  -- R9
    ('BUILDING','FURNITURE','CARGO-v1','REVIEW'),  -- R8
    ('FEED_FERTILIZER','FURNITURE','CARGO-v1','REVIEW'),  -- R10
    ('CHEMICAL','FURNITURE','CARGO-v1','REVIEW'),  -- R10
    ('FURNITURE','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('FURNITURE','OTHER','CARGO-v1','REVIEW'),  -- R2
    ('MACHINERY','MACHINERY','CARGO-v1','ALLOW'),
    ('BUILDING','MACHINERY','CARGO-v1','ALLOW'),
    ('FEED_FERTILIZER','MACHINERY','CARGO-v1','ALLOW'),
    ('CHEMICAL','MACHINERY','CARGO-v1','ALLOW'),
    ('HAZARDOUS','MACHINERY','CARGO-v1','DENY'),  -- R1
    ('MACHINERY','OTHER','CARGO-v1','REVIEW'),  -- R2
    ('BUILDING','BUILDING','CARGO-v1','ALLOW'),
    ('BUILDING','FEED_FERTILIZER','CARGO-v1','ALLOW'),
    ('BUILDING','CHEMICAL','CARGO-v1','ALLOW'),
    ('BUILDING','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('BUILDING','OTHER','CARGO-v1','REVIEW'),  -- R2
    ('FEED_FERTILIZER','FEED_FERTILIZER','CARGO-v1','ALLOW'),
    ('CHEMICAL','FEED_FERTILIZER','CARGO-v1','REVIEW'),  -- R10
    ('FEED_FERTILIZER','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('FEED_FERTILIZER','OTHER','CARGO-v1','REVIEW'),  -- R2
    ('CHEMICAL','CHEMICAL','CARGO-v1','ALLOW'),
    ('CHEMICAL','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('CHEMICAL','OTHER','CARGO-v1','REVIEW'),  -- R2
    ('HAZARDOUS','HAZARDOUS','CARGO-v1','DENY'),  -- R1
    ('HAZARDOUS','OTHER','CARGO-v1','DENY'),  -- R1
    ('OTHER','OTHER','CARGO-v1','REVIEW')  -- R2
ON CONFLICT DO NOTHING;

-- P. v0.8 Q5 및 추천 이유 비공개 검토안
-- Q5: 자동 최초 콜 수신 중단과 사용자 반환 범위 (v0.8 검토안).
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

-- Q. 모의 결제. 화주가 결제를 시도할 때마다 한 행을 남기고, 승인되면 정산을 완료한다.
-- 정산액(settlements.amount_krw)은 기사 몫이다. 수수료는 여기에만 저장해 요율이 바뀌어도 당시 금액이 남는다.
CREATE TABLE IF NOT EXISTS freight.payments (
    payment_id text PRIMARY KEY, settlement_id text NOT NULL REFERENCES freight.settlements,
    payment_key text NOT NULL CHECK (btrim(payment_key) <> ''),
    provider text NOT NULL DEFAULT 'MOCK' CHECK (provider IN ('MOCK')),
    method text NOT NULL CHECK (btrim(method) <> ''),
    settlement_krw bigint NOT NULL CHECK (settlement_krw >= 0),
    fee_rate numeric(5,4) NOT NULL CHECK (fee_rate >= 0 AND fee_rate < 1),
    fee_krw bigint NOT NULL, total_krw bigint NOT NULL,
    status text NOT NULL DEFAULT 'REQUESTED' CHECK (status IN ('REQUESTED','APPROVED','DECLINED')),
    transaction_id text, failure_reason text,
    requested_at timestamptz NOT NULL DEFAULT now(), responded_at timestamptz,
    data_mode text NOT NULL CHECK (data_mode IN ('DEMO','REAL')),
    UNIQUE (settlement_id,payment_key), UNIQUE (provider,transaction_id),
    CHECK (fee_krw = round(settlement_krw*fee_rate)), CHECK (total_krw = settlement_krw+fee_krw),
    CHECK ((status='REQUESTED') = (responded_at IS NULL)), CHECK (responded_at >= requested_at),
    CHECK ((status='DECLINED') = (NULLIF(btrim(failure_reason),'') IS NOT NULL)),
    CHECK (status<>'APPROVED' OR transaction_id IS NOT NULL)
);
-- 정산 한 건에 결과를 기다리는 결제나 승인된 결제는 합쳐서 한 건만 있을 수 있다. 거절은 여러 건 남는다.
CREATE UNIQUE INDEX IF NOT EXISTS uq_live_payment ON freight.payments(settlement_id) WHERE status<>'DECLINED';
COMMENT ON TABLE freight.payments IS '모의 결제 시도 · 화주가 정산 한 건을 결제하려고 한 시도 한 번';
COMMENT ON COLUMN freight.payments.payment_key IS '화면이 만든 결제 번호. 같은 번호로 다시 보내면 처음 시도의 결과를 돌려준다.';
COMMENT ON COLUMN freight.payments.method IS '고른 시험 카드의 종류. 카드번호는 저장하지 않는다.';
COMMENT ON COLUMN freight.payments.settlement_krw IS '결제를 접수한 때의 정산액(기사 몫)';
COMMENT ON COLUMN freight.payments.total_krw IS '화주 결제액 = 정산액 + 중개 수수료';

-- 추가 비용 등록·승인과 같은 배차 행을 먼저 잠가 차례로 처리한다.
CREATE OR REPLACE FUNCTION freight.guard_payment() RETURNS trigger
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE s settlements%ROWTYPE; aid text;
BEGIN
    IF TG_OP='DELETE' THEN RAISE EXCEPTION 'PAYMENT_IMMUTABLE 결제 기록은 지울 수 없습니다.'; END IF;
    IF TG_OP='UPDATE' THEN
        IF OLD.status<>'REQUESTED' OR (to_jsonb(NEW)-ARRAY['status','transaction_id','failure_reason','responded_at'])
           IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['status','transaction_id','failure_reason','responded_at']) THEN
            RAISE EXCEPTION 'PAYMENT_IMMUTABLE 끝난 결제나 접수한 내용은 바꿀 수 없습니다.';
        END IF;
        RETURN NEW;
    END IF;
    SELECT assignment_id INTO STRICT aid FROM settlements WHERE settlement_id=NEW.settlement_id;
    PERFORM 1 FROM assignments WHERE assignment_id=aid FOR UPDATE;
    SELECT * INTO STRICT s FROM settlements WHERE settlement_id=NEW.settlement_id FOR UPDATE;
    IF NEW.status<>'REQUESTED' THEN RAISE EXCEPTION 'REQUESTED_REQUIRED 결제는 접수 상태로 등록하세요.'; END IF;
    IF NEW.data_mode<>s.data_mode THEN RAISE EXCEPTION 'DATA_MODE_MISMATCH'; END IF;
    IF NOT EXISTS (SELECT FROM assignments WHERE assignment_id=aid AND completed_at IS NOT NULL) THEN
        RAISE EXCEPTION 'NOT_COMPLETED 하차를 완료한 뒤 결제할 수 있습니다.';
    END IF;
    IF s.status='COMPLETED' THEN RAISE EXCEPTION 'SETTLED 이미 결제와 정산을 마쳤습니다.'; END IF;
    IF EXISTS (SELECT FROM payments WHERE settlement_id=s.settlement_id AND status='REQUESTED') THEN
        RAISE EXCEPTION 'PAYMENT_IN_PROGRESS 앞선 결제의 결과를 확인하고 있습니다.';
    END IF;
    IF EXISTS (SELECT FROM fare_items WHERE assignment_id=aid AND status='PENDING') THEN
        RAISE EXCEPTION 'FARE_ITEM_PENDING 승인 대기 중인 추가 비용을 먼저 처리하세요.';
    END IF;
    IF NEW.settlement_krw<>s.amount_krw THEN RAISE EXCEPTION 'AMOUNT_CHANGED 금액이 바뀌었습니다. 다시 확인해 주세요.'; END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER payment_guard BEFORE INSERT OR UPDATE OR DELETE ON freight.payments
    FOR EACH ROW EXECUTE FUNCTION freight.guard_payment();

CREATE OR REPLACE FUNCTION freight.finish_payment() RETURNS trigger
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
BEGIN
    UPDATE settlements SET status='COMPLETED',settled_at=NEW.responded_at WHERE settlement_id=NEW.settlement_id;
    RETURN NULL;
END $$;
CREATE OR REPLACE TRIGGER payment_finish AFTER UPDATE ON freight.payments FOR EACH ROW
    WHEN (OLD.status='REQUESTED' AND NEW.status='APPROVED') EXECUTE FUNCTION freight.finish_payment();

-- 결제 결과를 기다리는 동안 정산액이 바뀌지 않게 추가 비용과 새 계약 버전을 막는다.
CREATE OR REPLACE FUNCTION freight.block_during_payment() RETURNS trigger
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
BEGIN
    PERFORM 1 FROM assignments WHERE assignment_id=NEW.assignment_id FOR UPDATE;
    IF EXISTS (SELECT FROM payments p JOIN settlements s USING(settlement_id)
                WHERE s.assignment_id=NEW.assignment_id AND p.status='REQUESTED') THEN
        RAISE EXCEPTION 'PAYMENT_IN_PROGRESS 화주가 결제하고 있어 비용을 바꿀 수 없습니다.';
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER fare_item_payment_guard BEFORE INSERT OR UPDATE ON freight.fare_items
    FOR EACH ROW EXECUTE FUNCTION freight.block_during_payment();
CREATE OR REPLACE TRIGGER contract_payment_guard BEFORE INSERT ON freight.contracts
    FOR EACH ROW EXECUTE FUNCTION freight.block_during_payment();

-- 이 기능보다 먼저 하차를 마친 배차에도 정산을 만든다. 금액은 트리거가 채운다.
INSERT INTO freight.settlements(settlement_id,assignment_id,amount_krw,data_mode)
SELECT a.assignment_id||':settlement',a.assignment_id,NULL,r.data_mode
  FROM freight.assignments a JOIN freight.requests r USING(request_id)
  JOIN freight.contracts c ON c.assignment_id=a.assignment_id AND c.status='SIGNED'
 WHERE a.completed_at IS NOT NULL
ON CONFLICT (assignment_id) DO NOTHING;

-- 추천 이력(match_candidates)이 운행 정보를 참조하므로 행을 지우지 않고 지운 시각만 남긴다.
ALTER TABLE freight.driver_availability ADD COLUMN IF NOT EXISTS deleted_at timestamptz;
COMMENT ON COLUMN freight.driver_availability.deleted_at IS '기사가 일정을 지운 시각. 값이 있으면 후보 조회와 수락 검사에서 뺀다.';

-- 차량의 적재함 형태와 톤급 목록, 기사가 등록한 차량(이슈 #32). 배차 판정에는 아직 쓰지 않는다.
-- 목록은 이수성 의견을 반영한 첫 버전이다. 이름, 순서, 사용 여부는 행을 고쳐 바꾼다.
CREATE TABLE IF NOT EXISTS freight.body_types (
    code text PRIMARY KEY CHECK (code ~ '^[A-Z][A-Z0-9_]*$'),
    name text NOT NULL UNIQUE CHECK (btrim(name) <> ''),
    sort_order integer NOT NULL, active boolean NOT NULL DEFAULT true
);
CREATE TABLE IF NOT EXISTS freight.tonnage_classes (
    code text PRIMARY KEY CHECK (code ~ '^[A-Z][A-Z0-9_]*$'),
    name text NOT NULL UNIQUE CHECK (btrim(name) <> ''),
    size_rank integer NOT NULL UNIQUE, active boolean NOT NULL DEFAULT true
);
INSERT INTO freight.body_types(code,name,sort_order) VALUES
    ('CARGO','카고',10),('TARP','호루',20),('BOX','탑차',30),('WING','윙바디',40),('TRAILER','트레일러',50)
ON CONFLICT (code) DO NOTHING;
INSERT INTO freight.tonnage_classes(code,name,size_rank) VALUES
    ('T0_5','0.5톤',10),('T1','1톤',20),('T1_4','1.4톤',30),('T2_5','2.5톤',40),
    ('T3_5','3.5톤',50),('T5','5톤',60),('T11','11톤',70)
ON CONFLICT (code) DO NOTHING;

ALTER TABLE freight.vehicles
    ADD COLUMN IF NOT EXISTS tonnage_class text REFERENCES freight.tonnage_classes,
    DROP CONSTRAINT IF EXISTS vehicles_body_type_fkey;
ALTER TABLE freight.vehicles
    ADD CONSTRAINT vehicles_body_type_fkey FOREIGN KEY (body_type) REFERENCES freight.body_types;

CREATE TABLE IF NOT EXISTS freight.driver_vehicles (
    driver_id text NOT NULL REFERENCES freight.drivers,
    vehicle_id text NOT NULL REFERENCES freight.vehicles,
    registered_at timestamptz NOT NULL DEFAULT now(), active boolean NOT NULL DEFAULT true,
    PRIMARY KEY (driver_id,vehicle_id)
);
CREATE INDEX IF NOT EXISTS ix_driver_vehicles_vehicle ON freight.driver_vehicles(vehicle_id);

-- 차량 등록 API가 생기기 전까지 일정에 쓴 차량을 기사의 차량으로 남긴다.
CREATE OR REPLACE FUNCTION freight.link_driver_vehicle() RETURNS trigger
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
BEGIN
    INSERT INTO driver_vehicles(driver_id,vehicle_id) VALUES (NEW.driver_id,NEW.vehicle_id) ON CONFLICT DO NOTHING;
    RETURN NULL;
END $$;
CREATE OR REPLACE TRIGGER availability_vehicle_link AFTER INSERT OR UPDATE OF driver_id,vehicle_id ON freight.driver_availability
    FOR EACH ROW EXECUTE FUNCTION freight.link_driver_vehicle();
INSERT INTO freight.driver_vehicles(driver_id,vehicle_id)
SELECT DISTINCT driver_id,vehicle_id FROM freight.driver_availability
ON CONFLICT DO NOTHING;

COMMENT ON TABLE freight.body_types IS '적재함 형태 · 차량 등록 화면에서 고르는 형태 하나. 냉장·냉동은 형태가 아니다.';
COMMENT ON TABLE freight.tonnage_classes IS '톤급 · 차량 등록 화면에서 고르는 톤급 하나. 적재 가능 무게는 vehicles.capacity_kg로 판단한다.';
COMMENT ON TABLE freight.driver_vehicles IS '기사 차량 · 기사가 등록한 차량 한 대. 한 기사가 여러 대를 가질 수 있다.';
COMMENT ON COLUMN freight.body_types.active IS 'false면 새로 고를 수 없다. 이미 쓴 코드는 지우지 않고 숨긴다.';
COMMENT ON COLUMN freight.tonnage_classes.size_rank IS '작은 차부터 매긴 순서';
COMMENT ON COLUMN freight.tonnage_classes.active IS 'false면 새로 고를 수 없다. 이미 쓴 코드는 지우지 않고 숨긴다.';
COMMENT ON COLUMN freight.vehicles.body_type IS '적재함 형태 코드. 비어 있으면 등록하지 않은 차량이다.';
COMMENT ON COLUMN freight.vehicles.tonnage_class IS '톤급 코드. 비어 있으면 등록하지 않은 차량이다.';
COMMENT ON COLUMN freight.driver_vehicles.registered_at IS '연결한 시각. 이 표가 생기기 전의 차량은 이관한 시각이다.';
COMMENT ON COLUMN freight.driver_vehicles.active IS 'false면 기사가 목록에서 뺀 차량이다.';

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

-- 계약서에 복사하는 조건을 수락할 때 본 내용과 맞춘다. 이미 만든 계약서는 바뀌지 않는다.
-- 1) 적재함 형태와 톤급은 코드가 아니라 그때의 이름으로 적는다. 화물 종류 이름도 품명과 함께 적는다.
-- 2) 혼적으로 더한 화물의 상차·하차 시각은 기사가 제안에서 확인한 예정 시각을 쓴다. 나머지는 처음과 같다.
CREATE OR REPLACE FUNCTION freight.contract_terms(p_assignment_id text) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=freight,pg_catalog AS $$
    SELECT jsonb_build_object(
        'request_id',r.request_id,'request_revision',r.revision,
        'shipper',jsonb_build_object('name',s.display_name,'contact_name',s.contact_name,'phone',s.contact_phone),
        'loading_requester',jsonb_build_object('name',COALESCE(r.loading_requester_name,s.display_name),
            'phone',CASE WHEN r.loading_requester_name IS NULL THEN s.contact_phone ELSE r.loading_requester_phone END),
        'driver',jsonb_build_object('name',d.display_name,'phone',d.contact_phone),
        'vehicle',jsonb_build_object('plate_no',v.plate_no,'vehicle_type',v.vehicle_type,'body_type',bt.name,'tonnage_class',tc.name,'capacity_kg',v.capacity_kg),
        'cargo',(SELECT jsonb_agg(jsonb_build_object('category',i.cargo_category,'category_name',k.name,'quantity',i.quantity,'weight_kg',i.weight_kg,
                    'volume_m3',i.volume_m3,'length_m',i.length_m,'width_m',i.width_m,'height_m',i.height_m) ORDER BY i.cargo_item_id)
                 FROM cargo_items i LEFT JOIN cargo_categories k ON k.code=i.category_code
                 WHERE i.request_id=r.request_id AND i.revision=r.revision),
        'origin',jsonb_build_object('name',oh.name,'address',oh.address),
        'destination',jsonb_build_object('name',dh.name,'address',dh.address),
        'pickup_at',CASE WHEN o.match_mode='ADD_ON' THEN b.reserved_from ELSE r.selected_pickup_at END,'pickup_latest_at',r.latest_at,
        'expected_dropoff_at',CASE WHEN o.match_mode='ADD_ON' THEN b.reserved_to
            ELSE r.selected_pickup_at+make_interval(mins=>r.load_min+r.drive_min+r.unload_min) END,
        'delivery_deadline_at',r.delivery_deadline_at,'allow_consolidation',r.allow_consolidation,
        'fare_krw',o.offered_krw,'extra_cost_rule','화주가 승인한 추가 비용만 정산액에 더한다.')
      FROM assignments b JOIN offers o USING(offer_id)
      JOIN request_revisions r ON (r.request_id,r.revision)=(b.request_id,b.request_revision)
      JOIN requests q ON q.request_id=b.request_id JOIN shippers s ON s.shipper_id=q.shipper_id
      JOIN drivers d ON d.driver_id=b.driver_id JOIN vehicles v ON v.vehicle_id=b.vehicle_id
      JOIN hubs oh ON oh.hub_id=r.origin_hub_id JOIN hubs dh ON dh.hub_id=r.destination_hub_id
      LEFT JOIN body_types bt ON bt.code=v.body_type LEFT JOIN tonnage_classes tc ON tc.code=v.tonnage_class
     WHERE b.assignment_id=p_assignment_id
$$;

-- 거점의 지역과 기사의 선호 지역(이슈 #43). 배차 판정과 점수에는 아직 쓰지 않는다.
-- 코드는 행정안전부 법정동코드(2026-07-01 시행)의 앞 5자리다. 시·군은 시·군 하나, 특별시·광역시는 전체 하나로 둔다.
-- 광주광역시 코드(29000)는 2026-07-01에 폐지되어 전남광주통합특별시의 구 단위 코드를 쓴다.
-- 지금 거점이 있는 지역만 넣었다. 새 지역에 거점이 생기면 행을 더한다.
CREATE TABLE IF NOT EXISTS freight.regions (
    code text PRIMARY KEY CHECK (code ~ '^[0-9]{5}$'),
    name text NOT NULL UNIQUE CHECK (btrim(name) <> ''),
    full_name text NOT NULL UNIQUE CHECK (btrim(full_name) <> ''),
    sort_order integer NOT NULL, active boolean NOT NULL DEFAULT true
);
INSERT INTO freight.regions(code,name,full_name,sort_order) VALUES
    ('11000','서울','서울특별시',10),('41460','용인','경기도 용인시',20),('41590','화성','경기도 화성시',30),
    ('51150','강릉','강원특별자치도 강릉시',40),('30000','대전','대전광역시',50),('44130','천안','충청남도 천안시',60),
    ('12300','광주 북구','전남광주통합특별시 북구',70),('27000','대구','대구광역시',80),('26000','부산','부산광역시',90)
ON CONFLICT (code) DO NOTHING;

ALTER TABLE freight.hubs DROP CONSTRAINT IF EXISTS hubs_region_code_fkey;
ALTER TABLE freight.hubs ADD CONSTRAINT hubs_region_code_fkey FOREIGN KEY (region_code) REFERENCES freight.regions;

-- 이미 있는 거점은 주소의 앞부분으로 채운다. 목록에 없는 지역의 거점은 비워 둔다.
UPDATE freight.hubs h SET region_code=p.code
  FROM (VALUES
    ('11000','^서울(특별시)? '),('41460','^(경기도 )?용인시 '),('41590','^(경기도 )?화성시 '),
    ('51150','^(강원(특별자치)?도 )?강릉시 '),('30000','^대전(광역시)? '),('44130','^((충청남도 )?천안시|천안) '),
    ('12300','^(광주(광역시)?|전남광주통합특별시) 북구 '),('27000','^대구(광역시)? '),('26000','^부산(광역시)? ')
  ) p(code,pattern)
 WHERE h.region_code IS NULL AND h.address ~ p.pattern;

CREATE TABLE IF NOT EXISTS freight.driver_preferred_regions (
    driver_id text NOT NULL REFERENCES freight.drivers,
    region_code text NOT NULL REFERENCES freight.regions,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (driver_id,region_code)
);
CREATE INDEX IF NOT EXISTS ix_driver_preferred_regions_region ON freight.driver_preferred_regions(region_code);

COMMENT ON TABLE freight.regions IS '지역 · 기사가 선호 지역으로 고르는 시·군 또는 광역시 하나.';
COMMENT ON TABLE freight.driver_preferred_regions IS '기사 선호 지역 · 기사가 고른 지역 하나. 행이 없으면 선호를 설정하지 않은 기사다.';
COMMENT ON COLUMN freight.regions.code IS '행정안전부 법정동코드의 앞 5자리';
COMMENT ON COLUMN freight.regions.name IS '화면에 보여 줄 짧은 이름';
COMMENT ON COLUMN freight.regions.active IS 'false면 새로 고를 수 없다. 이미 쓴 코드는 지우지 않고 숨긴다.';
COMMENT ON COLUMN freight.hubs.region_code IS '거점이 있는 지역. 비어 있으면 아직 지역을 정하지 않은 거점이다.';

-- 기사의 위치 제공 동의(운송 지도). 동의와 철회를 한 행에 남기고, 다시 동의하면 새 행을 만든다.
CREATE TABLE IF NOT EXISTS freight.location_consents (
    consent_id text PRIMARY KEY,
    driver_id text NOT NULL REFERENCES freight.drivers,
    policy_version text NOT NULL CHECK (btrim(policy_version) <> ''),
    agreed_at timestamptz NOT NULL DEFAULT now(),
    withdrawn_at timestamptz CHECK (withdrawn_at >= agreed_at)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_active_location_consent ON freight.location_consents(driver_id) WHERE withdrawn_at IS NULL;

COMMENT ON TABLE freight.location_consents IS '위치 제공 동의 · 기사가 운송 중 현재 위치를 화주에게 보여 주는 데 동의한 기록 하나.';
COMMENT ON COLUMN freight.location_consents.policy_version IS '기사가 읽은 동의 문구의 버전. 문구가 바뀌면 다시 동의를 받는다.';
COMMENT ON COLUMN freight.location_consents.withdrawn_at IS '동의를 거둔 시각. 비어 있으면 동의 중이다.';

-- 인수 번호 확인(이슈 #72). 받는 사람, 하차지 도착 시각, 인수 번호, 화주 승인, 확인 기록, 모의 메시지를 저장한다.

-- 받는 사람. 배차된 뒤에도 화주가 고칠 수 있게 요청 차수가 아니라 요청에 둔다. 예전 요청은 비어 있다.
ALTER TABLE freight.requests ADD COLUMN IF NOT EXISTS receiver_name text;
ALTER TABLE freight.requests ADD COLUMN IF NOT EXISTS receiver_phone text;
ALTER TABLE freight.requests DROP CONSTRAINT IF EXISTS requests_receiver_check;
ALTER TABLE freight.requests ADD CONSTRAINT requests_receiver_check CHECK (
    (receiver_name IS NULL)=(receiver_phone IS NULL) AND btrim(receiver_name)<>'' AND btrim(receiver_phone)<>'');

-- 새 운송 상태를 만들지 않고 시각만 남긴다.
ALTER TABLE freight.assignments ADD COLUMN IF NOT EXISTS arrived_at timestamptz;
ALTER TABLE freight.assignments DROP CONSTRAINT IF EXISTS assignments_arrived_check;
ALTER TABLE freight.assignments ADD CONSTRAINT assignments_arrived_check
    CHECK (arrived_at>=assigned_at AND (completed_at IS NULL OR completed_at>=arrived_at));

CREATE TABLE IF NOT EXISTS freight.delivery_codes (
    code_id text PRIMARY KEY, assignment_id text NOT NULL REFERENCES freight.assignments,
    code_hash text NOT NULL CHECK (length(code_hash)>=32),
    sent_to_phone text NOT NULL,
    issued_at timestamptz NOT NULL DEFAULT clock_timestamp(), expires_at timestamptz NOT NULL,
    failed_count integer NOT NULL DEFAULT 0 CHECK (failed_count BETWEEN 0 AND 5),
    voided_at timestamptz,
    UNIQUE (code_id,assignment_id), CHECK (expires_at>issued_at), CHECK (voided_at>=issued_at)
);
-- 배차 한 건에 쓸 수 있는 번호는 하나다. 다시 보내면 이전 번호는 무효가 된다.
CREATE UNIQUE INDEX IF NOT EXISTS uq_live_delivery_code ON freight.delivery_codes(assignment_id) WHERE voided_at IS NULL;

CREATE TABLE IF NOT EXISTS freight.delivery_approvals (
    approval_id text PRIMARY KEY, assignment_id text NOT NULL REFERENCES freight.assignments,
    reason text NOT NULL CHECK (btrim(reason)<>''),
    status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','APPROVED','REJECTED')),
    requested_at timestamptz NOT NULL DEFAULT clock_timestamp(), decided_at timestamptz, reject_reason text,
    UNIQUE (approval_id,assignment_id),
    CHECK ((status='PENDING')=(decided_at IS NULL)), CHECK (decided_at>=requested_at),
    CHECK ((status='REJECTED')=(NULLIF(btrim(reject_reason),'') IS NOT NULL))
);
-- 반려되면 다시 요청할 수 있다. 대기나 승인은 합쳐서 한 건만 둔다.
CREATE UNIQUE INDEX IF NOT EXISTS uq_live_delivery_approval ON freight.delivery_approvals(assignment_id)
    WHERE status<>'REJECTED';

CREATE TABLE IF NOT EXISTS freight.delivery_confirmations (
    assignment_id text PRIMARY KEY REFERENCES freight.assignments,
    method text NOT NULL CHECK (method IN ('CODE','SHIPPER')), code_id text, approval_id text,
    confirmed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (code_id,assignment_id) REFERENCES freight.delivery_codes(code_id,assignment_id),
    FOREIGN KEY (approval_id,assignment_id) REFERENCES freight.delivery_approvals(approval_id,assignment_id),
    CHECK ((method='CODE')=(code_id IS NOT NULL)), CHECK ((method='SHIPPER')=(approval_id IS NOT NULL))
);

-- "받는 사람 휴대폰" 시연 화면에 보여 줄 메시지. 번호가 그대로 들어가므로 외래 키로 시연 요청에만 저장한다.
CREATE TABLE IF NOT EXISTS freight.demo_messages (
    message_id text PRIMARY KEY, request_id text NOT NULL,
    data_mode text NOT NULL DEFAULT 'DEMO' CHECK (data_mode='DEMO'),
    to_phone text NOT NULL CHECK (btrim(to_phone)<>''), body text NOT NULL CHECK (btrim(body)<>''),
    sent_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (request_id,data_mode) REFERENCES freight.requests(request_id,data_mode)
);
CREATE INDEX IF NOT EXISTS ix_demo_messages_request ON freight.demo_messages(request_id,sent_at);

-- 번호 발급, 승인 요청, 확인, 연락처 변경이 겹치지 않게 모두 요청 행을 먼저 잠근다. 상태 변경 API와 같은 순서다.
CREATE OR REPLACE FUNCTION freight.lock_delivery(p_assignment_id text) RETURNS freight.requests
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE q requests%ROWTYPE;
BEGIN
    SELECT r.* INTO STRICT q FROM requests r JOIN assignments a USING(request_id)
     WHERE a.assignment_id=p_assignment_id FOR UPDATE OF r;
    IF EXISTS (SELECT FROM delivery_confirmations WHERE assignment_id=p_assignment_id) THEN
        RAISE EXCEPTION 'ALREADY_CONFIRMED 이미 인수를 확인한 배차입니다.' USING ERRCODE='23514';
    END IF;
    IF q.status<>'IN_TRANSIT' OR NOT EXISTS (
        SELECT FROM assignments WHERE assignment_id=p_assignment_id AND arrived_at IS NOT NULL) THEN
        RAISE EXCEPTION 'NOT_ARRIVED 운송 중인 기사가 하차지에 도착한 뒤에 할 수 있습니다.' USING ERRCODE='23514';
    END IF;
    RETURN q;
END $$;

CREATE OR REPLACE FUNCTION freight.guard_delivery_code() RETURNS trigger
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE q requests%ROWTYPE;
BEGIN
    IF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'CODE_IMMUTABLE 인수 번호 기록은 지울 수 없습니다.' USING ERRCODE='23514';
    END IF;
    IF TG_OP='UPDATE' THEN
        IF (to_jsonb(NEW)-ARRAY['failed_count','voided_at']) IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['failed_count','voided_at'])
           OR NEW.failed_count<OLD.failed_count
           OR (OLD.voided_at IS NOT NULL AND NEW.voided_at IS DISTINCT FROM OLD.voided_at) THEN
            RAISE EXCEPTION 'CODE_IMMUTABLE 틀린 횟수를 늘리거나 무효로만 바꿀 수 있습니다.' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    q := lock_delivery(NEW.assignment_id);
    IF q.receiver_phone IS NULL THEN
        RAISE EXCEPTION 'NO_RECEIVER 받는 사람의 연락처가 없습니다.' USING ERRCODE='23514';
    END IF;
    -- 번호는 화주가 적은 연락처로만 보낸다.
    NEW.sent_to_phone := q.receiver_phone;
    UPDATE delivery_codes SET voided_at=clock_timestamp() WHERE assignment_id=NEW.assignment_id AND voided_at IS NULL;
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER delivery_code_guard BEFORE INSERT OR UPDATE OR DELETE ON freight.delivery_codes
    FOR EACH ROW EXECUTE FUNCTION freight.guard_delivery_code();

CREATE OR REPLACE FUNCTION freight.guard_delivery_approval() RETURNS trigger
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        IF NEW.status<>'PENDING' THEN
            RAISE EXCEPTION 'PENDING_REQUIRED 승인 요청은 대기 상태로 등록하세요.' USING ERRCODE='23514';
        END IF;
        PERFORM lock_delivery(NEW.assignment_id);
        RETURN NEW;
    END IF;
    IF TG_OP='DELETE' OR OLD.status<>'PENDING'
       OR (to_jsonb(NEW)-ARRAY['status','decided_at','reject_reason'])
          IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['status','decided_at','reject_reason']) THEN
        RAISE EXCEPTION 'APPROVAL_IMMUTABLE 처리한 승인 요청이나 요청 내용은 바꿀 수 없습니다.' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER delivery_approval_guard BEFORE INSERT OR UPDATE OR DELETE ON freight.delivery_approvals
    FOR EACH ROW EXECUTE FUNCTION freight.guard_delivery_approval();

-- 번호가 맞는지는 서버가 비교한다. DB는 쓸 수 있는 번호인지, 화주가 승인했는지를 확인한다.
CREATE OR REPLACE FUNCTION freight.guard_delivery_confirmation() RETURNS trigger
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE c delivery_codes%ROWTYPE;
BEGIN
    IF TG_OP<>'INSERT' THEN
        RAISE EXCEPTION 'CONFIRMATION_IMMUTABLE 인수 확인 기록은 바꾸거나 지울 수 없습니다.' USING ERRCODE='23514';
    END IF;
    PERFORM lock_delivery(NEW.assignment_id);
    IF NEW.method='CODE' THEN
        SELECT * INTO c FROM delivery_codes WHERE code_id=NEW.code_id FOR UPDATE;
        IF c.voided_at IS NOT NULL THEN
            RAISE EXCEPTION 'CODE_VOIDED 새 번호를 보내 무효가 된 번호입니다.' USING ERRCODE='23514';
        ELSIF c.failed_count>=5 THEN
            RAISE EXCEPTION 'CODE_LOCKED 5번 틀려 잠긴 번호입니다.' USING ERRCODE='23514';
        ELSIF c.expires_at<=clock_timestamp() THEN
            RAISE EXCEPTION 'CODE_EXPIRED 유효 시간이 지난 번호입니다.' USING ERRCODE='23514';
        END IF;
    ELSIF NOT EXISTS (SELECT FROM delivery_approvals WHERE approval_id=NEW.approval_id AND status='APPROVED') THEN
        RAISE EXCEPTION 'NOT_APPROVED 화주가 승인한 뒤에 완료할 수 있습니다.' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER delivery_confirmation_guard BEFORE INSERT OR UPDATE OR DELETE ON freight.delivery_confirmations
    FOR EACH ROW EXECUTE FUNCTION freight.guard_delivery_confirmation();

-- 연락처를 고치면 이전 연락처로 보낸 번호를 쓸 수 없게 한다. 인수를 확인한 뒤에는 고칠 수 없다.
CREATE OR REPLACE FUNCTION freight.change_receiver() RETURNS trigger
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
BEGIN
    IF EXISTS (SELECT FROM delivery_confirmations JOIN assignments USING(assignment_id) WHERE request_id=NEW.request_id) THEN
        RAISE EXCEPTION 'ALREADY_CONFIRMED 인수를 확인한 뒤에는 받는 사람을 바꿀 수 없습니다.' USING ERRCODE='23514';
    END IF;
    UPDATE delivery_codes c SET voided_at=clock_timestamp() FROM assignments a
     WHERE a.assignment_id=c.assignment_id AND a.request_id=NEW.request_id AND c.voided_at IS NULL;
    RETURN NULL;
END $$;
CREATE OR REPLACE TRIGGER receiver_change AFTER UPDATE OF receiver_name,receiver_phone ON freight.requests FOR EACH ROW
    WHEN ((OLD.receiver_name,OLD.receiver_phone) IS DISTINCT FROM (NEW.receiver_name,NEW.receiver_phone))
    EXECUTE FUNCTION freight.change_receiver();

COMMENT ON TABLE freight.delivery_codes IS '인수 번호 · 받는 사람에게 보낸 번호 하나. 다시 보내면 새 행을 만든다.';
COMMENT ON TABLE freight.delivery_approvals IS '하차 승인 요청 · 번호를 받을 수 없을 때 기사가 화주에게 보낸 요청 한 건';
COMMENT ON TABLE freight.delivery_confirmations IS '인수 확인 · 배차 한 건의 인수를 확인한 기록. 혼적은 화물마다 따로 남는다.';
COMMENT ON TABLE freight.demo_messages IS '모의 메시지 · 시연에서 받는 사람에게 보낸 메시지 한 건. 실제 문자는 보내지 않는다.';
COMMENT ON COLUMN freight.requests.receiver_phone IS '받는 사람의 휴대폰 번호. 화주만 고친다. 비어 있으면 화주 승인으로 끝낸다.';
COMMENT ON COLUMN freight.assignments.arrived_at IS '기사가 하차지 도착을 누른 시각. 이때부터 인수 번호를 보낼 수 있다.';
COMMENT ON COLUMN freight.delivery_codes.code_hash IS '암호화한 번호. 원래 번호는 저장하지 않는다.';
COMMENT ON COLUMN freight.delivery_codes.sent_to_phone IS '번호를 보낸 연락처. DB가 요청의 연락처로 채운다.';
COMMENT ON COLUMN freight.delivery_codes.failed_count IS '틀린 횟수. 5가 되면 쓸 수 없다.';

-- #32 · 0016의 route_check보다 먼저 실행한다. 품목과 버전을 검증하고
-- 실제 겹침 구간의 전 품목 쌍 판정은 기존 confirm_route()에서 한 번만 수행한다.
CREATE OR REPLACE FUNCTION freight.check_add_on_codes() RETURNS trigger
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE
    ver text;
    codes text[];
    legacy_boxes boolean;
    active_count integer;
BEGIN
    SELECT rc.rule_version INTO ver
      FROM assignments a JOIN offers f USING(offer_id)
      JOIN route_candidates rc ON rc.route_candidate_id=f.route_candidate_id
     WHERE a.trip_id=NEW.trip_id AND a.joined_revision=NEW.route_revision
     FOR SHARE OF rc;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'STALE_ROUTE 추가 배차를 확인하세요.';
    END IF;

    -- 조회된 주문의 품목은 guard_order_data가 수정·삭제를 금지한다.
    -- LEFT JOIN으로 품목이 없는 주문도 누락으로 잡는다.
    SELECT array_agg(DISTINCT i.category_code),
           bool_and(i.category_code IS NULL AND i.cargo_category IS NOT DISTINCT FROM 'BOX')
      INTO codes,legacy_boxes
      FROM trip_orders o JOIN assignments a USING(assignment_id)
      LEFT JOIN cargo_items i ON (i.request_id,i.revision)=(o.request_id,o.request_revision)
     WHERE o.trip_id=NEW.trip_id AND a.joined_revision<=NEW.route_revision;

    -- 수동 SQL 시연의 기존 BOX 전용 자료에만 품명 규칙을 보존한다.
    IF ver='EX-v1' AND legacy_boxes AND EXISTS (
        SELECT FROM trips WHERE trip_id=NEW.trip_id AND data_mode='DEMO'
    ) THEN RETURN NEW; END IF;

    IF ver IS DISTINCT FROM 'CARGO-v1' OR codes IS NULL OR array_position(codes,NULL) IS NOT NULL
       OR NOT codes <@ ARRAY['AMBIENT_FOOD','PRODUCE','CHILLED_FOOD','FROZEN_FOOD','SEAFOOD',
                             'GENERAL','APPLIANCE','FURNITURE','MACHINERY','BUILDING',
                             'FEED_FERTILIZER','CHEMICAL','HAZARDOUS','OTHER'] THEN
        RAISE EXCEPTION 'REVIEW_REQUIRED 화물 종류 코드와 규칙 버전을 확인하세요.';
    END IF;
    IF 'HAZARDOUS'=ANY(codes) THEN
        RAISE EXCEPTION 'CARGO_INCOMPATIBLE 위험물은 독차로 운송합니다.';
    END IF;

    -- 승인까지 필요한 분류와 규칙만 공유 잠금으로 보호한다. 같은 조합의 수락끼리는 병행 가능하다.
    PERFORM 1 FROM cargo_categories WHERE code=ANY(codes) AND active ORDER BY code FOR SHARE;
    GET DIAGNOSTICS active_count = ROW_COUNT;
    IF active_count<>cardinality(codes) THEN
        RAISE EXCEPTION 'REVIEW_REQUIRED 사용 중인 화물 종류인지 확인하세요.';
    END IF;
    PERFORM 1 FROM cargo_compatibility
     WHERE rule_version=ver AND cargo_category_a=ANY(codes) AND cargo_category_b=ANY(codes)
     ORDER BY cargo_category_a,cargo_category_b FOR SHARE;
    RETURN NEW;
END $$;

CREATE OR REPLACE TRIGGER cargo_route_check BEFORE UPDATE ON freight.route_revisions
    FOR EACH ROW WHEN (NEW.confirmed AND NOT OLD.confirmed AND NEW.route_revision>1)
    EXECUTE FUNCTION freight.check_add_on_codes();

-- 화주가 입력한 상차지·하차지의 주소와 좌표를 요청 차수에 저장한다. 매칭은 지금처럼 거점으로 한다.
-- 거점을 바로 고른 요청과 예전 요청은 비어 있다. 상차지와 하차지 중 한쪽만 있어도 된다.
-- 자동 계산 컬럼(geography)은 두지 않는다. begin_pickup_change()가 행 전체를 복사해 새 차수를 만들 때 오류가 난다.
-- 공간 조회에서는 ST_SetSRID(ST_MakePoint(경도,위도),4326)::geography로 바꿔 쓴다.
ALTER TABLE freight.request_revisions
    ADD COLUMN IF NOT EXISTS origin_address text,
    ADD COLUMN IF NOT EXISTS origin_lat numeric(9,6),
    ADD COLUMN IF NOT EXISTS origin_lon numeric(9,6),
    ADD COLUMN IF NOT EXISTS destination_address text,
    ADD COLUMN IF NOT EXISTS destination_lat numeric(9,6),
    ADD COLUMN IF NOT EXISTS destination_lon numeric(9,6);

-- 주소, 위도, 경도는 함께 입력하거나 함께 비운다.
ALTER TABLE freight.request_revisions DROP CONSTRAINT IF EXISTS request_origin_address_check;
ALTER TABLE freight.request_revisions ADD CONSTRAINT request_origin_address_check CHECK (
    num_nonnulls(origin_address,origin_lat,origin_lon) IN (0,3) AND btrim(origin_address)<>''
    AND origin_lat BETWEEN -90 AND 90 AND origin_lon BETWEEN -180 AND 180);
ALTER TABLE freight.request_revisions DROP CONSTRAINT IF EXISTS request_destination_address_check;
ALTER TABLE freight.request_revisions ADD CONSTRAINT request_destination_address_check CHECK (
    num_nonnulls(destination_address,destination_lat,destination_lon) IN (0,3) AND btrim(destination_address)<>''
    AND destination_lat BETWEEN -90 AND 90 AND destination_lon BETWEEN -180 AND 180);

COMMENT ON COLUMN freight.request_revisions.origin_address IS '화주가 입력한 상차지 주소. 비어 있으면 상차 거점의 주소를 쓴다.';
COMMENT ON COLUMN freight.request_revisions.origin_lat IS '상차지 주소의 위도(WGS84)';
COMMENT ON COLUMN freight.request_revisions.origin_lon IS '상차지 주소의 경도(WGS84)';
COMMENT ON COLUMN freight.request_revisions.destination_address IS '화주가 입력한 하차지 주소. 비어 있으면 하차 거점의 주소를 쓴다.';
COMMENT ON COLUMN freight.request_revisions.destination_lat IS '하차지 주소의 위도(WGS84)';
COMMENT ON COLUMN freight.request_revisions.destination_lon IS '하차지 주소의 경도(WGS84)';

-- 인수 확인 없이는 하차 완료를 저장하지 않는다(이슈 #72). 서버의 인수 번호 API와 함께 병합한다.
-- 결제는 하차를 완료한 배차만 받으므로(guard_payment) 함께 막힌다. 이미 완료된 예전 배차는 그대로 둔다.
CREATE OR REPLACE FUNCTION freight.require_receipt() RETURNS trigger
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE aid text;
BEGIN
    IF TG_TABLE_NAME='requests' THEN
        SELECT assignment_id INTO aid FROM assignments WHERE request_id=NEW.request_id;
    ELSE
        aid := NEW.assignment_id;
    END IF;
    IF NOT EXISTS (SELECT FROM delivery_confirmations WHERE assignment_id=aid) THEN
        RAISE EXCEPTION 'RECEIPT_REQUIRED 받는 사람의 인수 번호를 확인해야 하차를 완료할 수 있습니다.';
    END IF;
    RETURN NEW;
END $$;

-- 하차 완료가 남는 세 곳을 모두 막는다. 어느 하나만 막으면 나머지를 직접 고쳐 완료한 것처럼 보일 수 있다.
CREATE OR REPLACE TRIGGER receipt_check BEFORE UPDATE OF status ON freight.requests FOR EACH ROW
    WHEN (NEW.status='COMPLETED' AND OLD.status<>'COMPLETED') EXECUTE FUNCTION freight.require_receipt();
CREATE OR REPLACE TRIGGER receipt_check BEFORE UPDATE OF completed_at ON freight.assignments FOR EACH ROW
    WHEN (NEW.completed_at IS NOT NULL AND OLD.completed_at IS NULL) EXECUTE FUNCTION freight.require_receipt();
CREATE OR REPLACE TRIGGER receipt_check BEFORE INSERT OR UPDATE OF event_type ON freight.transport_events FOR EACH ROW
    WHEN (NEW.event_type='COMPLETED') EXECUTE FUNCTION freight.require_receipt();

-- 선호 지역 점수 score-v1.2(이슈 #43, #72). 상차지와 하차지의 선호를 따로 저장하고 점수가 맞는지 확인한다.
-- 둘 다 선호 10점, 한 곳만 선호 7.5점, 선호 지역 미등록 5점, 둘 다 아님 0점.
-- score-v1.1의 기록과 검사는 바꾸지 않으므로, 모델과 서버가 새 버전을 쓰기 전에 먼저 적용해도 된다.
ALTER TABLE freight.match_candidates ADD COLUMN IF NOT EXISTS prefers_origin boolean;
-- 거리순 대체처럼 점수식 버전이 없는 평가에서도 상차지 선호만 남지 않게 한다. 예전 기록은 상차지가 비어 있어 통과한다.
ALTER TABLE freight.match_candidates DROP CONSTRAINT IF EXISTS match_candidates_origin_preference_check;
ALTER TABLE freight.match_candidates ADD CONSTRAINT match_candidates_origin_preference_check
    CHECK (prefers_origin IS NULL OR prefers_destination IS NOT NULL);
COMMENT ON COLUMN freight.match_candidates.prefers_origin IS '평가 시점의 상차지 지역 선호. score-v1.2부터 저장한다. 선호 지역 미등록과 예전 기록은 NULL.';

CREATE OR REPLACE FUNCTION freight.validate_evaluation(m freight.match_runs, c freight.match_candidates)
RETURNS void LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE
    s jsonb := c.feature_snapshot;
    slack bigint := snapshot_slack_min(s);
    part text;
    score_run boolean := m.policy='SCORE';
BEGIN
    IF NOT c.eligible AND (c.rank IS NOT NULL OR c.model_score IS NOT NULL OR c.grade IS NOT NULL
       OR c.score_parts IS NOT NULL OR cardinality(c.recommend_reasons)<>0
       OR cardinality(c.reason_codes)=0
       OR EXISTS (SELECT FROM unnest(c.reason_codes) code WHERE nullif(btrim(code),'') IS NULL)) THEN
        RAISE EXCEPTION 'REJECTED_CANDIDATE 탈락 사유만 남기고 점수·등급·순위·추천 이유를 비우세요.' USING ERRCODE='23514';
    END IF;

    -- 지역 선호는 기사마다 한 번 등록하므로 상·하차지 중 한쪽만 미설정일 수 없다. 탈락한 후보도 같다.
    IF m.model_version='score-v1.2' AND (c.prefers_origin IS NULL)<>(c.prefers_destination IS NULL) THEN
        RAISE EXCEPTION 'PREFERENCE_PAIR 상차지와 하차지 선호를 함께 저장하거나 함께 비우세요.' USING ERRCODE='23514';
    END IF;

    -- 직접 배차와 별도 혼적 계산은 각각의 입력 규격을 쓴다.
    IF score_run OR (m.match_mode='INITIAL' AND (m.fallback_reason='SCORE_UNAVAILABLE'
                         OR s->>'schema_version'='recommendation.v1')) THEN
        IF (s->>'schema_version'='recommendation.v1' AND s->>'purpose' IN ('PREVIEW','SELECTED')
            AND jsonb_typeof(s->'weight_kg')='number' AND (s->>'weight_kg') ~ '^[1-9][0-9]*$'
            AND jsonb_typeof(s->'capacity_kg')='number' AND (s->>'capacity_kg') ~ '^[1-9][0-9]*$'
            AND jsonb_typeof(s->'by_availability')='object'
            AND jsonb_typeof(s->'by_availability'->c.availability_id)='array'
            AND c.remaining_min IS NOT NULL
            AND ((slack IS NOT NULL AND slack<=c.remaining_min AND (NOT c.eligible OR slack>=0))
                OR (NOT c.eligible AND 'MISSING_DATA'=ANY(c.reason_codes) AND s->'slack_min'='null'::jsonb))
           ) IS NOT TRUE THEN
            RAISE EXCEPTION 'INVALID_SNAPSHOT 평가 입력과 근무별 사유, 근무 여유 및 점수용 여유를 확인하세요.' USING ERRCODE='23514';
        END IF;
        IF c.eligible AND (cardinality(c.reason_codes)>0 OR s->'by_availability'->c.availability_id<>'[]'::jsonb) THEN
            RAISE EXCEPTION 'ELIGIBLE_REASON 적격인 대표 근무에 탈락 사유가 있습니다.' USING ERRCODE='23514';
        END IF;
        IF c.eligible AND score_run AND c.grade IS NULL THEN
            RAISE EXCEPTION 'GRADE_MISMATCH 적격 SCORE 후보의 등급이 누락됐습니다.' USING ERRCODE='23514';
        END IF;
    END IF;

    IF c.grade IS NOT NULL THEN
        FOREACH part IN ARRAY ARRAY['state','distance','slack','load','preference'] LOOP
            IF jsonb_typeof(c.score_parts->part) IS DISTINCT FROM 'number' OR (c.score_parts->>part)::numeric<0 THEN
                RAISE EXCEPTION 'INVALID_SCORE_PART % 항목에 0 이상의 숫자가 필요합니다.',part USING ERRCODE='23514';
            END IF;
        END LOOP;
        IF m.model_version='score-v1.1' AND (cardinality(c.recommend_reasons)>2 OR
           (c.score_parts->>'preference')::numeric <>
               CASE WHEN c.prefers_destination THEN 10 WHEN NOT c.prefers_destination THEN 0 ELSE 5 END) THEN
            RAISE EXCEPTION 'SCORE_V11 선호값과 선호 점수 또는 추천 이유 개수를 확인하세요.' USING ERRCODE='23514';
        END IF;
        IF m.model_version='score-v1.2' AND (cardinality(c.recommend_reasons)>2 OR
           (c.score_parts->>'preference')::numeric <>
               CASE WHEN c.prefers_origin AND c.prefers_destination THEN 10
                    WHEN c.prefers_origin OR c.prefers_destination THEN 7.5
                    WHEN c.prefers_origin IS NULL THEN 5 ELSE 0 END) THEN
            RAISE EXCEPTION 'SCORE_V12 상·하차지 선호와 선호 점수 또는 추천 이유 개수를 확인하세요.' USING ERRCODE='23514';
        END IF;
    END IF;
END $$;

-- 인수 번호를 보낸 뒤 서버 시계가 뒤로 보정돼도, 무효 시각을 보낸 시각보다 이르게 남기지 않는다.
CREATE OR REPLACE FUNCTION freight.guard_delivery_code() RETURNS trigger
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE q requests%ROWTYPE;
BEGIN
    IF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'CODE_IMMUTABLE 인수 번호 기록은 지울 수 없습니다.' USING ERRCODE='23514';
    END IF;
    IF TG_OP='UPDATE' THEN
        IF (to_jsonb(NEW)-ARRAY['failed_count','voided_at']) IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['failed_count','voided_at'])
           OR NEW.failed_count<OLD.failed_count
           OR (OLD.voided_at IS NOT NULL AND NEW.voided_at IS DISTINCT FROM OLD.voided_at) THEN
            RAISE EXCEPTION 'CODE_IMMUTABLE 틀린 횟수를 늘리거나 무효로만 바꿀 수 있습니다.' USING ERRCODE='23514';
        END IF;
        RETURN NEW;
    END IF;
    q := lock_delivery(NEW.assignment_id);
    IF q.receiver_phone IS NULL THEN
        RAISE EXCEPTION 'NO_RECEIVER 받는 사람의 연락처가 없습니다.' USING ERRCODE='23514';
    END IF;
    -- 번호는 화주가 적은 연락처로만 보낸다.
    NEW.sent_to_phone := q.receiver_phone;
    UPDATE delivery_codes SET voided_at=greatest(clock_timestamp(),issued_at)
     WHERE assignment_id=NEW.assignment_id AND voided_at IS NULL;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION freight.change_receiver() RETURNS trigger
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
BEGIN
    IF EXISTS (SELECT FROM delivery_confirmations JOIN assignments USING(assignment_id) WHERE request_id=NEW.request_id) THEN
        RAISE EXCEPTION 'ALREADY_CONFIRMED 인수를 확인한 뒤에는 받는 사람을 바꿀 수 없습니다.' USING ERRCODE='23514';
    END IF;
    UPDATE delivery_codes c SET voided_at=greatest(clock_timestamp(),c.issued_at) FROM assignments a
     WHERE a.assignment_id=c.assignment_id AND a.request_id=NEW.request_id AND c.voided_at IS NULL;
    RETURN NULL;
END $$;

-- 계약서에 화주가 입력한 주소와 받는 사람을 넣는다(이슈 #72). 이미 만든 계약서는 바뀌지 않는다.
-- 주소를 입력하지 않은 요청은 지금처럼 거점의 이름과 주소를 쓴다. 받는 사람의 연락처는 넣지 않는다.
CREATE OR REPLACE FUNCTION freight.contract_terms(p_assignment_id text) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=freight,pg_catalog AS $$
    SELECT jsonb_build_object(
        'request_id',r.request_id,'request_revision',r.revision,
        'shipper',jsonb_build_object('name',s.display_name,'contact_name',s.contact_name,'phone',s.contact_phone),
        'loading_requester',jsonb_build_object('name',COALESCE(r.loading_requester_name,s.display_name),
            'phone',CASE WHEN r.loading_requester_name IS NULL THEN s.contact_phone ELSE r.loading_requester_phone END),
        'driver',jsonb_build_object('name',d.display_name,'phone',d.contact_phone),
        'vehicle',jsonb_build_object('plate_no',v.plate_no,'vehicle_type',v.vehicle_type,'body_type',bt.name,'tonnage_class',tc.name,'capacity_kg',v.capacity_kg),
        'cargo',(SELECT jsonb_agg(jsonb_build_object('category',i.cargo_category,'category_name',k.name,'quantity',i.quantity,'weight_kg',i.weight_kg,
                    'volume_m3',i.volume_m3,'length_m',i.length_m,'width_m',i.width_m,'height_m',i.height_m) ORDER BY i.cargo_item_id)
                 FROM cargo_items i LEFT JOIN cargo_categories k ON k.code=i.category_code
                 WHERE i.request_id=r.request_id AND i.revision=r.revision),
        'origin',jsonb_build_object('name',COALESCE(r.origin_address,oh.name),'address',COALESCE(r.origin_address,oh.address)),
        'destination',jsonb_build_object('name',COALESCE(r.destination_address,dh.name),'address',COALESCE(r.destination_address,dh.address)),
        'pickup_at',CASE WHEN o.match_mode='ADD_ON' THEN b.reserved_from ELSE r.selected_pickup_at END,'pickup_latest_at',r.latest_at,
        'expected_dropoff_at',CASE WHEN o.match_mode='ADD_ON' THEN b.reserved_to
            ELSE r.selected_pickup_at+make_interval(mins=>r.load_min+r.drive_min+r.unload_min) END,
        'delivery_deadline_at',r.delivery_deadline_at,'allow_consolidation',r.allow_consolidation,
        'fare_krw',o.offered_krw,'extra_cost_rule','화주가 승인한 추가 비용만 정산액에 더한다.',
        'receiver_name',q.receiver_name)
      FROM assignments b JOIN offers o USING(offer_id)
      JOIN request_revisions r ON (r.request_id,r.revision)=(b.request_id,b.request_revision)
      JOIN requests q ON q.request_id=b.request_id JOIN shippers s ON s.shipper_id=q.shipper_id
      JOIN drivers d ON d.driver_id=b.driver_id JOIN vehicles v ON v.vehicle_id=b.vehicle_id
      JOIN hubs oh ON oh.hub_id=r.origin_hub_id JOIN hubs dh ON dh.hub_id=r.destination_hub_id
      LEFT JOIN body_types bt ON bt.code=v.body_type LEFT JOIN tonnage_classes tc ON tc.code=v.tonnage_class
     WHERE b.assignment_id=p_assignment_id
$$;

-- 기사 기다리기(이슈 #72). 켜 두면 맞는 기사가 생겼을 때 서버가 같은 시각으로 다시 찾아 추천 콜을 보낸다.
ALTER TABLE freight.requests ADD COLUMN IF NOT EXISTS wait_for_driver boolean NOT NULL DEFAULT false;
CREATE INDEX IF NOT EXISTS ix_requests_waiting ON freight.requests(request_id) WHERE wait_for_driver AND status='ON_HOLD';
COMMENT ON COLUMN freight.requests.wait_for_driver IS '배차가 보류된 동안 새 기사를 자동으로 다시 찾을지. 화주가 켜고 끈다.';

-- 모의 결제는 시연 자료에만 쓴다. 승인되면 정산이 끝나므로 실제 거래에 남으면 받지 않은 돈이 정산된다.
-- NOT VALID: 이미 저장된 행은 검사하지 않아 이관이 멈추지 않는다. 새 결제와 결과 저장은 모두 검사한다.
ALTER TABLE freight.payments DROP CONSTRAINT IF EXISTS payments_mock_demo_only;
ALTER TABLE freight.payments ADD CONSTRAINT payments_mock_demo_only
    CHECK (provider<>'MOCK' OR data_mode='DEMO') NOT VALID;

COMMIT;
