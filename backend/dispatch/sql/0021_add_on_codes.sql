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
