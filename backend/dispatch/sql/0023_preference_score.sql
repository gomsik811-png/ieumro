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
