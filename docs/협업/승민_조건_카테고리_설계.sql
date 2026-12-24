-- 이슈 #32 테이블 설계 초안. 팀 합의 전이며 서비스 DB에 적용하지 않는다.
-- 코드 목록은 예시다. 추가금 금액은 정해지지 않아 넣지 않았다.
-- 기존 테이블에는 비어 있어도 되는 칸만 더하므로 지금 코드는 그대로 동작한다.
BEGIN;
SET LOCAL search_path = freight, public;

-- 1. 차량 형태와 톤급
CREATE TABLE body_types (
    code text PRIMARY KEY CHECK (code ~ '^[A-Z][A-Z0-9_]*$'),
    name text NOT NULL UNIQUE,
    sort_order integer NOT NULL UNIQUE,
    active boolean NOT NULL DEFAULT true
);
CREATE TABLE tonnage_classes (
    code text PRIMARY KEY,
    name text NOT NULL UNIQUE,
    size_rank integer NOT NULL UNIQUE,
    active boolean NOT NULL DEFAULT true
);
COMMENT ON COLUMN tonnage_classes.size_rank IS '작은 차부터 매긴 순서. 거점에 들어갈 수 있는 최대 톤급을 비교할 때 쓴다.';

INSERT INTO body_types(code,name,sort_order) VALUES ('CARGO','카고',1),('BOX','탑차',2),('WING','윙바디',3);
INSERT INTO tonnage_classes(code,name,size_rank) VALUES
    ('T1','1톤',1),('T1_4','1.4톤',2),('T2_5','2.5톤',3),('T3_5','3.5톤',4),('T5','5톤',5),('T11','11톤',6);

ALTER TABLE vehicles
    ADD COLUMN tonnage_class text REFERENCES tonnage_classes,
    ADD CONSTRAINT vehicles_body_type_fkey FOREIGN KEY (body_type) REFERENCES body_types;
ALTER TABLE hubs ADD COLUMN max_tonnage_class text REFERENCES tonnage_classes;

-- 화주가 받을 수 있는 형태. 행이 없으면 상관없음이다.
CREATE TABLE request_body_types (
    request_id text NOT NULL, revision integer NOT NULL,
    body_type text NOT NULL REFERENCES body_types,
    PRIMARY KEY (request_id,revision,body_type),
    FOREIGN KEY (request_id,revision) REFERENCES request_revisions
);

-- 2. 조건 코드
CREATE TABLE conditions (
    code text PRIMARY KEY CHECK (code ~ '^[A-Z][A-Z0-9_]*$'),
    name text NOT NULL UNIQUE,
    provided_by text NOT NULL CHECK (provided_by IN ('VEHICLE','DRIVER')),
    at_stop boolean NOT NULL,
    sort_order integer NOT NULL UNIQUE,
    active boolean NOT NULL DEFAULT true,
    UNIQUE (code,provided_by), UNIQUE (code,at_stop)
);
COMMENT ON COLUMN conditions.provided_by IS '이 조건을 갖춰야 하는 쪽. 없으면 후보에서 빠진다.';
COMMENT ON COLUMN conditions.at_stop IS 'true면 상차지와 하차지에 따로 요구한다. 해당 거점이 갖추면 기사와 차량에 요구하지 않는다.';

INSERT INTO conditions(code,name,provided_by,at_stop,sort_order) VALUES
    ('CHILLED','냉장','VEHICLE',false,1),
    ('FROZEN','냉동','VEHICLE',false,2),
    ('HAZMAT','위험물 운송 자격','DRIVER',false,3),
    ('LIFT','리프트','VEHICLE',true,4),
    ('FORKLIFT','지게차 운전','DRIVER',true,5),
    ('MANUAL','수작업 운반','DRIVER',true,6);

-- 조건별 추가금 기준. 행이 없는 조건은 추가금이 없다.
CREATE TABLE surcharge_rules (
    surcharge_rule_id text PRIMARY KEY,
    rule_version text NOT NULL,
    condition_code text NOT NULL REFERENCES conditions,
    charge_type text NOT NULL CHECK (charge_type IN ('FLAT','PER_UNIT')),
    unit text CHECK (btrim(unit) <> ''),
    amount_krw integer NOT NULL CHECK (amount_krw > 0),
    valid_from date NOT NULL, valid_to date CHECK (valid_to >= valid_from),
    data_mode text NOT NULL CHECK (data_mode IN ('DEMO','REAL')),
    CHECK ((charge_type='PER_UNIT') = (unit IS NOT NULL)),
    UNIQUE (surcharge_rule_id,condition_code),
    EXCLUDE USING gist (rule_version WITH =, condition_code WITH =, data_mode WITH =,
                        daterange(valid_from,valid_to,'[]') WITH &&)
);

-- 요청 차수가 요구하는 조건과 그때 계산한 추가금
CREATE TABLE request_conditions (
    request_id text NOT NULL, revision integer NOT NULL,
    condition_code text NOT NULL,
    stop text NOT NULL CHECK (stop IN ('TRIP','PICKUP','DROPOFF')),
    at_stop boolean GENERATED ALWAYS AS (stop <> 'TRIP') STORED,
    quantity integer CHECK (quantity > 0),
    surcharge_rule_id text, surcharge_krw bigint CHECK (surcharge_krw > 0),
    PRIMARY KEY (request_id,revision,condition_code,stop),
    FOREIGN KEY (request_id,revision) REFERENCES request_revisions,
    FOREIGN KEY (condition_code,at_stop) REFERENCES conditions(code,at_stop),
    FOREIGN KEY (surcharge_rule_id,condition_code) REFERENCES surcharge_rules(surcharge_rule_id,condition_code),
    CHECK ((surcharge_rule_id IS NULL) = (surcharge_krw IS NULL))
);
COMMENT ON COLUMN request_conditions.surcharge_krw IS '등록할 때 계산한 금액. 기준이 바뀌어도 유지한다. request_revisions.fare_krw에 이미 포함된 금액이다.';

-- 차량과 기사가 갖춘 조건. 생성 칸과 외래 키로 대상이 다른 코드를 막는다.
CREATE TABLE vehicle_conditions (
    vehicle_id text NOT NULL REFERENCES vehicles,
    condition_code text NOT NULL,
    provided_by text GENERATED ALWAYS AS ('VEHICLE') STORED,
    PRIMARY KEY (vehicle_id,condition_code),
    FOREIGN KEY (condition_code,provided_by) REFERENCES conditions(code,provided_by)
);
CREATE TABLE driver_conditions (
    driver_id text NOT NULL REFERENCES drivers,
    condition_code text NOT NULL,
    provided_by text GENERATED ALWAYS AS ('DRIVER') STORED,
    status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','VERIFIED','REJECTED')),
    valid_to date,
    PRIMARY KEY (driver_id,condition_code),
    FOREIGN KEY (condition_code,provided_by) REFERENCES conditions(code,provided_by)
);
COMMENT ON COLUMN driver_conditions.status IS 'VERIFIED만 조건을 갖춘 것으로 본다.';
CREATE TABLE hub_conditions (
    hub_id text NOT NULL REFERENCES hubs,
    condition_code text NOT NULL,
    at_stop boolean GENERATED ALWAYS AS (true) STORED,
    PRIMARY KEY (hub_id,condition_code),
    FOREIGN KEY (condition_code,at_stop) REFERENCES conditions(code,at_stop)
);

-- 3. 화물 종류
CREATE TABLE cargo_categories (
    code text PRIMARY KEY CHECK (code ~ '^[A-Z][A-Z0-9_]*$'),
    name text NOT NULL UNIQUE,
    default_condition text REFERENCES conditions,
    default_mixing text NOT NULL DEFAULT 'REVIEW' CHECK (default_mixing IN ('ALLOW','DENY','REVIEW')),
    sort_order integer NOT NULL UNIQUE,
    active boolean NOT NULL DEFAULT true
);
COMMENT ON COLUMN cargo_categories.default_condition IS '이 종류를 고르면 함께 붙는 조건. 냉장, 냉동, 위험물에 쓴다.';
COMMENT ON COLUMN cargo_categories.default_mixing IS 'cargo_compatibility에 쌍이 없을 때의 판정. 두 화물 중 더 엄격한 값을 쓴다.';

INSERT INTO cargo_categories(code,name,default_condition,default_mixing,sort_order) VALUES
    ('PRODUCE','상온 농산물',NULL,'REVIEW',1),
    ('FRESH_PRODUCE','신선 농산물','CHILLED','REVIEW',2),
    ('FROZEN_FOOD','냉동식품','FROZEN','REVIEW',3),
    ('PROCESSED_FOOD','가공식품',NULL,'REVIEW',4),
    ('HOUSEHOLD','생활용품',NULL,'REVIEW',5),
    ('LIQUID','액체류',NULL,'REVIEW',6),
    ('HAZARDOUS','위험물','HAZMAT','DENY',7),
    ('OTHER','기타',NULL,'REVIEW',8);

ALTER TABLE cargo_items ADD COLUMN category_code text REFERENCES cargo_categories;
COMMENT ON COLUMN cargo_items.category_code IS '화물 종류 코드. 비어 있으면 코드표가 생기기 전 자료이며 혼적은 REVIEW로 본다.';

-- 4. 이미 기사를 조회한 차수의 조건은 바꾸지 못한다. 기존 화물 품목과 같은 규칙이다.
CREATE TRIGGER protect_conditions BEFORE INSERT OR UPDATE OR DELETE ON request_conditions
    FOR EACH ROW EXECUTE FUNCTION guard_order_data();
CREATE TRIGGER protect_body_types BEFORE INSERT OR UPDATE OR DELETE ON request_body_types
    FOR EACH ROW EXECUTE FUNCTION guard_order_data();

-- 5. 통과 판정. 결과가 없으면 통과다. SQL의 차종 검사들과 서버가 이 함수 하나를 함께 쓴다.
CREATE FUNCTION unmet_conditions(p_request text, p_revision integer, p_driver text, p_vehicle text)
RETURNS TABLE (reason text, code text) LANGUAGE sql STABLE SET search_path=freight,pg_catalog AS $$
    SELECT 'BODY_TYPE', v.body_type
      FROM vehicles v
     WHERE v.vehicle_id=p_vehicle
       AND EXISTS (SELECT FROM request_body_types b WHERE (b.request_id,b.revision)=(p_request,p_revision))
       AND NOT EXISTS (SELECT FROM request_body_types b
                        WHERE (b.request_id,b.revision)=(p_request,p_revision) AND b.body_type=v.body_type)
    UNION
    SELECT CASE c.provided_by WHEN 'VEHICLE' THEN 'EQUIPMENT' ELSE 'QUALIFICATION' END, c.code
      FROM request_conditions q
      JOIN conditions c ON c.code=q.condition_code
      JOIN request_revisions r ON (r.request_id,r.revision)=(q.request_id,q.revision)
     WHERE (q.request_id,q.revision)=(p_request,p_revision)
       AND NOT EXISTS (SELECT FROM hub_conditions h WHERE h.condition_code=q.condition_code
                        AND h.hub_id=CASE q.stop WHEN 'PICKUP' THEN r.origin_hub_id WHEN 'DROPOFF' THEN r.destination_hub_id END)
       AND NOT EXISTS (SELECT FROM vehicle_conditions z
                        WHERE z.vehicle_id=p_vehicle AND z.condition_code=q.condition_code)
       AND NOT EXISTS (SELECT FROM driver_conditions d
                        WHERE d.driver_id=p_driver AND d.condition_code=q.condition_code AND d.status='VERIFIED'
                          AND (d.valid_to IS NULL OR d.valid_to >= (r.selected_pickup_at AT TIME ZONE 'Asia/Seoul')::date))
    UNION
    SELECT 'HUB_ACCESS', h.hub_id
      FROM request_revisions r
      JOIN hubs h ON h.hub_id IN (r.origin_hub_id,r.destination_hub_id)
      JOIN tonnage_classes m ON m.code=h.max_tonnage_class
      JOIN vehicles v ON v.vehicle_id=p_vehicle
      JOIN tonnage_classes t ON t.code=v.tonnage_class
     WHERE (r.request_id,r.revision)=(p_request,p_revision) AND t.size_rank>m.size_rank
$$;

COMMIT;
