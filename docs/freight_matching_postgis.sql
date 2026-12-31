-- 이음로 DB v0.5 신규 설치용. 기존 v0.4에는 upgrade_v0_4_to_v0_5.sql을 실행한다.
-- PostgreSQL 19.0 / PostGIS 3.7.0 기준. 자동 배차와 재매칭 함수는 M절, 평가 검증 및 학습 뷰는 N~O절을 참조한다.
-- 화물 등급별 공개 매칭과 경로 기반 혼적 / PostgreSQL / 공통 데이터 명세서 v0.5, 기획서 v0.7
-- 한글 논리 테이블 44개(권장인 인수증 사진과 선택인 추천 노출 포함). 테이블 설명은 K절의 한글 주석에서 확인한다.
-- 빈 freight 스키마를 새로 만드는 초기 설치본이다. 기존 비교용 테이블과 데이터를 변경하지 않는다.
-- PostgreSQL 15 이상 권장. DB에 스키마를 만들 권한과 btree_gist 및 postgis 확장 사용 권한이 필요하다.
-- 예: psql -X -v ON_ERROR_STOP=1 -d 내DB -f freight_matching_postgis.sql
-- 실행 후 SELECT * FROM freight.v_trip_loads; 또는 세션에서 SET search_path = freight, public;
-- 기존 freight 스키마가 있으면 설치를 중단한다.
--
-- 저장 순서 (예시 파일 freight_matching_postgis_demo.sql 참고)
-- 1. 요청과 첫 차수, 품목을 한 트랜잭션에서 저장한다. 변경은 새 차수를 만든다.
-- 2. 자동 추천은 publish()가 조회 결과 저장, send_offers() 호출, initial_publications 기록을 한 번에 처리한다.
--    공개 시각(open_at)은 A등급 0초, B등급 1분, C등급 3분 뒤다. 기사가 없는 등급은 기다리지 않는다.
--    혼적: 후보 조회 → 기사 평가 → 경로 대안 등록 및 선택 → offers에 제안 저장.
-- 3. 최초 자동 배차는 모델의 respond()와 DB respond_initial()로 처리한다. 직접·혼적 배차는 respond_offer()를 쓴다.
--    공개 전 응답은 NOT_OPEN으로 거부한다. 공개 여부는 open_at과 서버 시각으로만 판단한다.
--    respond_offer()를 직접 호출하는 경우 수락과 같은 트랜잭션에 운행·확정 배차·운행별 주문·경로도 저장한다.
--    배차를 저장하면 같은 요청의 나머지 제안이 TAKEN으로 마감되고 계약서 1버전이 만들어진다.
--    offers를 직접 UPDATE해 수락하면 잠금 순서가 어긋나 교착이 생길 수 있다.
--    최초 자동 배차는 recheck()로 최신 일정을 반영한다. 일반 제안 만료 작업은 expire_offers()를 쓴다.
-- 4. 경로 차수 → 방문지 → 작업 → 구간 순으로 넣고 UPDATE route_revisions SET confirmed=true ... 로 확정한다.
--    새 경로는 완료 방문을 포함해 처음부터 보관한다. 같은 운행의 추가 주문은 다음 경로 차수에 귀속한다.
-- 5. 좌표는 WGS84, 중량 kg, 부피 m³, 거리는 km, 시간은 분, 금액은 원. 시각은 시간대 포함.
-- 공간 검색은 L절에서 수행한다. 도로 경로 계산과 교통·비용 추정, 경로 최적화, 알림과 expire_offers() 주기 호출은 애플리케이션이 수행한다.

BEGIN;
CREATE SCHEMA freight;
CREATE EXTENSION IF NOT EXISTS btree_gist WITH SCHEMA public;
SET LOCAL search_path = freight, public, extensions;

-- A. 회원, 차량과 거점
CREATE TABLE shippers (
    shipper_id text PRIMARY KEY,
    display_name text NOT NULL CHECK (btrim(display_name) <> ''),
    contact_name text, contact_phone text, account_id text UNIQUE,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE drivers (
    driver_id text PRIMARY KEY,
    display_name text, contact_phone text, account_id text UNIQUE,
    accepting_calls boolean NOT NULL DEFAULT false,
    approval_status text NOT NULL DEFAULT 'PENDING' CHECK (approval_status IN ('PENDING','APPROVED','SUSPENDED')),
    data_mode text NOT NULL CHECK (data_mode IN ('DEMO','REAL')),
    UNIQUE (driver_id, data_mode)
);
COMMENT ON COLUMN drivers.accepting_calls IS '콜 받기 켜기·끄기. 화면에 쓰는 OFF, READY, RESERVED, DRIVING은 v_driver_status에서 계산한다.';
COMMENT ON COLUMN drivers.account_id IS '서비스 로그인 계정과 연결하는 값. 계정 자체는 서비스의 회원 테이블에서 관리한다.';
CREATE TABLE vehicles (
    vehicle_id text PRIMARY KEY,
    plate_no text UNIQUE, body_type text,
    vehicle_type text NOT NULL CHECK (vehicle_type IN ('DRY','COLD')),
    capacity_kg integer NOT NULL CHECK (capacity_kg > 0),
    capacity_volume_m3 numeric(12,4) CHECK (capacity_volume_m3 > 0),
    cargo_bay_length_m numeric(8,3) CHECK (cargo_bay_length_m > 0),
    cargo_bay_width_m numeric(8,3) CHECK (cargo_bay_width_m > 0),
    cargo_bay_height_m numeric(8,3) CHECK (cargo_bay_height_m > 0)
);
CREATE TABLE sources (
    source_id text PRIMARY KEY,
    title text NOT NULL, snapshot_id text NOT NULL, collected_at timestamptz NOT NULL,
    url text, original_filename text, sha256 text CHECK (sha256 ~ '^[a-fA-F0-9]{64}$')
);
CREATE TABLE hubs (
    hub_id text PRIMARY KEY,
    hub_type text NOT NULL CHECK (hub_type IN ('APC','WAREHOUSE','MARKET')),
    name text NOT NULL, address text NOT NULL, region_code text, area text,
    lat numeric(9,6) CHECK (lat BETWEEN -90 AND 90), lon numeric(9,6) CHECK (lon BETWEEN -180 AND 180),
    coordinate_status text NOT NULL DEFAULT 'MISSING' CHECK (coordinate_status IN ('MISSING','CANDIDATE','VERIFIED')),
    coordinate_source_id text REFERENCES sources,
    access_lat numeric(9,6) CHECK (access_lat BETWEEN -90 AND 90),
    access_lon numeric(9,6) CHECK (access_lon BETWEEN -180 AND 180),
    access_status text NOT NULL DEFAULT 'UNKNOWN' CHECK (access_status IN ('UNKNOWN','VERIFIED','RESTRICTED')),
    items text, law_category text,
    general_area_m2 numeric CHECK (general_area_m2 >= 0), cold_area_m2 numeric CHECK (cold_area_m2 >= 0),
    storage_area_m2 numeric CHECK (storage_area_m2 >= 0), other_law_area_m2 numeric CHECK (other_law_area_m2 >= 0),
    cold_support_status text NOT NULL DEFAULT 'UNKNOWN' CHECK (cold_support_status IN ('UNKNOWN','CONFIRMED','UNAVAILABLE')),
    data_mode text NOT NULL CHECK (data_mode IN ('PUBLIC','DEMO','REAL')),
    CHECK ((lat IS NULL) = (lon IS NULL) AND (lat IS NULL) = (coordinate_status = 'MISSING')),
    CHECK (lat IS NULL OR coordinate_source_id IS NOT NULL),
    CHECK ((access_lat IS NULL) = (access_lon IS NULL)),
    CHECK (access_status <> 'VERIFIED' OR access_lat IS NOT NULL)
);
CREATE TABLE hub_sources (
    hub_source_id text PRIMARY KEY,
    hub_id text NOT NULL REFERENCES hubs, source_id text NOT NULL REFERENCES sources,
    raw_name text NOT NULL, raw_address text NOT NULL, source_row text CHECK (btrim(source_row) <> ''),
    as_of date, UNIQUE (source_id, source_row)
);
CREATE INDEX ix_hubs_region ON hubs(region_code, hub_type);
CREATE INDEX ix_hub_sources_hub ON hub_sources(hub_id);
CREATE TABLE driver_availability (
    availability_id text PRIMARY KEY,
    driver_id text NOT NULL, vehicle_id text NOT NULL REFERENCES vehicles,
    origin_hub_id text NOT NULL REFERENCES hubs, destination_hub_id text NOT NULL REFERENCES hubs,
    available_from timestamptz NOT NULL, available_to timestamptz NOT NULL,
    deadhead_km numeric(10,3) CHECK (deadhead_km >= 0), approach_min integer CHECK (approach_min >= 0),
    prefers_destination boolean,
    location_lat numeric(9,6) CHECK (location_lat BETWEEN -90 AND 90),
    location_lon numeric(9,6) CHECK (location_lon BETWEEN -180 AND 180), location_at timestamptz,
    data_mode text NOT NULL,
    FOREIGN KEY (driver_id, data_mode) REFERENCES drivers(driver_id, data_mode),
    CHECK (available_from < available_to),
    CHECK (num_nonnulls(location_lat,location_lon,location_at) IN (0,3)),
    UNIQUE (availability_id, driver_id, vehicle_id)
);
CREATE INDEX ix_available_lane ON driver_availability(origin_hub_id,destination_hub_id,available_from,available_to);
CREATE INDEX ix_available_driver ON driver_availability(driver_id,available_from);

-- B. 주문 원본과 조건 이력. 순환 참조는 트랜잭션 종료 시 검사한다.
CREATE TABLE requests (
    request_id text PRIMARY KEY, shipper_id text NOT NULL REFERENCES shippers,
    current_revision integer NOT NULL DEFAULT 1 CHECK (current_revision > 0),
    status text NOT NULL DEFAULT 'OPEN' CHECK (status IN
        ('OPEN','OFFERING','ON_HOLD','ASSIGNED','LOADED','IN_TRANSIT','COMPLETED','CANCELLED')),
    data_mode text NOT NULL CHECK (data_mode IN ('DEMO','REAL')),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (request_id, data_mode)
);
CREATE INDEX ix_requests_shipper ON requests(shipper_id,created_at DESC);
CREATE TABLE request_revisions (
    request_id text NOT NULL REFERENCES requests, revision integer NOT NULL CHECK (revision > 0),
    origin_hub_id text NOT NULL REFERENCES hubs, destination_hub_id text NOT NULL REFERENCES hubs,
    required_type text NOT NULL CHECK (required_type IN ('DRY','COLD')),
    weight_kg integer NOT NULL CHECK (weight_kg > 0), volume_m3 numeric(12,4) CHECK (volume_m3 > 0),
    cargo_category text, allow_consolidation boolean NOT NULL DEFAULT false,
    preferred_at timestamptz NOT NULL, latest_at timestamptz NOT NULL,
    selected_pickup_at timestamptz NOT NULL, delivery_deadline_at timestamptz,
    step_min integer NOT NULL DEFAULT 30 CHECK (step_min > 0),
    load_min integer NOT NULL CHECK (load_min >= 0), drive_min integer NOT NULL CHECK (drive_min > 0),
    unload_min integer NOT NULL CHECK (unload_min >= 0), time_source text,
    route_km numeric(10,3) CHECK (route_km > 0), fare_krw bigint CHECK (fare_krw >= 0),
    dispatch_mode text NOT NULL DEFAULT 'AUTO' CHECK (dispatch_mode IN ('AUTO','DIRECT')),
    loading_requester_name text, loading_requester_phone text, payment_due_on date,
    submission_id text, created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (request_id, revision), UNIQUE (request_id, submission_id),
    CHECK (selected_pickup_at BETWEEN preferred_at AND latest_at),
    CHECK (delivery_deadline_at >= selected_pickup_at)
);
ALTER TABLE requests ADD CONSTRAINT fk_current_request FOREIGN KEY (request_id,current_revision)
    REFERENCES request_revisions(request_id,revision) DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX ix_request_lane ON request_revisions(origin_hub_id,destination_hub_id,selected_pickup_at);
CREATE TABLE cargo_categories (
    code text PRIMARY KEY CHECK (code ~ '^[A-Z][A-Z0-9_]*$'),
    name text NOT NULL UNIQUE CHECK (btrim(name) <> ''),
    default_mixing text NOT NULL DEFAULT 'REVIEW' CHECK (default_mixing IN ('ALLOW','DENY','REVIEW')),
    sort_order integer NOT NULL, active boolean NOT NULL DEFAULT true,
    group_name text CHECK (btrim(group_name) <> '')
);
INSERT INTO cargo_categories(code,name,group_name,default_mixing,sort_order) VALUES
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
    ('OTHER','기타','주의 화물','REVIEW',140);
COMMENT ON TABLE cargo_categories IS '화물 종류 · 등록 화면에서 고르는 종류 하나';
COMMENT ON COLUMN cargo_categories.default_mixing IS 'cargo_compatibility에 쌍이 없을 때의 혼적 판정. 두 화물 중 더 엄격한 값(DENY, REVIEW, ALLOW 순)을 쓴다.';
COMMENT ON COLUMN cargo_categories.group_name IS '등록 화면에서 종류를 묶어 보여 주는 이름';
COMMENT ON COLUMN cargo_categories.active IS 'false면 새 요청에서 고를 수 없다. 이미 쓴 코드는 지우지 않고 숨긴다.';
CREATE TABLE cargo_items (
    cargo_item_id text PRIMARY KEY, request_id text NOT NULL, revision integer NOT NULL,
    cargo_category text NOT NULL, quantity integer NOT NULL CHECK (quantity > 0),
    weight_kg integer NOT NULL CHECK (weight_kg > 0),
    volume_m3 numeric(12,4) CHECK (volume_m3 > 0),
    length_m numeric(8,3) CHECK (length_m > 0), width_m numeric(8,3) CHECK (width_m > 0),
    height_m numeric(8,3) CHECK (height_m > 0),
    min_temp_c numeric(5,2), max_temp_c numeric(5,2), mixing_restriction text,
    category_code text REFERENCES cargo_categories,
    CHECK (min_temp_c <= max_temp_c),
    CONSTRAINT cargo_size_complete CHECK (num_nonnulls(length_m,width_m,height_m) IN (0,3)),
    CONSTRAINT cargo_volume_matches_size CHECK (num_nonnulls(length_m,width_m,height_m) < 3
        OR volume_m3 IS NOT DISTINCT FROM ceil(length_m*width_m*height_m*quantity*10000)/10000),
    FOREIGN KEY (request_id,revision) REFERENCES request_revisions
);
COMMENT ON COLUMN cargo_items.weight_kg IS '품목 전체 중량(kg). 수량을 다시 곱하지 않는다.';
COMMENT ON COLUMN cargo_items.category_code IS '화물 종류 코드. 비어 있으면 종류를 고르지 않은 화물이며 혼적은 REVIEW로 본다. 자세한 품명은 cargo_category에 둔다.';
COMMENT ON COLUMN cargo_items.length_m IS '화물 한 개의 길이(m). 너비와 높이도 한 개 기준이다.';
COMMENT ON COLUMN cargo_items.volume_m3 IS '품목 전체 부피(m³). 수량을 다시 곱하지 않는다. 치수가 있으면 소수 넷째 자리에서 올린 계산값과 같아야 한다.';
COMMENT ON COLUMN request_revisions.dispatch_mode IS 'AUTO 자동 추천(등급 순서대로 공개), DIRECT 기사가 콜 목록에서 직접 선택';
COMMENT ON COLUMN request_revisions.loading_requester_name IS '화물적재요청자. 화주와 다를 때만 입력한다.';
COMMENT ON COLUMN request_revisions.allow_consolidation IS '해당 주문의 혼적 동의. 기본값은 미동의로 가정한다.';
CREATE INDEX ix_items_revision ON cargo_items(request_id,revision);

-- C. 운행은 차량과 기사의 예약 단위다. [시작,종료)라서 연이어 출발할 수 있다.
-- 같은 운행의 여러 배차는 시간이 겹쳐도 된다. 다른 운행과의 충돌은 DB가 차단한다.
CREATE TABLE trips (
    trip_id text PRIMARY KEY,
    driver_id text NOT NULL, vehicle_id text NOT NULL REFERENCES vehicles,
    current_route_revision integer NOT NULL DEFAULT 1 CHECK (current_route_revision > 0),
    reserved_from timestamptz NOT NULL, reserved_to timestamptz NOT NULL,
    status text NOT NULL DEFAULT 'PLANNED' CHECK (status IN ('PLANNED','IN_TRANSIT','COMPLETED')),
    data_mode text NOT NULL, FOREIGN KEY (driver_id,data_mode) REFERENCES drivers(driver_id,data_mode),
    CHECK (reserved_from < reserved_to),
    UNIQUE (trip_id,driver_id,vehicle_id),
    EXCLUDE USING gist (driver_id WITH =, tstzrange(reserved_from,reserved_to,'[)') WITH &&),
    EXCLUDE USING gist (vehicle_id WITH =, tstzrange(reserved_from,reserved_to,'[)') WITH &&)
);
CREATE TABLE route_revisions (
    trip_id text NOT NULL REFERENCES trips, route_revision integer NOT NULL CHECK (route_revision > 0),
    created_at timestamptz NOT NULL DEFAULT now(), route_source text NOT NULL,
    route_provider text, route_profile text, calculated_at timestamptz, route_geometry_ref text,
    total_km numeric(10,3) CHECK (total_km >= 0), total_min integer CHECK (total_min >= 0),
    confirmed boolean NOT NULL DEFAULT false,
    PRIMARY KEY (trip_id,route_revision), UNIQUE (trip_id,route_revision,confirmed)
);
ALTER TABLE trips ADD COLUMN require_confirmed boolean GENERATED ALWAYS AS (true) STORED;
ALTER TABLE trips ADD CONSTRAINT fk_current_route FOREIGN KEY (trip_id,current_route_revision,require_confirmed)
    REFERENCES route_revisions(trip_id,route_revision,confirmed) DEFERRABLE INITIALLY DEFERRED;
CREATE TABLE cargo_compatibility (
    cargo_category_a text NOT NULL, cargo_category_b text NOT NULL, rule_version text NOT NULL,
    decision text NOT NULL CHECK (decision IN ('ALLOW','DENY','REVIEW')),
    PRIMARY KEY (cargo_category_a,cargo_category_b,rule_version),
    CHECK (cargo_category_a COLLATE "C" <= cargo_category_b COLLATE "C")
);
COMMENT ON TABLE cargo_compatibility IS '화물별 혼적 규칙. 분류 쌍은 C 정렬 순서로 기록하며 규칙 미확인은 REVIEW로 처리한다.';
-- 같은 종류끼리를 포함한 105쌍. 주석은 판정을 정한 규칙 번호이며 docs/협업/수성_화물종류_혼적규칙_초안.md 3장을 따른다.
INSERT INTO cargo_compatibility(cargo_category_a,cargo_category_b,rule_version,decision) VALUES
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
;

-- D. 추천 실행, 기사별 평가와 복수 경로 대안
CREATE TABLE match_runs (
    run_id text PRIMARY KEY,
    request_id text NOT NULL, revision integer NOT NULL,
    pickup_at timestamptz NOT NULL, evaluated_at timestamptz NOT NULL DEFAULT now(),
    match_mode text NOT NULL CHECK (match_mode IN ('INITIAL','ADD_ON')),
    policy text NOT NULL, eligible_count integer NOT NULL CHECK (eligible_count >= 0),
    data_mode text NOT NULL, model_version text, fallback_reason text,
    max_deadhead_km numeric(10,3) NOT NULL DEFAULT 30 CHECK (max_deadhead_km > 0),
    broadcast_run_id text,
    FOREIGN KEY (request_id,revision) REFERENCES request_revisions,
    FOREIGN KEY (request_id,data_mode) REFERENCES requests(request_id,data_mode),
    UNIQUE (run_id,request_id,revision,match_mode,data_mode), UNIQUE (run_id,request_id,revision),
    FOREIGN KEY (broadcast_run_id,request_id,revision) REFERENCES match_runs(run_id,request_id,revision),
    CHECK (broadcast_run_id IS NULL OR match_mode='ADD_ON'),
    CHECK ((match_mode='INITIAL' AND policy IN ('DISTANCE','SCORE','MODEL'))
        OR (match_mode='ADD_ON' AND policy='ADDITIONAL_PROFIT')),
    CHECK (policy NOT IN ('SCORE','MODEL') OR model_version IS NOT NULL)
);
COMMENT ON COLUMN match_runs.policy IS '최초 배차의 평가 방법. SCORE는 점수로 공개 등급을 나누고, DISTANCE와 MODEL은 등급 없이 모두에게 바로 공개한다. 누구로 확정할지는 정하지 않는다.';
COMMENT ON COLUMN match_runs.model_version IS '모델 버전 또는 점수식 버전. SCORE와 MODEL에서 필수다.';
COMMENT ON COLUMN match_runs.max_deadhead_km IS '최초 배차에서 제안할 최대 상차지 접근 거리(km). 시연 기본값 30.';
COMMENT ON COLUMN match_runs.broadcast_run_id IS '혼적 조회를 같은 요청의 최초 배차와 함께 공개할 때 최초 배차 조회 번호. 기사가 직접 찾은 혼적은 비워 둔다.';
CREATE INDEX ix_runs_broadcast ON match_runs(broadcast_run_id) WHERE broadcast_run_id IS NOT NULL;
CREATE INDEX ix_runs_request ON match_runs(request_id,revision,evaluated_at DESC);
CREATE TABLE match_candidates (
    run_id text NOT NULL REFERENCES match_runs, driver_id text NOT NULL REFERENCES drivers,
    availability_id text, vehicle_id text REFERENCES vehicles,
    eligible boolean NOT NULL, reason_codes text[] NOT NULL DEFAULT '{}',
    feature_snapshot jsonb NOT NULL CHECK (jsonb_typeof(feature_snapshot)='object'),
    rank integer CHECK (rank > 0), model_score numeric, route_candidate_id text,
    recommend_reasons text[] NOT NULL DEFAULT '{}',
    driver_state text CHECK (driver_state IN ('EMPTY','RESERVED','CONSOLIDATION','DRIVING')),
    grade text CHECK (grade IN ('A','B','C')),
    score_parts jsonb CHECK (jsonb_typeof(score_parts)='object'),
    deadhead_km numeric(10,3) CHECK (deadhead_km >= 0), approach_min integer CHECK (approach_min >= 0),
    remaining_min integer, load_ratio numeric(12,6) CHECK (load_ratio >= 0), prefers_destination boolean,
    PRIMARY KEY (run_id,driver_id), UNIQUE (run_id,rank),
    FOREIGN KEY (availability_id,driver_id,vehicle_id) REFERENCES driver_availability(availability_id,driver_id,vehicle_id),
    CHECK (availability_id IS NULL OR vehicle_id IS NOT NULL),
    CHECK ((eligible AND availability_id IS NOT NULL AND rank IS NOT NULL)
        OR (NOT eligible AND rank IS NULL AND cardinality(reason_codes)>0)),
    UNIQUE (run_id,driver_id,vehicle_id,eligible),
    -- 등급은 반올림해 저장한 합계로 정한다. 배점과 기준 점수는 서버 설정이며 match_runs.model_version으로 구분한다.
    CHECK (grade IS NULL OR (eligible AND driver_state IS NOT NULL AND score_parts IS NOT NULL
        AND score_parts ?& ARRAY['state','distance','slack','load','preference']
        AND model_score IS NOT NULL AND model_score BETWEEN 0 AND 100 AND model_score=round(model_score,1))),
    -- 항목별 점수의 합은 저장한 합계와 반올림 오차 안에서 같아야 한다.
    CHECK (grade IS NULL OR abs((score_parts->>'state')::numeric+(score_parts->>'distance')::numeric
        +(score_parts->>'slack')::numeric+(score_parts->>'load')::numeric
        +(score_parts->>'preference')::numeric-model_score)<=0.051)
);
COMMENT ON COLUMN match_candidates.rank IS '화면 표시 순위. 합계 높은 순, 거리 짧은 순, 기사 ID 순이며 같은 값을 허용하지 않는다. 공개 시각은 grade로 정한다.';
COMMENT ON COLUMN match_candidates.model_score IS 'SCORE는 100점 만점 합계를 소수 첫째 자리로 반올림한 값, MODEL은 예측값';
COMMENT ON COLUMN match_candidates.grade IS '이 콜의 공개 등급. SCORE에서만 사용한다. 기사 자체에 대한 평가가 아니다.';
COMMENT ON COLUMN match_candidates.driver_state IS '점수 계산에 쓴 차량 상태. EMPTY 빈 차, RESERVED 예약 있음, CONSOLIDATION 혼적, DRIVING 운송 중. 화면용 상태는 v_driver_status를 쓴다.';
COMMENT ON COLUMN match_candidates.score_parts IS '항목별 점수. state 상태, distance 거리, slack 여유, load 적재율, preference 선호. 반올림하기 전 값이다.';
COMMENT ON COLUMN match_candidates.recommend_reasons IS '화면에 보여 줄 추천 이유. 예: 운송 후 여유 150분, 선호 도착지';
CREATE TABLE route_candidates (
    route_candidate_id text PRIMARY KEY,
    run_id text NOT NULL, driver_id text NOT NULL, vehicle_id text NOT NULL,
    trip_id text NOT NULL, base_route_revision integer NOT NULL,
    match_type text NOT NULL CHECK (match_type IN ('SAME_ROUTE','SAME_ORIGIN','SAME_DESTINATION','ON_ROUTE','DETOUR','REVERSE_DIRECTION')),
    eligible boolean NOT NULL, reason_codes text[] NOT NULL DEFAULT '{}',
    evaluated_at timestamptz NOT NULL DEFAULT now(), route_source text NOT NULL,
    proposed_stops jsonb NOT NULL CHECK (jsonb_typeof(proposed_stops)='array'),
    proposed_segments jsonb NOT NULL CHECK (jsonb_typeof(proposed_segments)='array'),
    route_overlap_ratio numeric(8,6) CHECK (route_overlap_ratio BETWEEN 0 AND 1),
    detour_km numeric(10,3), detour_min integer,
    remaining_capacity_kg integer CHECK (remaining_capacity_kg >= 0),
    remaining_volume_m3 numeric(12,4) CHECK (remaining_volume_m3 >= 0),
    additional_fare_krw bigint CHECK (additional_fare_krw >= 0),
    additional_cost_krw bigint CHECK (additional_cost_krw >= 0),
    additional_profit_krw bigint GENERATED ALWAYS AS (additional_fare_krw-additional_cost_krw) STORED,
    cost_source text, cost_calculated_at timestamptz, delivery_slack_min integer,
    cargo_compatible boolean, load_factor_gain numeric(8,6), rule_version text,
    FOREIGN KEY (run_id,driver_id) REFERENCES match_candidates,
    FOREIGN KEY (trip_id,driver_id,vehicle_id) REFERENCES trips(trip_id,driver_id,vehicle_id),
    FOREIGN KEY (trip_id,base_route_revision) REFERENCES route_revisions,
    UNIQUE (route_candidate_id,run_id,driver_id,vehicle_id),
    UNIQUE (route_candidate_id,run_id,driver_id,vehicle_id,trip_id,base_route_revision,eligible),
    CHECK (eligible OR cardinality(reason_codes)>0),
    CHECK (NOT eligible OR (
        match_type <> 'REVERSE_DIRECTION' AND cargo_compatible IS TRUE AND rule_version IS NOT NULL
        AND remaining_capacity_kg IS NOT NULL AND remaining_volume_m3 IS NOT NULL
        AND delivery_slack_min IS NOT NULL AND delivery_slack_min>=0
        AND detour_min IS NOT NULL AND detour_km IS NOT NULL
        AND additional_fare_krw IS NOT NULL AND additional_cost_krw IS NOT NULL
        AND cost_source IS NOT NULL AND cost_calculated_at IS NOT NULL
        AND jsonb_array_length(proposed_stops)>=2 AND jsonb_array_length(proposed_segments)>0))
);
COMMENT ON COLUMN route_candidates.remaining_capacity_kg IS '새 화물을 싣기 전, 영향을 받는 구간 중 가장 작은 잔여 중량(kg)';
COMMENT ON COLUMN route_candidates.additional_profit_krw IS '추가 운임에서 추가 비용을 뺀 예상 순수익. 미확인 비용은 0원으로 간주하지 않는다.';
ALTER TABLE match_candidates ADD CONSTRAINT fk_chosen_route
    FOREIGN KEY (route_candidate_id,run_id,driver_id,vehicle_id)
    REFERENCES route_candidates(route_candidate_id,run_id,driver_id,vehicle_id) DEFERRABLE INITIALLY DEFERRED;
CREATE INDEX ix_add_on_rank ON route_candidates(run_id,driver_id,additional_profit_krw DESC,detour_min,route_candidate_id) WHERE eligible;
CREATE INDEX ix_route_candidate_trip ON route_candidates(trip_id,base_route_revision);

-- E. 제안, 노출과 수락. 한 주문에 대기 제안이 여러 건 있을 수 있지만 수락은 한 건만 허용한다.
CREATE TABLE offers (
    offer_id text PRIMARY KEY, run_id text NOT NULL, request_id text NOT NULL, revision integer NOT NULL,
    driver_id text NOT NULL, vehicle_id text NOT NULL, match_mode text NOT NULL, data_mode text NOT NULL,
    route_candidate_id text, trip_id text, base_route_revision integer,
    eligible boolean GENERATED ALWAYS AS (true) STORED,
    offered_krw bigint NOT NULL CHECK (offered_krw >= 0),
    offered_at timestamptz NOT NULL DEFAULT now(), open_at timestamptz NOT NULL, expires_at timestamptz NOT NULL,
    response text NOT NULL DEFAULT 'PENDING' CHECK (response IN ('PENDING','ACCEPTED','REJECTED','EXPIRED','CANCELLED')),
    responded_at timestamptz, closed_at timestamptz,
    cancel_reason text CHECK (cancel_reason IN ('TAKEN','OVERLAP','INELIGIBLE','STALE_ROUTE','REVISED','REQUEST_CANCELLED')),
    FOREIGN KEY (run_id,request_id,revision,match_mode,data_mode)
        REFERENCES match_runs(run_id,request_id,revision,match_mode,data_mode),
    FOREIGN KEY (run_id,driver_id,vehicle_id,eligible) REFERENCES match_candidates(run_id,driver_id,vehicle_id,eligible),
    FOREIGN KEY (driver_id,data_mode) REFERENCES drivers(driver_id,data_mode),
    FOREIGN KEY (route_candidate_id,run_id,driver_id,vehicle_id,trip_id,base_route_revision,eligible)
        REFERENCES route_candidates(route_candidate_id,run_id,driver_id,vehicle_id,trip_id,base_route_revision,eligible),
    UNIQUE (offer_id,run_id,driver_id), UNIQUE (run_id,driver_id),
    CHECK ((response='CANCELLED')=(cancel_reason IS NOT NULL)),
    UNIQUE (offer_id,request_id,revision,driver_id,vehicle_id,response),
    CHECK ((match_mode='INITIAL' AND num_nonnulls(route_candidate_id,trip_id,base_route_revision)=0)
        OR (match_mode='ADD_ON' AND num_nonnulls(route_candidate_id,trip_id,base_route_revision)=3)),
    CHECK (offered_at <= open_at AND open_at < expires_at),
    CHECK ((response='PENDING')=(closed_at IS NULL)),
    CHECK ((response IN ('ACCEPTED','REJECTED') AND responded_at IS NOT NULL AND responded_at>=open_at AND responded_at<expires_at)
        OR (response IN ('PENDING','EXPIRED','CANCELLED') AND responded_at IS NULL))
);
COMMENT ON COLUMN offers.open_at IS '기사에게 공개하는 시각. 입력하지 않으면 offered_at과 같다. 이 시각부터 화면에 보이고 응답할 수 있다.';
COMMENT ON COLUMN offers.closed_at IS '제안이 끝난 시각. open_at보다 빠르면 기사가 보지 못한 제안이다.';
COMMENT ON COLUMN offers.cancel_reason IS 'TAKEN 다른 기사에게 배차, OVERLAP 같은 기사·차량의 겹치는 배차 확정, INELIGIBLE 공개 전에 조건이 맞지 않게 됨, STALE_ROUTE 혼적 기준 경로 변경, REVISED 요청 조건 변경, REQUEST_CANCELLED 요청 취소';
CREATE UNIQUE INDEX uq_pending_offer ON offers(request_id,driver_id) WHERE response='PENDING';
CREATE UNIQUE INDEX uq_accepted_offer ON offers(request_id) WHERE response='ACCEPTED';
CREATE INDEX ix_pending_expiry ON offers(expires_at) WHERE response='PENDING';
CREATE INDEX ix_pending_open ON offers(request_id,open_at) WHERE response='PENDING';
CREATE INDEX ix_driver_offers ON offers(driver_id,offered_at DESC);
CREATE TABLE order_exposures (
    exposure_id text PRIMARY KEY, run_id text NOT NULL, driver_id text NOT NULL,
    shown_at timestamptz NOT NULL DEFAULT now(), offer_id text,
    FOREIGN KEY (run_id,driver_id) REFERENCES match_candidates,
    FOREIGN KEY (offer_id,run_id,driver_id) REFERENCES offers(offer_id,run_id,driver_id)
);
CREATE TABLE assignments (
    assignment_id text PRIMARY KEY,
    request_id text NOT NULL UNIQUE, request_revision integer NOT NULL,
    offer_id text NOT NULL UNIQUE, driver_id text NOT NULL, vehicle_id text NOT NULL,
    trip_id text NOT NULL, joined_revision integer NOT NULL CHECK (joined_revision>0),
    assigned_at timestamptz NOT NULL DEFAULT now(),
    reserved_from timestamptz NOT NULL, reserved_to timestamptz NOT NULL, completed_at timestamptz,
    accepted_state text GENERATED ALWAYS AS ('ACCEPTED'::text) STORED,
    require_confirmed boolean GENERATED ALWAYS AS (true) STORED,
    FOREIGN KEY (offer_id,request_id,request_revision,driver_id,vehicle_id,accepted_state)
        REFERENCES offers(offer_id,request_id,revision,driver_id,vehicle_id,response),
    FOREIGN KEY (trip_id,driver_id,vehicle_id) REFERENCES trips(trip_id,driver_id,vehicle_id),
    FOREIGN KEY (trip_id,joined_revision,require_confirmed)
        REFERENCES route_revisions(trip_id,route_revision,confirmed) DEFERRABLE INITIALLY DEFERRED,
    UNIQUE (assignment_id,trip_id,request_id,request_revision),
    UNIQUE (trip_id,joined_revision),
    CHECK (reserved_from < reserved_to AND (completed_at IS NULL OR completed_at >= assigned_at))
);
COMMENT ON COLUMN assignments.joined_revision IS '주문이 최초로 포함된 경로 차수. 최초 배차는 1, 추가 수락마다 다음 차수를 발급한다.';
CREATE TABLE trip_orders (
    trip_id text NOT NULL REFERENCES trips,
    request_id text NOT NULL UNIQUE, request_revision integer NOT NULL,
    assignment_id text NOT NULL UNIQUE,
    PRIMARY KEY (trip_id,request_id),
    FOREIGN KEY (request_id,request_revision) REFERENCES request_revisions,
    FOREIGN KEY (assignment_id,trip_id,request_id,request_revision)
        REFERENCES assignments(assignment_id,trip_id,request_id,request_revision)
);
ALTER TABLE assignments ADD CONSTRAINT fk_assignment_order FOREIGN KEY (assignment_id)
    REFERENCES trip_orders(assignment_id) DEFERRABLE INITIALLY DEFERRED;

-- F. 운행 계획은 이전 경로를 덮어쓰지 않는다. 동일 거점에서 여러 작업을 처리할 수 있다.
CREATE TABLE trip_stops (
    stop_id text PRIMARY KEY, trip_id text NOT NULL, route_revision integer NOT NULL,
    stop_seq integer NOT NULL CHECK (stop_seq>=1), hub_id text NOT NULL REFERENCES hubs,
    planned_arrival_at timestamptz NOT NULL, planned_departure_at timestamptz NOT NULL,
    actual_arrival_at timestamptz, actual_departure_at timestamptz,
    FOREIGN KEY (trip_id,route_revision) REFERENCES route_revisions,
    UNIQUE (trip_id,route_revision,stop_seq), UNIQUE (trip_id,route_revision,stop_id),
    UNIQUE (trip_id,route_revision,stop_seq,stop_id),
    CHECK (planned_arrival_at<=planned_departure_at),
    CHECK (actual_departure_at IS NULL OR (actual_arrival_at IS NOT NULL AND actual_departure_at>=actual_arrival_at))
);
CREATE TABLE trip_stop_actions (
    stop_id text NOT NULL, action_seq integer NOT NULL CHECK (action_seq>0),
    trip_id text NOT NULL, route_revision integer NOT NULL, request_id text NOT NULL,
    action_type text NOT NULL CHECK (action_type IN ('PICKUP','DROPOFF')),
    PRIMARY KEY (stop_id,action_seq),
    FOREIGN KEY (trip_id,route_revision,stop_id) REFERENCES trip_stops(trip_id,route_revision,stop_id),
    FOREIGN KEY (trip_id,request_id) REFERENCES trip_orders,
    UNIQUE (trip_id,route_revision,request_id,action_type)
);
CREATE TABLE trip_segments (
    trip_id text NOT NULL, route_revision integer NOT NULL, segment_seq integer NOT NULL CHECK (segment_seq>0),
    from_stop_id text NOT NULL, to_stop_id text NOT NULL,
    to_seq integer GENERATED ALWAYS AS (segment_seq+1) STORED,
    segment_km numeric(10,3) NOT NULL CHECK (segment_km>=0), segment_min integer NOT NULL CHECK (segment_min>=0),
    loaded_weight_kg integer NOT NULL CHECK (loaded_weight_kg>=0),
    remaining_capacity_kg integer NOT NULL CHECK (remaining_capacity_kg>=0),
    loaded_volume_m3 numeric(12,4) CHECK (loaded_volume_m3>=0),
    remaining_volume_m3 numeric(12,4) CHECK (remaining_volume_m3>=0),
    PRIMARY KEY (trip_id,route_revision,segment_seq),
    FOREIGN KEY (trip_id,route_revision,segment_seq,from_stop_id)
        REFERENCES trip_stops(trip_id,route_revision,stop_seq,stop_id),
    FOREIGN KEY (trip_id,route_revision,to_seq,to_stop_id)
        REFERENCES trip_stops(trip_id,route_revision,stop_seq,stop_id),
    CHECK ((loaded_volume_m3 IS NULL)=(remaining_volume_m3 IS NULL))
);

-- G. 운송과 사후 처리
CREATE TABLE transport_events (
    event_id text PRIMARY KEY, assignment_id text NOT NULL REFERENCES assignments,
    event_type text NOT NULL CHECK (event_type IN ('LOADED','IN_TRANSIT','LOCATION','DELAYED','COMPLETED')),
    occurred_at timestamptz NOT NULL, recorded_at timestamptz NOT NULL DEFAULT now(),
    lat numeric(9,6) CHECK (lat BETWEEN -90 AND 90), lon numeric(9,6) CHECK (lon BETWEEN -180 AND 180),
    note text, data_mode text NOT NULL CHECK (data_mode IN ('DEMO','REAL')),
    CHECK ((lat IS NULL)=(lon IS NULL)),
    CHECK (event_type<>'LOCATION' OR lat IS NOT NULL),
    CHECK (event_type<>'DELAYED' OR NULLIF(btrim(note),'') IS NOT NULL)
);
CREATE INDEX ix_transport_time ON transport_events(assignment_id,occurred_at);
CREATE TABLE settlements (
    settlement_id text PRIMARY KEY, assignment_id text NOT NULL UNIQUE REFERENCES assignments,
    amount_krw bigint NOT NULL CHECK (amount_krw>=0),
    status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','COMPLETED')),
    created_at timestamptz NOT NULL DEFAULT now(), settled_at timestamptz,
    data_mode text NOT NULL CHECK (data_mode IN ('DEMO','REAL')),
    CHECK ((status='COMPLETED')=(settled_at IS NOT NULL)), CHECK (settled_at>=created_at)
);
CREATE TABLE reviews (
    review_id text PRIMARY KEY, assignment_id text NOT NULL REFERENCES assignments,
    author_role text NOT NULL CHECK (author_role IN ('SHIPPER','DRIVER')),
    rating smallint NOT NULL CHECK (rating BETWEEN 1 AND 5), comment text,
    created_at timestamptz NOT NULL DEFAULT now(), UNIQUE (assignment_id,author_role)
);

-- G-2. 계약과 운임. 계약서는 배차마다 만들고, 조건이 바뀌면 기존 버전을 보존한 채 다음 버전을 만든다.
CREATE TABLE contracts (
    contract_id text PRIMARY KEY, assignment_id text NOT NULL REFERENCES assignments,
    version integer NOT NULL CHECK (version > 0),
    status text NOT NULL DEFAULT 'PENDING_SIGN' CHECK (status IN ('PENDING_SIGN','SIGNED','SUPERSEDED')),
    terms jsonb NOT NULL CHECK (jsonb_typeof(terms)='object'),
    contract_fare_krw bigint NOT NULL CHECK (contract_fare_krw >= 0),
    payment_due_on date, template_version text NOT NULL DEFAULT 'DEMO-v1',
    content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[a-f0-9]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (assignment_id,version), UNIQUE (contract_id,content_sha256)
);
CREATE UNIQUE INDEX uq_active_contract ON contracts(assignment_id) WHERE status<>'SUPERSEDED';
COMMENT ON COLUMN contracts.terms IS '수락 시점의 화주, 기사, 차량, 화물, 거점, 시각, 운임 사본. 원본이 바뀌어도 유지한다.';
COMMENT ON COLUMN contracts.content_sha256 IS '계약 조건 사본, 계약 운임, 지급 예정일, 문안 버전으로 DB가 계산한 해시값';
CREATE TABLE contract_signatures (
    signature_id text PRIMARY KEY, contract_id text NOT NULL, content_sha256 text NOT NULL,
    signer_role text NOT NULL CHECK (signer_role IN ('SHIPPER','DRIVER')),
    signer_account_id text NOT NULL CHECK (btrim(signer_account_id) <> ''),
    signed_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (contract_id,content_sha256) REFERENCES contracts(contract_id,content_sha256),
    UNIQUE (contract_id,signer_role)
);
CREATE TABLE fare_rules (
    fare_rule_id text PRIMARY KEY, rule_version text NOT NULL,
    vehicle_type text NOT NULL CHECK (vehicle_type IN ('DRY','COLD')),
    over_km numeric(10,3) NOT NULL CHECK (over_km >= 0), up_to_km numeric(10,3),
    krw_per_km integer NOT NULL CHECK (krw_per_km >= 0),
    valid_from date NOT NULL, valid_to date, data_mode text NOT NULL CHECK (data_mode IN ('DEMO','REAL')),
    CHECK (up_to_km > over_km), CHECK (valid_to >= valid_from),
    EXCLUDE USING gist (rule_version WITH =, vehicle_type WITH =, numrange(over_km,up_to_km,'(]') WITH &&)
);
COMMENT ON TABLE fare_rules IS '참고 운임 기준 · 기준표의 거리 구간 한 건. over_km 초과 up_to_km 이하에 적용하며 up_to_km이 비면 상한이 없다.';
CREATE TABLE fare_items (
    fare_item_id text PRIMARY KEY, assignment_id text NOT NULL REFERENCES assignments,
    item_type text NOT NULL CHECK (btrim(item_type) <> ''), amount_krw bigint NOT NULL CHECK (amount_krw > 0),
    reason text NOT NULL CHECK (btrim(reason) <> ''), registered_by text NOT NULL,
    status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','APPROVED','REJECTED')),
    created_at timestamptz NOT NULL DEFAULT now(), decided_at timestamptz, reject_reason text,
    CHECK ((status='PENDING')=(decided_at IS NULL)),
    CHECK ((status='REJECTED')=(NULLIF(btrim(reject_reason),'') IS NOT NULL))
);
CREATE INDEX ix_fare_items_assignment ON fare_items(assignment_id,status);
CREATE TABLE delivery_proofs (
    proof_id text PRIMARY KEY, assignment_id text NOT NULL REFERENCES assignments,
    file_path text NOT NULL CHECK (btrim(file_path) <> ''), registered_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_proofs_assignment ON delivery_proofs(assignment_id);

-- H. 요청, 제안, 배차의 일관성
-- 품목을 모두 넣은 뒤 요청 합계와 비교한다. 여러 품목의 부피 중 하나라도 없으면 총부피는 미확인이다.
CREATE FUNCTION check_item_totals() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE
    rid text := COALESCE(NEW.request_id,OLD.request_id);
    rev integer := COALESCE(NEW.revision,OLD.revision);
    w bigint; v numeric; r request_revisions%ROWTYPE;
BEGIN
    SELECT * INTO r FROM request_revisions WHERE request_id=rid AND revision=rev FOR UPDATE;
    IF NOT FOUND THEN RETURN NULL; END IF;
    SELECT sum(weight_kg), CASE WHEN count(*)=count(volume_m3) THEN sum(volume_m3) END
      INTO w,v FROM cargo_items WHERE request_id=rid AND revision=rev;
    IF w IS DISTINCT FROM r.weight_kg OR v IS DISTINCT FROM r.volume_m3 THEN
        RAISE EXCEPTION 'CARGO_TOTAL_MISMATCH 요청 % 차수 %',rid,rev;
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER revision_totals AFTER INSERT OR UPDATE ON request_revisions
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_item_totals();
CREATE CONSTRAINT TRIGGER item_totals AFTER INSERT OR UPDATE OR DELETE ON cargo_items
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_item_totals();

CREATE FUNCTION guard_order_data() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE
    rid text := COALESCE(NEW.request_id,OLD.request_id);
    rev integer := COALESCE(NEW.revision,OLD.revision);
BEGIN
    IF TG_OP='UPDATE' AND (NEW.request_id,NEW.revision) IS DISTINCT FROM (OLD.request_id,OLD.revision) THEN
        RAISE EXCEPTION 'IMMUTABLE_REVISION_KEY';
    END IF;
    PERFORM 1 FROM requests WHERE request_id=rid FOR UPDATE;
    IF EXISTS (SELECT FROM match_runs WHERE request_id=rid AND revision=rev) THEN
        RAISE EXCEPTION 'REVISION_IN_USE 이미 조회한 주문은 새 차수를 생성하세요.';
    END IF;
    RETURN COALESCE(NEW,OLD);
END $$;
CREATE TRIGGER protect_items BEFORE INSERT OR UPDATE OR DELETE ON cargo_items
    FOR EACH ROW EXECUTE FUNCTION guard_order_data();
CREATE TRIGGER protect_revision BEFORE UPDATE OR DELETE ON request_revisions
    FOR EACH ROW EXECUTE FUNCTION guard_order_data();

CREATE FUNCTION sync_request_revision() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
BEGIN
    IF NEW.current_revision<>OLD.current_revision OR NEW.status='CANCELLED' THEN
        IF NEW.current_revision<OLD.current_revision OR EXISTS (SELECT FROM offers WHERE request_id=OLD.request_id AND response='ACCEPTED') THEN
            RAISE EXCEPTION 'REQUEST_LOCKED 확정 후 취소 또는 이전 차수로 변경할 수 없습니다.';
        END IF;
        UPDATE offers SET response='CANCELLED',
               cancel_reason=CASE WHEN NEW.status='CANCELLED' THEN 'REQUEST_CANCELLED' ELSE 'REVISED' END,
               closed_at=CASE WHEN NEW.status='CANCELLED' THEN clock_timestamp() ELSE
                   (SELECT created_at FROM request_revisions WHERE request_id=NEW.request_id AND revision=NEW.current_revision) END
         WHERE request_id=OLD.request_id AND response='PENDING';
        IF NEW.status='OFFERING' THEN NEW.status:='OPEN'; END IF;
    END IF;
    IF NEW.status IN ('LOADED','IN_TRANSIT','COMPLETED') AND NEW.status<>OLD.status
       AND NOT EXISTS (SELECT FROM assignments a JOIN contracts c USING(assignment_id)
                       WHERE a.request_id=OLD.request_id AND c.status='SIGNED') THEN
        RAISE EXCEPTION 'CONTRACT_NOT_SIGNED 화주와 기사가 모두 서명해야 상차를 완료할 수 있습니다.';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER request_revision_change BEFORE UPDATE OF current_revision,status ON requests
    FOR EACH ROW EXECUTE FUNCTION sync_request_revision();

-- 제안을 수락했을 때 차지할 시간. 상차지로 출발하는 때부터 예상 하차 완료까지다.
CREATE FUNCTION offer_window(p_run_id text,p_driver_id text) RETURNS tstzrange
LANGUAGE sql STABLE SET search_path=freight,pg_catalog AS $$
    SELECT tstzrange(m.pickup_at - make_interval(mins=>COALESCE(c.approach_min,a.approach_min,0)),
                     m.pickup_at + make_interval(mins=>r.load_min+r.drive_min+r.unload_min),'[)')
      FROM match_runs m JOIN match_candidates c ON c.run_id=m.run_id AND c.driver_id=p_driver_id
      JOIN driver_availability a ON a.availability_id=c.availability_id
      JOIN request_revisions r ON (r.request_id,r.revision)=(m.request_id,m.revision)
     WHERE m.run_id=p_run_id
$$;
CREATE FUNCTION offer_overlaps(p_run_id text,p_driver_id text,p_vehicle_id text) RETURNS boolean
LANGUAGE sql STABLE SET search_path=freight,pg_catalog AS $$
    SELECT EXISTS (SELECT FROM trips t WHERE (t.driver_id=p_driver_id OR t.vehicle_id=p_vehicle_id)
                   AND tstzrange(t.reserved_from,t.reserved_to,'[)') && offer_window(p_run_id,p_driver_id))
$$;

CREATE FUNCTION check_offer() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE
    q requests%ROWTYPE; r request_revisions%ROWTYPE; t trips%ROWTYPE; a driver_availability%ROWTYPE;
    c match_candidates%ROWTYPE; rc route_candidates%ROWTYPE; pickup timestamptz; v vehicles%ROWTYPE;
    max_km numeric; near_km numeric;
BEGIN
    IF TG_OP='UPDATE' THEN
        IF OLD.response<>'PENDING' OR (to_jsonb(NEW)-ARRAY['response','responded_at','closed_at','cancel_reason','open_at','eligible'])
            IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['response','responded_at','closed_at','cancel_reason','open_at','eligible']) THEN
            RAISE EXCEPTION 'OFFER_IMMUTABLE 제안 조건을 수정하거나 이미 끝난 제안에 응답할 수 없습니다.';
        END IF;
        IF NEW.open_at<>OLD.open_at THEN
            IF NEW.response<>'PENDING' OR NEW.open_at>OLD.open_at THEN
                RAISE EXCEPTION 'OPEN_AT_LOCKED 공개 시각은 응답 대기 중에 앞당길 수만 있습니다.';
            END IF;
            RETURN NEW;
        END IF;
        NEW.closed_at:=CASE NEW.response WHEN 'PENDING' THEN NULL WHEN 'EXPIRED' THEN NEW.expires_at
            WHEN 'CANCELLED' THEN COALESCE(NEW.closed_at,clock_timestamp()) ELSE NEW.responded_at END;
        IF NEW.response IN ('CANCELLED','EXPIRED','REJECTED') THEN RETURN NEW; END IF;
    ELSIF NEW.response<>'PENDING' THEN
        RAISE EXCEPTION 'PENDING_REQUIRED 먼저 대기 제안을 생성하세요.';
    ELSE
        NEW.open_at:=COALESCE(NEW.open_at,NEW.offered_at);
    END IF;
    SELECT * INTO STRICT q FROM requests WHERE request_id=NEW.request_id FOR UPDATE;
    IF q.current_revision<>NEW.revision OR q.status NOT IN ('OPEN','OFFERING')
       OR EXISTS (SELECT FROM offers WHERE request_id=q.request_id AND response='ACCEPTED') THEN
        RAISE EXCEPTION 'STALE_REQUEST 이미 배차됐거나 조건이 달라진 요청입니다.';
    END IF;
    IF NEW.data_mode='REAL' AND clock_timestamp()>=NEW.expires_at THEN RAISE EXCEPTION 'OFFER_EXPIRED'; END IF;
    SELECT * INTO STRICT r FROM request_revisions WHERE request_id=q.request_id AND revision=NEW.revision;
    SELECT pickup_at,max_deadhead_km INTO STRICT pickup,max_km FROM match_runs WHERE run_id=NEW.run_id;
    SELECT * INTO STRICT c FROM match_candidates WHERE run_id=NEW.run_id AND driver_id=NEW.driver_id;
    IF NOT c.eligible OR c.route_candidate_id IS DISTINCT FROM NEW.route_candidate_id THEN
        RAISE EXCEPTION 'INELIGIBLE_CANDIDATE';
    END IF;
    SELECT * INTO STRICT a FROM driver_availability WHERE availability_id=c.availability_id FOR SHARE;
    SELECT * INTO STRICT v FROM vehicles WHERE vehicle_id=NEW.vehicle_id FOR SHARE;
    IF pickup<>r.selected_pickup_at OR r.fare_krw IS NULL OR NEW.offered_krw<>r.fare_krw
       OR r.required_type<>v.vehicle_type OR r.weight_kg>v.capacity_kg
       OR r.volume_m3>v.capacity_volume_m3 OR pickup NOT BETWEEN a.available_from AND a.available_to
       OR NOT EXISTS (SELECT FROM drivers WHERE driver_id=NEW.driver_id AND approval_status='APPROVED') THEN
        RAISE EXCEPTION 'OFFER_CONDITIONS 조건, 운임, 자격 또는 차량을 확인하세요.';
    END IF;
    IF TG_OP='INSERT' AND NOT EXISTS (SELECT FROM drivers WHERE driver_id=NEW.driver_id AND accepting_calls) THEN
        RAISE EXCEPTION 'OFF_DUTY 콜 받기를 끈 기사에게 제안할 수 없습니다.';
    END IF;
    IF NEW.match_mode='INITIAL' THEN
        near_km:=COALESCE(c.deadhead_km,a.deadhead_km);
        IF near_km IS NULL THEN RAISE EXCEPTION 'MISSING_DATA 상차지까지의 거리를 확인할 수 없습니다.'; END IF;
        IF near_km>max_km THEN RAISE EXCEPTION 'DISTANCE_LIMIT 상차지까지 %km로 기준 %km를 넘습니다.',near_km,max_km; END IF;
        IF TG_OP='INSERT' AND EXISTS (SELECT FROM offers WHERE run_id=NEW.run_id
              AND (offered_at,expires_at) IS DISTINCT FROM (NEW.offered_at,NEW.expires_at)) THEN
            RAISE EXCEPTION 'BROADCAST_TIME 같은 조회의 제안은 발송 시각과 만료 시각이 같아야 합니다.';
        END IF;
        IF offer_overlaps(NEW.run_id,NEW.driver_id,NEW.vehicle_id) THEN
            RAISE EXCEPTION 'OVERLAP 기사 또는 차량의 확정된 운행과 시간이 겹칩니다.';
        END IF;
        IF (a.origin_hub_id,a.destination_hub_id)<>(r.origin_hub_id,r.destination_hub_id)
           OR COALESCE(c.approach_min,a.approach_min) IS NULL
           OR greatest(a.available_from,NEW.offered_at,NEW.responded_at)
               + make_interval(mins=>COALESCE(c.approach_min,a.approach_min))>pickup
           OR pickup + make_interval(mins=>r.load_min+r.drive_min+r.unload_min)>least(a.available_to,r.delivery_deadline_at) THEN
            RAISE EXCEPTION 'INITIAL_SCHEDULE 노선, 접근 시간 또는 종료 시각을 확인하세요.';
        END IF;
    ELSE
        SELECT * INTO STRICT t FROM trips WHERE trip_id=NEW.trip_id FOR UPDATE;
        IF t.current_route_revision<>NEW.base_route_revision OR t.status='COMPLETED' THEN
            RAISE EXCEPTION 'STALE_ROUTE 기준 경로가 바뀌었습니다. 새 경로로 다시 평가하세요.';
        END IF;
        -- 이번 범위는 출발 전 운행이다. 운행 중 추가로 넓힐 때 이 검사를 조정한다.
        IF t.status<>'PLANNED' OR EXISTS (SELECT FROM transport_events e JOIN assignments b USING(assignment_id)
                                          WHERE b.trip_id=t.trip_id AND e.event_type='LOADED') THEN
            RAISE EXCEPTION 'TRIP_STARTED 상차를 시작한 운행에는 화물을 추가할 수 없습니다.';
        END IF;
        -- 등급 순서대로 공개 중인 요청을 기사가 혼적으로 먼저 가져가지 못하게 한다.
        IF TG_OP='INSERT' AND q.status<>'OPEN'
           AND EXISTS (SELECT FROM match_runs WHERE run_id=NEW.run_id AND broadcast_run_id IS NULL) THEN
            RAISE EXCEPTION 'ALREADY_OFFERING 이미 기사에게 공개 중인 요청입니다.';
        END IF;
        IF NOT r.allow_consolidation OR EXISTS (
              SELECT FROM trip_orders z JOIN request_revisions old_req
                ON (old_req.request_id,old_req.revision)=(z.request_id,z.request_revision)
               WHERE z.trip_id=t.trip_id AND NOT old_req.allow_consolidation) THEN
            RAISE EXCEPTION 'CONSOLIDATION_NOT_ALLOWED 기존 화물과 추가 화물의 화주가 모두 혼적을 허용해야 합니다.';
        END IF;
        SELECT * INTO STRICT rc FROM route_candidates WHERE route_candidate_id=NEW.route_candidate_id;
        IF r.delivery_deadline_at IS NULL OR r.volume_m3 IS NULL
           OR v.capacity_volume_m3 IS NULL OR NOT rc.eligible OR rc.additional_fare_krw<>NEW.offered_krw
           OR r.weight_kg>rc.remaining_capacity_kg OR r.volume_m3>rc.remaining_volume_m3
           OR greatest(NEW.offered_at,NEW.responded_at)>pickup THEN
            RAISE EXCEPTION 'ADD_ON_REVIEW 여유 공간, 마감, 운임 또는 상차 시각을 확인하세요.';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER offer_check BEFORE INSERT OR UPDATE ON offers FOR EACH ROW EXECUTE FUNCTION check_offer();

-- 최초 배차는 조건을 통과한 기사 전원의 제안을 저장한다. 일부만 저장하거나 등급 순서가 어긋난 채 커밋할 수 없다.
CREATE FUNCTION check_broadcast() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
BEGIN
    IF EXISTS (SELECT FROM match_runs m JOIN match_candidates c ON c.run_id=m.run_id
               WHERE (m.run_id=NEW.run_id OR m.broadcast_run_id=NEW.run_id) AND c.eligible
               AND NOT EXISTS (SELECT FROM offers f WHERE f.run_id=c.run_id AND f.driver_id=c.driver_id)) THEN
        RAISE EXCEPTION 'BROADCAST_INCOMPLETE 조회 %에서 조건을 통과한 기사 전원에게 제안하세요.',NEW.run_id;
    END IF;
    IF EXISTS (WITH g AS (SELECT c.grade,f.open_at FROM offers f JOIN match_candidates c USING(run_id,driver_id)
                           WHERE f.request_id=NEW.request_id AND f.response='PENDING' AND c.grade IS NOT NULL)
               SELECT FROM g hi JOIN g lo ON (hi.grade=lo.grade AND hi.open_at<>lo.open_at)
                                          OR (hi.grade<lo.grade AND hi.open_at>=lo.open_at)) THEN
        RAISE EXCEPTION 'OPEN_ORDER 같은 등급은 같은 시각에, 높은 등급은 먼저 공개하세요.';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER broadcast_check AFTER INSERT ON offers DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (NEW.match_mode='INITIAL') EXECUTE FUNCTION check_broadcast();

CREATE FUNCTION check_accepted_offer() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM assignments WHERE offer_id=NEW.offer_id) THEN
        RAISE EXCEPTION 'MISSING_ASSIGNMENT 수락과 배차는 한 트랜잭션에 기록하세요.';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER accepted_offer_check AFTER UPDATE ON offers DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (NEW.response='ACCEPTED') EXECUTE FUNCTION check_accepted_offer();

CREATE FUNCTION check_assignment() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE o offers%ROWTYPE; t trips%ROWTYPE;
BEGIN
    SELECT * INTO STRICT o FROM offers WHERE offer_id=NEW.offer_id;
    SELECT * INTO STRICT t FROM trips WHERE trip_id=NEW.trip_id FOR UPDATE;
    IF o.response<>'ACCEPTED' OR NEW.assigned_at<o.responded_at
       OR NEW.reserved_from<t.reserved_from OR NEW.reserved_to>t.reserved_to
       OR (o.match_mode='INITIAL' AND (NEW.joined_revision<>1 OR t.current_route_revision<>1))
       OR (o.match_mode='ADD_ON' AND (o.trip_id<>t.trip_id OR o.base_route_revision<>t.current_route_revision
           OR NEW.joined_revision<>o.base_route_revision+1)) THEN
        RAISE EXCEPTION 'INVALID_ASSIGNMENT 수락, 운행, 예약 시간 또는 기준 차수를 확인하세요.';
    END IF;
    UPDATE requests SET status='ASSIGNED' WHERE request_id=NEW.request_id;
    RETURN NEW;
END $$;
CREATE TRIGGER assignment_check BEFORE INSERT ON assignments FOR EACH ROW EXECUTE FUNCTION check_assignment();

-- 배차가 확정되면 관련 제안을 정리한다.
-- 같은 요청의 제안을 먼저 마감한다. 다른 요청의 제안은 잠긴 행을 건너뛰어 교착을 피한다.
-- 건너뛴 제안이 남더라도 수락할 때 겹침과 기준 경로를 다시 검사하므로 배차되지 않는다.
CREATE FUNCTION close_other_offers() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE t trips%ROWTYPE; x record;
BEGIN
    SELECT * INTO STRICT t FROM trips WHERE trip_id=NEW.trip_id;
    UPDATE offers SET response='CANCELLED',cancel_reason='TAKEN',closed_at=NEW.assigned_at
     WHERE request_id=NEW.request_id AND response='PENDING';
    FOR x IN SELECT offer_id,run_id,driver_id,match_mode,trip_id FROM offers
              WHERE response='PENDING' AND request_id<>NEW.request_id
                AND (driver_id=NEW.driver_id OR vehicle_id=NEW.vehicle_id)
              FOR UPDATE SKIP LOCKED
    LOOP
        IF x.match_mode='ADD_ON' AND x.trip_id=NEW.trip_id THEN
            UPDATE offers SET response='CANCELLED',cancel_reason='STALE_ROUTE',closed_at=NEW.assigned_at WHERE offer_id=x.offer_id;
        ELSIF x.match_mode='INITIAL'
              AND offer_window(x.run_id,x.driver_id) && tstzrange(t.reserved_from,t.reserved_to,'[)') THEN
            UPDATE offers SET response='CANCELLED',cancel_reason='OVERLAP',closed_at=NEW.assigned_at WHERE offer_id=x.offer_id;
        END IF;
    END LOOP;
    RETURN NULL;
END $$;
CREATE TRIGGER assignment_close_offers AFTER INSERT ON assignments
    FOR EACH ROW EXECUTE FUNCTION close_other_offers();

-- 제안 상태가 바뀐 뒤 요청을 정리한다. 요청 행을 잠근 상태에서 호출한다.
-- 1) 공개 전에 조건이 맞지 않게 된 제안을 취소한다.
-- 2) 공개된 제안이 모두 끝났으면 다음 등급을 바로 열고, 그다음 등급도 같은 시간만큼 앞당긴다.
-- 3) 응답을 기다리는 제안이 하나도 없으면 요청을 보류한다.
CREATE FUNCTION refresh_offers(p_request_id text,p_at timestamptz) RETURNS void
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE gap interval;
BEGIN
    UPDATE offers f SET response='CANCELLED',closed_at=p_at,
           cancel_reason=CASE WHEN f.match_mode='INITIAL' AND offer_overlaps(f.run_id,f.driver_id,f.vehicle_id)
                              THEN 'OVERLAP' ELSE 'INELIGIBLE' END
     WHERE f.request_id=p_request_id AND f.response='PENDING' AND f.open_at>p_at
       AND (NOT EXISTS (SELECT FROM drivers d WHERE d.driver_id=f.driver_id AND d.approval_status='APPROVED' AND d.accepting_calls)
            OR (f.match_mode='INITIAL' AND (offer_overlaps(f.run_id,f.driver_id,f.vehicle_id)
                OR p_at>lower(offer_window(f.run_id,f.driver_id)))));
    IF NOT EXISTS (SELECT FROM offers WHERE request_id=p_request_id AND response='PENDING' AND open_at<=p_at) THEN
        SELECT min(open_at)-p_at INTO gap FROM offers WHERE request_id=p_request_id AND response='PENDING';
        IF gap IS NOT NULL THEN
            UPDATE offers SET open_at=open_at-gap WHERE request_id=p_request_id AND response='PENDING';
        END IF;
    END IF;
    UPDATE requests SET status='ON_HOLD' WHERE request_id=p_request_id AND status='OFFERING'
       AND NOT EXISTS (SELECT FROM offers WHERE request_id=p_request_id AND response IN ('PENDING','ACCEPTED'));
END $$;

-- 조건을 통과한 기사 전원의 제안을 한 번에 저장한다. 발송·만료 시각은 같고 공개 시각만 등급별로 다르다.
-- A등급은 바로, 다음 등급은 앞 등급의 우선 시간이 지난 뒤 공개한다. 기사가 없는 등급의 시간은 0이다.
-- 같은 요청의 혼적 조회를 broadcast_run_id로 연결해 두면 그 기사들도 같은 일정으로 공개한다.
-- 저장 건수를 반환하고 후보가 없으면 요청을 보류한다. 한 명이라도 조건이 달라졌으면 전체를 되돌린다.
CREATE FUNCTION send_offers(p_run_id text,p_expires_at timestamptz,p_offered_at timestamptz DEFAULT now(),
                            p_a_hold interval DEFAULT interval '60 seconds',p_b_hold interval DEFAULT interval '120 seconds')
RETURNS integer LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE m match_runs%ROWTYPE; q requests%ROWTYPE; fare bigint; n integer;
        has_a boolean; has_b boolean; open_b timestamptz; open_c timestamptz;
BEGIN
    SELECT * INTO STRICT m FROM match_runs WHERE run_id=p_run_id;
    IF m.match_mode<>'INITIAL' THEN RAISE EXCEPTION 'INITIAL_ONLY 최초 배차 조회 번호로 호출하세요.'; END IF;
    SELECT * INTO STRICT q FROM requests WHERE request_id=m.request_id FOR UPDATE;
    IF q.current_revision<>m.revision OR q.status NOT IN ('OPEN','OFFERING') THEN
        RAISE EXCEPTION 'STALE_REQUEST 이미 배차됐거나 조건이 달라진 요청입니다.';
    END IF;
    IF EXISTS (SELECT FROM offers WHERE request_id=m.request_id AND response='PENDING') THEN
        RAISE EXCEPTION 'ALREADY_OFFERING 이미 기사에게 공개 중인 요청입니다.';
    END IF;
    IF EXISTS (SELECT FROM match_runs x JOIN match_candidates c ON c.run_id=x.run_id
                WHERE (x.run_id=p_run_id OR x.broadcast_run_id=p_run_id) AND c.eligible
                  AND ((m.policy='SCORE')<>(c.grade IS NOT NULL)
                       OR (c.driver_state='CONSOLIDATION')<>(x.match_mode='ADD_ON'))) THEN
        RAISE EXCEPTION 'GRADE_MISMATCH 점수식은 모든 후보에 등급이 필요하고, 다른 정책에는 등급이 없어야 합니다. 혼적 상태는 혼적 조회에만 씁니다.';
    END IF;
    IF EXISTS (WITH g AS (SELECT c.grade,c.model_score FROM match_runs x JOIN match_candidates c ON c.run_id=x.run_id
                           WHERE (x.run_id=p_run_id OR x.broadcast_run_id=p_run_id) AND c.eligible AND c.grade IS NOT NULL)
               SELECT FROM g hi JOIN g lo ON hi.grade<lo.grade AND hi.model_score<=lo.model_score) THEN
        RAISE EXCEPTION 'GRADE_ORDER 높은 등급의 점수가 낮은 등급보다 높아야 합니다.';
    END IF;
    SELECT bool_or(c.grade='A'),bool_or(c.grade='B') INTO has_a,has_b
      FROM match_runs x JOIN match_candidates c ON c.run_id=x.run_id
     WHERE (x.run_id=p_run_id OR x.broadcast_run_id=p_run_id) AND c.eligible;
    open_b:=p_offered_at+CASE WHEN has_a THEN p_a_hold ELSE interval '0' END;
    open_c:=open_b+CASE WHEN has_b THEN p_b_hold ELSE interval '0' END;
    SELECT fare_krw INTO fare FROM request_revisions WHERE request_id=m.request_id AND revision=m.revision;
    INSERT INTO offers(offer_id,run_id,request_id,revision,driver_id,vehicle_id,match_mode,data_mode,
                       route_candidate_id,trip_id,base_route_revision,offered_krw,offered_at,open_at,expires_at)
    SELECT c.run_id||':'||c.driver_id,c.run_id,m.request_id,m.revision,c.driver_id,c.vehicle_id,x.match_mode,m.data_mode,
           c.route_candidate_id,rc.trip_id,rc.base_route_revision,fare,p_offered_at,
           CASE c.grade WHEN 'B' THEN open_b WHEN 'C' THEN open_c ELSE p_offered_at END,p_expires_at
      FROM match_runs x JOIN match_candidates c ON c.run_id=x.run_id
      LEFT JOIN route_candidates rc ON rc.route_candidate_id=c.route_candidate_id
     WHERE (x.run_id=p_run_id OR x.broadcast_run_id=p_run_id) AND c.eligible
     ORDER BY c.model_score DESC NULLS LAST,c.rank,c.driver_id;
    GET DIAGNOSTICS n=ROW_COUNT;
    UPDATE requests SET status=CASE WHEN n>0 THEN 'OFFERING' ELSE 'ON_HOLD' END
     WHERE request_id=m.request_id AND (n>0 OR status='OPEN');
    RETURN n;
END $$;

-- 기사 응답. 요청 → 제안 → 기사 순서로 잠근다. 먼저 커밋한 수락만 확정되고 늦은 수락에는 TAKEN을 반환한다.
-- 반환값: ACCEPTED, REJECTED, ALREADY_ACCEPTED(기존 배차 번호 포함), EXPIRED, NOT_OPEN(공개 전), 또는 offers.cancel_reason의 값.
-- ACCEPTED를 받으면 같은 트랜잭션에서 운행과 배차까지 저장해야 커밋된다.
-- p_at은 시연용이다. 실제 자료는 DB 시각을 사용한다.
CREATE FUNCTION respond_offer(p_offer_id text,p_driver_id text,p_response text,p_at timestamptz DEFAULT clock_timestamp())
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
    IF p_response='ACCEPTED' THEN PERFORM 1 FROM drivers WHERE driver_id=o.driver_id FOR NO KEY UPDATE; END IF;
    IF p_response='ACCEPTED' AND o.match_mode='INITIAL' AND offer_overlaps(o.run_id,o.driver_id,o.vehicle_id) THEN
        UPDATE offers SET response='CANCELLED',cancel_reason='OVERLAP',closed_at=at_time WHERE offer_id=p_offer_id;
        PERFORM refresh_offers(rid,at_time);
        RETURN QUERY SELECT 'OVERLAP'::text,NULL::text; RETURN;
    END IF;
    UPDATE offers SET response=p_response,responded_at=at_time WHERE offer_id=p_offer_id;
    IF p_response='REJECTED' THEN PERFORM refresh_offers(rid,at_time); END IF;
    RETURN QUERY SELECT p_response,NULL::text;
END $$;

-- 만료된 제안을 닫고, 공개를 기다리는 요청을 refresh_offers로 정리한다. 확인한 요청 수를 반환한다.
-- 공개 여부는 open_at으로 정해지므로 이 함수가 늦게 실행돼도 예정된 공개와 수락은 늦어지지 않는다.
-- 다른 배차와 겹쳐 제안이 모두 취소된 요청도 여기서 보류로 바뀐다. 처리 중인 요청은 다음 호출로 넘긴다.
CREATE FUNCTION expire_offers(p_as_of timestamptz DEFAULT clock_timestamp()) RETURNS integer
LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE x record; n integer:=0;
BEGIN
    FOR x IN SELECT q.request_id FROM requests q WHERE q.status='OFFERING' AND (
                 EXISTS (SELECT FROM offers f WHERE f.request_id=q.request_id AND f.response='PENDING'
                              AND (f.expires_at<=p_as_of OR f.open_at>p_as_of))
                 OR NOT EXISTS (SELECT FROM offers f WHERE f.request_id=q.request_id AND f.response IN ('PENDING','ACCEPTED')))
              FOR UPDATE OF q SKIP LOCKED
    LOOP
        UPDATE offers SET response='EXPIRED'
         WHERE request_id=x.request_id AND response='PENDING' AND expires_at<=p_as_of;
        PERFORM refresh_offers(x.request_id,p_as_of);
        n:=n+1;
    END LOOP;
    RETURN n;
END $$;

CREATE FUNCTION check_after_service() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE done_at timestamptz; mode_value text;
BEGIN
    SELECT a.completed_at,r.data_mode INTO STRICT done_at,mode_value
      FROM assignments a JOIN requests r USING(request_id) WHERE a.assignment_id=NEW.assignment_id;
    IF TG_TABLE_NAME='reviews' THEN
        IF done_at IS NULL OR NEW.created_at<done_at THEN RAISE EXCEPTION 'NOT_COMPLETED 운송 완료 후 후기를 남기세요.'; END IF;
    ELSIF NEW.data_mode<>mode_value THEN RAISE EXCEPTION 'DATA_MODE_MISMATCH';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER review_check BEFORE INSERT OR UPDATE ON reviews FOR EACH ROW EXECUTE FUNCTION check_after_service();
CREATE TRIGGER event_check BEFORE INSERT OR UPDATE ON transport_events FOR EACH ROW EXECUTE FUNCTION check_after_service();
CREATE TRIGGER settlement_check BEFORE INSERT OR UPDATE ON settlements FOR EACH ROW EXECUTE FUNCTION check_after_service();

-- H-2. 계약, 추가 비용, 정산
-- 확정된 요청 차수와 제안에서 계약 조건을 복사한다. 사람이 다시 입력하지 않는다.
CREATE FUNCTION contract_terms(p_assignment_id text) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=freight,pg_catalog AS $$
    SELECT jsonb_build_object(
        'request_id',r.request_id,'request_revision',r.revision,
        'shipper',jsonb_build_object('name',s.display_name,'contact_name',s.contact_name,'phone',s.contact_phone),
        'loading_requester',jsonb_build_object('name',COALESCE(r.loading_requester_name,s.display_name),
            'phone',CASE WHEN r.loading_requester_name IS NULL THEN s.contact_phone ELSE r.loading_requester_phone END),
        'driver',jsonb_build_object('name',d.display_name,'phone',d.contact_phone),
        'vehicle',jsonb_build_object('plate_no',v.plate_no,'vehicle_type',v.vehicle_type,'body_type',v.body_type,'capacity_kg',v.capacity_kg),
        'cargo',(SELECT jsonb_agg(jsonb_build_object('category',i.cargo_category,'quantity',i.quantity,'weight_kg',i.weight_kg,
                    'volume_m3',i.volume_m3,'length_m',i.length_m,'width_m',i.width_m,'height_m',i.height_m) ORDER BY i.cargo_item_id)
                 FROM cargo_items i WHERE i.request_id=r.request_id AND i.revision=r.revision),
        'origin',jsonb_build_object('name',oh.name,'address',oh.address),
        'destination',jsonb_build_object('name',dh.name,'address',dh.address),
        'pickup_at',r.selected_pickup_at,'pickup_latest_at',r.latest_at,
        'expected_dropoff_at',r.selected_pickup_at+make_interval(mins=>r.load_min+r.drive_min+r.unload_min),
        'delivery_deadline_at',r.delivery_deadline_at,'allow_consolidation',r.allow_consolidation,
        'fare_krw',o.offered_krw,'extra_cost_rule','화주가 승인한 추가 비용만 정산액에 더한다.')
      FROM assignments b JOIN offers o USING(offer_id)
      JOIN request_revisions r ON (r.request_id,r.revision)=(b.request_id,b.request_revision)
      JOIN requests q ON q.request_id=b.request_id JOIN shippers s ON s.shipper_id=q.shipper_id
      JOIN drivers d ON d.driver_id=b.driver_id JOIN vehicles v ON v.vehicle_id=b.vehicle_id
      JOIN hubs oh ON oh.hub_id=r.origin_hub_id JOIN hubs dh ON dh.hub_id=r.destination_hub_id
     WHERE b.assignment_id=p_assignment_id
$$;

-- 새 버전을 넣으면 앞 버전은 SUPERSEDED로 보존된다. 해시값은 DB가 계산한다.
CREATE FUNCTION prepare_contract() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE last_version integer;
BEGIN
    PERFORM 1 FROM assignments WHERE assignment_id=NEW.assignment_id FOR UPDATE;
    SELECT COALESCE(max(version),0) INTO last_version FROM contracts WHERE assignment_id=NEW.assignment_id;
    IF NEW.version<>last_version+1 OR NEW.status<>'PENDING_SIGN' THEN
        RAISE EXCEPTION 'CONTRACT_VERSION 서명 대기 상태의 다음 버전 %을 만드세요.',last_version+1;
    END IF;
    IF EXISTS (SELECT FROM settlements WHERE assignment_id=NEW.assignment_id AND status='COMPLETED') THEN
        RAISE EXCEPTION 'SETTLED 정산을 마친 계약은 바꿀 수 없습니다.';
    END IF;
    NEW.content_sha256:=encode(sha256(convert_to(jsonb_build_object('terms',NEW.terms,'fare',NEW.contract_fare_krw,
        'payment_due_on',NEW.payment_due_on,'template',NEW.template_version,'version',NEW.version)::text,'UTF8')),'hex');
    UPDATE contracts SET status='SUPERSEDED' WHERE assignment_id=NEW.assignment_id AND status<>'SUPERSEDED';
    RETURN NEW;
END $$;
CREATE TRIGGER contract_prepare BEFORE INSERT ON contracts FOR EACH ROW EXECUTE FUNCTION prepare_contract();

CREATE FUNCTION guard_contract() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
BEGIN
    IF TG_OP='DELETE' THEN RAISE EXCEPTION 'CONTRACT_IMMUTABLE 계약서를 지울 수 없습니다.'; END IF;
    IF (to_jsonb(NEW)-'status') IS DISTINCT FROM (to_jsonb(OLD)-'status') THEN
        RAISE EXCEPTION 'CONTRACT_IMMUTABLE 계약 내용을 고치지 말고 새 버전을 만드세요.';
    END IF;
    IF NEW.status=OLD.status OR (NEW.status='SUPERSEDED' AND OLD.status IN ('PENDING_SIGN','SIGNED'))
       OR (OLD.status='PENDING_SIGN' AND NEW.status='SIGNED'
           AND (SELECT count(*) FROM contract_signatures WHERE contract_id=OLD.contract_id)=2) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'CONTRACT_STATUS 허용하지 않는 계약 상태 변경입니다.';
END $$;
CREATE TRIGGER contract_guard BEFORE UPDATE OR DELETE ON contracts FOR EACH ROW EXECUTE FUNCTION guard_contract();

-- 배차와 계약서 1버전을 같은 트랜잭션에서 만든다.
CREATE FUNCTION create_first_contract() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
BEGIN
    INSERT INTO contracts(contract_id,assignment_id,version,terms,contract_fare_krw,payment_due_on)
    SELECT NEW.assignment_id||':c1',NEW.assignment_id,1,contract_terms(NEW.assignment_id),o.offered_krw,r.payment_due_on
      FROM offers o JOIN request_revisions r ON (r.request_id,r.revision)=(o.request_id,o.revision)
     WHERE o.offer_id=NEW.offer_id;
    RETURN NULL;
END $$;
CREATE TRIGGER assignment_contract AFTER INSERT ON assignments FOR EACH ROW EXECUTE FUNCTION create_first_contract();

CREATE FUNCTION check_signature() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE c contracts%ROWTYPE; expected text;
BEGIN
    IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'SIGNATURE_IMMUTABLE 서명 기록은 고치거나 지울 수 없습니다.'; END IF;
    SELECT * INTO STRICT c FROM contracts WHERE contract_id=NEW.contract_id FOR UPDATE;
    IF c.status<>'PENDING_SIGN' OR NEW.content_sha256 IS DISTINCT FROM c.content_sha256 THEN
        RAISE EXCEPTION 'STALE_CONTRACT 최신 계약서를 확인한 뒤 서명하세요.';
    END IF;
    SELECT CASE NEW.signer_role WHEN 'SHIPPER' THEN s.account_id ELSE d.account_id END INTO expected
      FROM assignments b JOIN requests q USING(request_id) JOIN shippers s ON s.shipper_id=q.shipper_id
      JOIN drivers d ON d.driver_id=b.driver_id WHERE b.assignment_id=c.assignment_id;
    IF expected IS DISTINCT FROM NEW.signer_account_id THEN
        RAISE EXCEPTION 'SIGNER_MISMATCH 계약 당사자의 계정으로 서명하세요.';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER signature_check BEFORE INSERT OR UPDATE OR DELETE ON contract_signatures
    FOR EACH ROW EXECUTE FUNCTION check_signature();
CREATE FUNCTION finish_signing() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
BEGIN
    IF (SELECT count(*) FROM contract_signatures WHERE contract_id=NEW.contract_id)=2 THEN
        UPDATE contracts SET status='SIGNED' WHERE contract_id=NEW.contract_id AND status='PENDING_SIGN';
    END IF;
    RETURN NULL;
END $$;
CREATE TRIGGER signature_finish AFTER INSERT ON contract_signatures FOR EACH ROW EXECUTE FUNCTION finish_signing();

-- 양쪽이 서명하기 전에는 상차 이후의 운송 기록을 받지 않는다. 혼적 운행은 화물마다 해당 계약을 확인한다.
CREATE FUNCTION check_loading() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM contracts WHERE assignment_id=NEW.assignment_id AND status='SIGNED') THEN
        RAISE EXCEPTION 'CONTRACT_NOT_SIGNED 화주와 기사가 모두 서명해야 상차를 완료할 수 있습니다.';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER loading_check BEFORE INSERT ON transport_events FOR EACH ROW
    WHEN (NEW.event_type IN ('LOADED','IN_TRANSIT','COMPLETED')) EXECUTE FUNCTION check_loading();

-- 참고 운임 = 전체 거리 × 해당 거리 구간의 km당 금액. 기준이 없으면 NULL을 반환한다.
CREATE FUNCTION reference_fare(p_rule_version text,p_vehicle_type text,p_route_km numeric,p_on date DEFAULT current_date)
RETURNS bigint LANGUAGE sql STABLE SET search_path=freight,pg_catalog AS $$
    SELECT round(p_route_km*f.krw_per_km)::bigint FROM fare_rules f
     WHERE f.rule_version=p_rule_version AND f.vehicle_type=p_vehicle_type
       AND p_route_km>f.over_km AND (f.up_to_km IS NULL OR p_route_km<=f.up_to_km)
       AND p_on>=f.valid_from AND (f.valid_to IS NULL OR p_on<=f.valid_to)
$$;

-- 정산액 = 서명된 계약 운임 + 승인된 추가 비용
CREATE FUNCTION settlement_amount(p_assignment_id text) RETURNS bigint
LANGUAGE sql STABLE SET search_path=freight,pg_catalog AS $$
    SELECT (c.contract_fare_krw+COALESCE((SELECT sum(f.amount_krw) FROM fare_items f
             WHERE f.assignment_id=p_assignment_id AND f.status='APPROVED'),0))::bigint
      FROM contracts c WHERE c.assignment_id=p_assignment_id AND c.status='SIGNED'
$$;
CREATE FUNCTION check_settlement() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE expected bigint:=settlement_amount(NEW.assignment_id);
BEGIN
    IF expected IS NULL THEN RAISE EXCEPTION 'CONTRACT_NOT_SIGNED 서명된 계약이 있어야 정산할 수 있습니다.'; END IF;
    IF NEW.amount_krw IS NULL THEN NEW.amount_krw:=expected;
    ELSIF NEW.amount_krw<>expected THEN
        RAISE EXCEPTION 'SETTLEMENT_MISMATCH 정산액은 계약 운임과 승인된 추가 비용의 합 %원이어야 합니다.',expected;
    END IF;
    IF NEW.status='COMPLETED' AND EXISTS (SELECT FROM fare_items WHERE assignment_id=NEW.assignment_id AND status='PENDING') THEN
        RAISE EXCEPTION 'FARE_ITEM_PENDING 승인 대기 중인 추가 비용을 먼저 처리하세요.';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER settlement_amount_check BEFORE INSERT OR UPDATE ON settlements
    FOR EACH ROW EXECUTE FUNCTION check_settlement();

CREATE FUNCTION guard_fare_item() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
BEGIN
    IF TG_OP='DELETE' THEN RAISE EXCEPTION 'FARE_ITEM_IMMUTABLE 추가 비용 기록은 지울 수 없습니다.'; END IF;
    PERFORM 1 FROM assignments WHERE assignment_id=NEW.assignment_id FOR UPDATE;
    IF EXISTS (SELECT FROM settlements WHERE assignment_id=NEW.assignment_id AND status='COMPLETED') THEN
        RAISE EXCEPTION 'SETTLED 정산을 마친 배차입니다.';
    END IF;
    IF TG_OP='INSERT' THEN
        IF NEW.status<>'PENDING' THEN RAISE EXCEPTION 'PENDING_REQUIRED 추가 비용은 승인 대기로 등록하세요.'; END IF;
    ELSIF OLD.status<>'PENDING' OR (to_jsonb(NEW)-ARRAY['status','decided_at','reject_reason'])
          IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['status','decided_at','reject_reason']) THEN
        RAISE EXCEPTION 'FARE_ITEM_IMMUTABLE 승인 또는 반려한 비용이나 등록 내용은 바꿀 수 없습니다.';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER fare_item_guard BEFORE INSERT OR UPDATE OR DELETE ON fare_items
    FOR EACH ROW EXECUTE FUNCTION guard_fare_item();
CREATE FUNCTION refresh_settlement() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
BEGIN
    UPDATE settlements SET amount_krw=settlement_amount(NEW.assignment_id)
     WHERE assignment_id=NEW.assignment_id AND status='PENDING';
    RETURN NULL;
END $$;
CREATE TRIGGER fare_item_settle AFTER UPDATE ON fare_items FOR EACH ROW
    WHEN (NEW.status='APPROVED') EXECUTE FUNCTION refresh_settlement();

-- I. 구간별 적재량. 품목 총중량과 별도로, 주문 한 건의 중량을 한 번만 더한다.
-- 작업 순서에 따른 누적량도 검사하므로 중간 상차가 순간적으로 한도를 넘으면 확정할 수 없다.
CREATE VIEW v_action_loads AS
SELECT s.trip_id,s.route_revision,s.stop_seq,s.stop_id,a.action_seq,a.request_id,a.action_type,
       sum(CASE WHEN a.action_type='PICKUP' THEN r.weight_kg ELSE -r.weight_kg END) OVER w AS weight_after_kg,
       sum(CASE WHEN a.action_type='PICKUP' THEN r.volume_m3 ELSE -r.volume_m3 END) OVER w AS volume_after_m3,
       sum(CASE WHEN r.volume_m3 IS NOT NULL THEN 0 WHEN a.action_type='PICKUP' THEN 1 ELSE -1 END) OVER w AS unknown_volumes
FROM trip_stops s JOIN trip_stop_actions a USING (trip_id,route_revision,stop_id)
JOIN trip_orders o USING (trip_id,request_id)
JOIN request_revisions r ON (r.request_id,r.revision)=(o.request_id,o.request_revision)
WINDOW w AS (PARTITION BY s.trip_id,s.route_revision ORDER BY s.stop_seq,a.action_seq ROWS UNBOUNDED PRECEDING);

CREATE VIEW v_expected_segments AS
SELECT s.trip_id,s.route_revision,s.stop_seq AS segment_seq,
       s.stop_id AS from_stop_id,n.stop_id AS to_stop_id,
       COALESCE(x.weight_after_kg,0) AS loaded_weight_kg,
       v.capacity_kg-COALESCE(x.weight_after_kg,0) AS remaining_capacity_kg,
       CASE WHEN COALESCE(x.unknown_volumes,0)=0 AND v.capacity_volume_m3 IS NOT NULL
            THEN COALESCE(x.volume_after_m3,0) END AS loaded_volume_m3,
       CASE WHEN COALESCE(x.unknown_volumes,0)=0 AND v.capacity_volume_m3 IS NOT NULL
            THEN v.capacity_volume_m3-COALESCE(x.volume_after_m3,0) END AS remaining_volume_m3
FROM trip_stops s
JOIN trip_stops n ON (n.trip_id,n.route_revision,n.stop_seq)=(s.trip_id,s.route_revision,s.stop_seq+1)
JOIN trips t ON t.trip_id=s.trip_id JOIN vehicles v ON v.vehicle_id=t.vehicle_id
LEFT JOIN LATERAL (
    SELECT al.* FROM v_action_loads al
    WHERE al.trip_id=s.trip_id AND al.route_revision=s.route_revision AND al.stop_seq<=s.stop_seq
    ORDER BY al.stop_seq DESC,al.action_seq DESC LIMIT 1
) x ON true;

CREATE FUNCTION write_segment_loads() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE x v_expected_segments%ROWTYPE;
BEGIN
    SELECT * INTO STRICT x FROM v_expected_segments
     WHERE trip_id=NEW.trip_id AND route_revision=NEW.route_revision AND segment_seq=NEW.segment_seq;
    IF x.remaining_capacity_kg<0 OR x.loaded_weight_kg<0 THEN
        RAISE EXCEPTION 'SEGMENT_CAPACITY 구간 %에서 한도 초과 또는 음수 적재',NEW.segment_seq;
    END IF;
    IF x.remaining_volume_m3<0 OR x.loaded_volume_m3<0 THEN RAISE EXCEPTION 'SEGMENT_VOLUME'; END IF;
    IF (NEW.loaded_weight_kg IS NOT NULL AND NEW.loaded_weight_kg<>x.loaded_weight_kg)
       OR (NEW.remaining_capacity_kg IS NOT NULL AND NEW.remaining_capacity_kg<>x.remaining_capacity_kg)
       OR (NEW.loaded_volume_m3 IS NOT NULL AND NEW.loaded_volume_m3 IS DISTINCT FROM x.loaded_volume_m3)
       OR (NEW.remaining_volume_m3 IS NOT NULL AND NEW.remaining_volume_m3 IS DISTINCT FROM x.remaining_volume_m3) THEN
        RAISE EXCEPTION 'SEGMENT_LOAD_MISMATCH 작업 순서와 적재량이 다릅니다.';
    END IF;
    NEW.loaded_weight_kg:=x.loaded_weight_kg;
    NEW.remaining_capacity_kg:=x.remaining_capacity_kg;
    NEW.loaded_volume_m3:=x.loaded_volume_m3;
    NEW.remaining_volume_m3:=x.remaining_volume_m3;
    RETURN NEW;
END $$;
CREATE TRIGGER segment_loads BEFORE INSERT OR UPDATE ON trip_segments
    FOR EACH ROW EXECUTE FUNCTION write_segment_loads();

-- 확정한 계획은 수정할 수 없다. 방문 실적은 최초 한 번 기록할 수 있다.
CREATE FUNCTION guard_route_rows() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE locked boolean;
BEGIN
    IF TG_OP='UPDATE' AND (NEW.trip_id,NEW.route_revision)<>(OLD.trip_id,OLD.route_revision) THEN
        RAISE EXCEPTION 'ROUTE_KEY_IMMUTABLE';
    END IF;
    SELECT confirmed INTO STRICT locked FROM route_revisions
     WHERE trip_id=COALESCE(NEW.trip_id,OLD.trip_id) AND route_revision=COALESCE(NEW.route_revision,OLD.route_revision) FOR UPDATE;
    IF locked THEN
        IF TG_TABLE_NAME='trip_stops' AND TG_OP='UPDATE' THEN
            IF (to_jsonb(NEW)-ARRAY['actual_arrival_at','actual_departure_at'])=(to_jsonb(OLD)-ARRAY['actual_arrival_at','actual_departure_at'])
               AND (OLD.actual_arrival_at IS NULL OR OLD.actual_arrival_at IS NOT DISTINCT FROM NEW.actual_arrival_at)
               AND (OLD.actual_departure_at IS NULL OR OLD.actual_departure_at IS NOT DISTINCT FROM NEW.actual_departure_at) THEN
                RETURN NEW;
            END IF;
        END IF;
        RAISE EXCEPTION 'CONFIRMED_ROUTE 현재 계획은 수정하지 말고 다음 차수를 만드세요.';
    END IF;
    RETURN COALESCE(NEW,OLD);
END $$;
CREATE TRIGGER guard_stop BEFORE INSERT OR UPDATE OR DELETE ON trip_stops FOR EACH ROW EXECUTE FUNCTION guard_route_rows();
CREATE TRIGGER guard_action BEFORE INSERT OR UPDATE OR DELETE ON trip_stop_actions FOR EACH ROW EXECUTE FUNCTION guard_route_rows();
CREATE TRIGGER guard_segment BEFORE INSERT OR UPDATE OR DELETE ON trip_segments FOR EACH ROW EXECUTE FUNCTION guard_route_rows();

-- 경로 확정 시 주문별 상하차 위치, 시간, 누락 구간, 중량과 부피, 혼적 규칙을 검증한다.
CREATE FUNCTION confirm_route() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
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
            SELECT x.request_id,i.cargo_category,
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
          AND k.cargo_category_a=least(a.cargo_category COLLATE "C",b.cargo_category COLLATE "C")
          AND k.cargo_category_b=greatest(a.cargo_category COLLATE "C",b.cargo_category COLLATE "C")
        WHERE k.decision IS DISTINCT FROM 'ALLOW'
    ) THEN RAISE EXCEPTION 'CARGO_INCOMPATIBLE 혼적 금지 또는 미확인 규칙입니다.'; END IF;
    UPDATE trips SET current_route_revision=rev WHERE trip_id=tid;
    RETURN NEW;
END $$;
CREATE TRIGGER route_check BEFORE INSERT OR UPDATE ON route_revisions
    FOR EACH ROW EXECUTE FUNCTION confirm_route();

-- 과거 경로로의 포인터 되돌림을 막는다. 최종 차수와 예약 시간은 커밋할 때 확인한다.
CREATE FUNCTION verify_current_trip() RETURNS trigger LANGUAGE plpgsql SET search_path=freight,pg_catalog AS $$
DECLARE t trips%ROWTYPE;
BEGIN
    SELECT * INTO t FROM trips WHERE trip_id=NEW.trip_id;
    IF NOT FOUND THEN RETURN NULL; END IF;
    IF t.current_route_revision IS DISTINCT FROM
        (SELECT max(route_revision) FROM route_revisions WHERE trip_id=t.trip_id AND confirmed)
       OR EXISTS (SELECT FROM trip_stops s WHERE s.trip_id=t.trip_id AND s.route_revision=t.current_route_revision
                  AND (s.planned_arrival_at<t.reserved_from OR s.planned_departure_at>t.reserved_to)) THEN
        RAISE EXCEPTION 'CURRENT_ROUTE 최신 확정 경로와 운행 예약 시간을 확인하세요.';
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER verify_trip AFTER INSERT OR UPDATE ON trips
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION verify_current_trip();

-- J. 조회용 뷰. 화면 노출, 미발송, 대기, 만료, 취소(다른 기사가 먼저 수락한 경우 포함)는 거절로 집계하지 않는다.
CREATE VIEW v_trip_loads AS
SELECT t.trip_id,t.driver_id,t.vehicle_id,g.route_revision,g.segment_seq,
       h1.name AS from_hub,h2.name AS to_hub,g.segment_km,g.segment_min,
       g.loaded_weight_kg,g.remaining_capacity_kg,g.loaded_volume_m3,g.remaining_volume_m3,
       round(g.loaded_weight_kg::numeric/NULLIF(g.loaded_weight_kg+g.remaining_capacity_kg,0),4) AS load_ratio
FROM trips t JOIN trip_segments g ON (g.trip_id,g.route_revision)=(t.trip_id,t.current_route_revision)
JOIN trip_stops s ON s.stop_id=g.from_stop_id JOIN trip_stops e ON e.stop_id=g.to_stop_id
JOIN hubs h1 ON h1.hub_id=s.hub_id JOIN hubs h2 ON h2.hub_id=e.hub_id;

CREATE VIEW v_add_on_ranking AS
SELECT rc.*,
       row_number() OVER (PARTITION BY rc.run_id,rc.driver_id ORDER BY
          rc.additional_profit_krw DESC,rc.detour_min,rc.route_candidate_id) AS route_rank
FROM route_candidates rc JOIN trips t ON t.trip_id=rc.trip_id
JOIN match_runs m ON m.run_id=rc.run_id JOIN requests q ON q.request_id=m.request_id
WHERE rc.eligible AND rc.base_route_revision=t.current_route_revision AND t.status<>'COMPLETED'
  AND m.match_mode='ADD_ON' AND q.current_revision=m.revision AND q.status IN ('OPEN','OFFERING');

-- 한 운행에 함께 실을 수 있는 모집 중(OPEN) 요청을 순수익순으로 보여 준다. v_add_on_ranking은 요청 하나 안에서 경로 대안의 순위다.
-- 요청마다 가장 최근 조회의 최선 경로 하나만 사용한다. 최근 조회에서 부적격이면 이전 조회로 되돌아가지 않는다.
CREATE VIEW v_trip_add_on_ranking AS
WITH latest AS (
    SELECT rc.*,m.request_id,
           row_number() OVER (PARTITION BY rc.trip_id,m.request_id ORDER BY m.evaluated_at DESC,m.run_id DESC,
               rc.eligible DESC,rc.additional_profit_krw DESC NULLS LAST,rc.detour_min,rc.route_candidate_id) AS pick
      FROM route_candidates rc JOIN match_runs m ON m.run_id=rc.run_id JOIN trips t ON t.trip_id=rc.trip_id
      JOIN requests q ON q.request_id=m.request_id
     WHERE m.match_mode='ADD_ON' AND rc.base_route_revision=t.current_route_revision AND t.status='PLANNED'
       AND q.current_revision=m.revision AND q.status='OPEN' AND m.broadcast_run_id IS NULL
)
SELECT trip_id,driver_id,request_id,run_id,route_candidate_id,match_type,additional_fare_krw,additional_cost_krw,
       additional_profit_krw,detour_min,delivery_slack_min,
       row_number() OVER (PARTITION BY trip_id ORDER BY additional_profit_krw DESC,detour_min,request_id) AS trip_rank
  FROM latest WHERE pick=1 AND eligible;

-- 기사 상태. 콜 받기를 껐으면 OFF, 운송 중이면 DRIVING, 예정된 운행이 있으면 RESERVED, 그 외에는 READY다.
CREATE VIEW v_driver_status AS
SELECT d.driver_id,CASE
         WHEN NOT d.accepting_calls THEN 'OFF'
         WHEN EXISTS (SELECT FROM trips t WHERE t.driver_id=d.driver_id AND (t.status='IN_TRANSIT'
              OR (t.status='PLANNED' AND EXISTS (SELECT FROM assignments b JOIN transport_events e USING(assignment_id)
                                                 WHERE b.trip_id=t.trip_id AND e.event_type='LOADED')))) THEN 'DRIVING'
         WHEN EXISTS (SELECT FROM trips t WHERE t.driver_id=d.driver_id AND t.status='PLANNED') THEN 'RESERVED'
         ELSE 'READY' END AS status
  FROM drivers d;

-- 기사 화면. 공개된 제안만 점수순으로 보여 준다. 공개되기 전에 마감된 제안은 나타나지 않는다.
-- 점수와 등급 대신 추천 이유와 우선 공개 종료 시각(priority_until)을 반환한다. 우선 공개가 아니면 NULL이다.
CREATE FUNCTION driver_offers(p_driver_id text,p_as_of timestamptz DEFAULT clock_timestamp())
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
     WHERE o.driver_id=p_driver_id AND o.open_at<=p_as_of AND (o.closed_at IS NULL OR o.closed_at>=o.open_at)
$$;

-- 화주 화면. 한 번의 발송에서 등급별 공개 시각과 응답 현황을 보여 준다. 함께 공개한 혼적 조회도 합친다.
CREATE VIEW v_request_offer_summary AS
SELECT o.request_id,o.revision,COALESCE(m.broadcast_run_id,o.run_id) AS run_id,
       min(o.offered_at) AS offered_at,min(o.expires_at) AS expires_at,count(*) AS sent_count,
       min(o.open_at) FILTER (WHERE c.grade='A') AS a_open_at,
       min(o.open_at) FILTER (WHERE c.grade='B') AS b_open_at,
       min(o.open_at) FILTER (WHERE c.grade='C') AS c_open_at,
       count(*) FILTER (WHERE o.response='PENDING') AS pending_count,
       count(*) FILTER (WHERE o.response='REJECTED') AS rejected_count,
       count(*) FILTER (WHERE o.response='EXPIRED') AS expired_count,
       count(*) FILTER (WHERE o.response='CANCELLED') AS cancelled_count,
       count(*) FILTER (WHERE o.closed_at<o.open_at) AS never_opened_count,
       max(o.driver_id) FILTER (WHERE o.response='ACCEPTED') AS accepted_driver_id
  FROM offers o JOIN match_runs m ON m.run_id=o.run_id
  JOIN match_candidates c ON c.run_id=o.run_id AND c.driver_id=o.driver_id
 GROUP BY o.request_id,o.revision,COALESCE(m.broadcast_run_id,o.run_id);

-- 학습 뷰는 O절에서 정의한다.

-- K. DB 도구에서 볼 수 있는 한글 설명
COMMENT ON TABLE shippers IS '화주 정보 · 화주 한 명 또는 업체 한 곳';
COMMENT ON TABLE drivers IS '차주 정보 · 운송 기사 한 명';
COMMENT ON TABLE vehicles IS '차량 정보 · 화물차 한 대';
COMMENT ON TABLE driver_availability IS '운행 가능 일정 · 기사와 차량이 특정 노선을 운행할 수 있는 시간대 한 건';
COMMENT ON TABLE requests IS '운송 요청 · 화주의 주문 한 건';
COMMENT ON TABLE request_revisions IS '요청 조건 이력 · 주문 조건 한 차수';
COMMENT ON TABLE cargo_items IS '화물 품목 · 해당 요청 차수에 포함된 품목 한 종류';
COMMENT ON TABLE hubs IS '상하차 거점 · 화물을 싣거나 내릴 수 있는 장소 한 곳';
COMMENT ON TABLE sources IS '자료 출처 · 수집한 파일 또는 좌표 자료 한 버전';
COMMENT ON TABLE hub_sources IS '거점별 원본 기록 · 거점과 원본 자료를 연결한 기록 한 건';
COMMENT ON TABLE match_runs IS '매칭 실행 이력 · 요청 차수와 시각별 후보 조회 한 번';
COMMENT ON TABLE match_candidates IS '기사별 매칭 후보 · 한 번의 조회에서 평가한 기사 한 명';
COMMENT ON TABLE order_exposures IS '추천 노출 기록 〔선택〕 · 기사에게 주문을 보여 준 기록 한 건';
COMMENT ON TABLE offers IS '배차 제안 · 기사 한 명에게 보낸 운송 제안 한 건. 한 조회에서 여러 명에게 보내고 등급별로 공개한다';
COMMENT ON TABLE assignments IS '확정 배차 · 기사가 수락한 운송 요청 한 건';
COMMENT ON TABLE route_candidates IS '추가 화물 경로 후보 · 화물을 추가했을 때의 경로 대안 하나';
COMMENT ON TABLE transport_events IS '운송 진행 기록 · 운송 상태나 위치 기록 한 건';
COMMENT ON TABLE settlements IS '운임 정산 · 배차별 정산 한 건';
COMMENT ON TABLE reviews IS '운송 후기 · 화주나 기사가 남긴 평가 한 건';
COMMENT ON TABLE contracts IS '운송 계약서 · 배차 한 건의 계약서 한 버전';
COMMENT ON TABLE contract_signatures IS '계약 서명 · 계약서 한 버전에 남긴 화주 또는 기사의 서명 한 건';
COMMENT ON TABLE fare_items IS '추가 비용 · 배차에 등록한 추가 비용 한 건';
COMMENT ON TABLE delivery_proofs IS '인수증 사진 〔권장〕 · 배차에 첨부한 인수증 사진 한 건';
COMMENT ON TABLE trips IS '차량 운행 · 한 기사가 한 차량으로 수행하는 운행 한 번';
COMMENT ON TABLE trip_orders IS '운행별 주문 · 운행 한 건에 포함된 주문 한 건';
COMMENT ON TABLE route_revisions IS '경로 변경 이력 · 운행의 경로 계획 한 버전';
COMMENT ON TABLE trip_stops IS '운행 방문지 · 경로에 포함된 방문 일정 한 건';
COMMENT ON TABLE trip_stop_actions IS '방문지별 상하차 작업 · 한 주문의 상차 또는 하차 작업 한 번';
COMMENT ON TABLE trip_segments IS '운행 구간별 적재 현황 · 연속된 두 방문지 사이의 주행 한 구간';

-- L. PostGIS
-- 공간 정보와 1차 후보 탐색. DB에 PostGIS 패키지가 준비돼 있어야 한다.
-- PostGIS가 public 또는 extensions에 이미 있으면 그 위치를 유지한다.
CREATE EXTENSION IF NOT EXISTS postgis WITH SCHEMA public;
SET LOCAL search_path = freight, public, extensions;
DO $prereq$
BEGIN
    IF (SELECT count(*) FROM pg_class c JOIN pg_namespace s ON s.oid=c.relnamespace
        WHERE s.nspname='freight' AND c.relkind='r' AND c.relname IN
        ('hubs','driver_availability','transport_events','route_revisions','route_candidates','assignments'))<>6 THEN
        RAISE EXCEPTION 'freight 스키마에 v0.2 기본 테이블이 필요합니다. 새 DB는 통합본을 실행하세요.';
    END IF;
    IF to_regprocedure('st_linelocatepoint(geography,geography,boolean)') IS NULL THEN
        RAISE EXCEPTION 'geography용 ST_LineLocatePoint를 지원하는 PostGIS가 필요합니다.';
    END IF;
END $prereq$;

-- 경위도는 기존 컬럼에 입력한다. 점은 경도(X), 위도(Y) 순으로 자동 변환한다.
-- 좌표가 없으면 NULL을 유지한다. 경로 탐색에는 확인된 출입구를 우선 사용한다.
ALTER TABLE hubs
    ADD COLUMN location_geog geography(Point,4326) GENERATED ALWAYS AS
        (ST_SetSRID(ST_MakePoint(lon::float8,lat::float8),4326)::geography) STORED,
    ADD COLUMN routing_geog geography(Point,4326) GENERATED ALWAYS AS
        (CASE
           WHEN access_status='RESTRICTED' THEN NULL
           WHEN access_status='VERIFIED' THEN ST_SetSRID(ST_MakePoint(access_lon::float8,access_lat::float8),4326)::geography
           WHEN coordinate_status='VERIFIED' THEN ST_SetSRID(ST_MakePoint(lon::float8,lat::float8),4326)::geography
         END) STORED;
ALTER TABLE driver_availability
    ADD COLUMN location_geog geography(Point,4326) GENERATED ALWAYS AS
        (ST_SetSRID(ST_MakePoint(location_lon::float8,location_lat::float8),4326)::geography) STORED;
ALTER TABLE transport_events
    ADD COLUMN location_geog geography(Point,4326) GENERATED ALWAYS AS
        (ST_SetSRID(ST_MakePoint(lon::float8,lat::float8),4326)::geography) STORED;

-- 경로 제공처가 반환한 방향 있는 전체 선을 저장한다. 출발지와 도착지를 직선으로 이어 대체하지 않는다.
-- 기존 route_geometry_ref는 원본 경로의 참조용으로 유지한다. 이미 확정한 과거 경로는 덮어쓰지 않는다.
ALTER TABLE route_revisions ADD COLUMN route_geom geometry(LineString,4326),
    ADD CONSTRAINT ck_freight_line CHECK (route_geom IS NULL OR (
        NOT ST_IsEmpty(route_geom) AND ST_IsValid(route_geom) AND ST_Length(route_geom::geography)>0
        AND ST_XMin(route_geom)>=-180 AND ST_XMax(route_geom)<=180
        AND ST_YMin(route_geom)>=-90 AND ST_YMax(route_geom)<=90));
ALTER TABLE route_candidates ADD COLUMN proposed_geom geometry(LineString,4326),
    ADD CONSTRAINT ck_freight_proposed_line CHECK (proposed_geom IS NULL OR (
        NOT ST_IsEmpty(proposed_geom) AND ST_IsValid(proposed_geom) AND ST_Length(proposed_geom::geography)>0
        AND ST_XMin(proposed_geom)>=-180 AND ST_XMax(proposed_geom)<=180
        AND ST_YMin(proposed_geom)>=-90 AND ST_YMax(proposed_geom)<=90));

CREATE INDEX ix_hubs_map_gist ON hubs USING gist(location_geog);
CREATE INDEX ix_hubs_routing_gist ON hubs USING gist(routing_geog);
CREATE INDEX ix_driver_position_gist ON driver_availability USING gist(location_geog);
CREATE INDEX ix_event_position_gist ON transport_events USING gist(location_geog) WHERE event_type='LOCATION';
CREATE INDEX ix_route_line_gist ON route_revisions USING gist((route_geom::geography)) WHERE confirmed;
CREATE INDEX ix_route_proposal_gist ON route_candidates USING gist((proposed_geom::geography));
CREATE INDEX ix_location_time ON transport_events(assignment_id,occurred_at DESC) WHERE event_type='LOCATION';

COMMENT ON COLUMN hubs.location_geog IS '지도용 거점 대표 좌표. 미확인 좌표를 포함할 수 있다.';
COMMENT ON COLUMN hubs.routing_geog IS '검색용 좌표. 진입 제한은 제외하고 확인된 출입구 또는 검증된 대표점을 사용한다.';
COMMENT ON COLUMN driver_availability.location_geog IS '운행 가능 일정에 등록된 기사 위치. location_at과 함께 사용한다.';
COMMENT ON COLUMN transport_events.location_geog IS '위치 이벤트의 WGS84 좌표. 평가 시각 이후의 기록은 사용하지 않는다.';
COMMENT ON COLUMN route_revisions.route_geom IS '상차에서 하차 방향으로 이어지는 WGS84 전체 운행 선. 경로 확정 전에 입력한다.';
COMMENT ON COLUMN route_candidates.proposed_geom IS '추가 주문을 포함한 경로의 지도 표시용 선. 확정 경로와 구분한다.';

-- 최초 배차. 상차지 반경 내 승인된 기사별 가장 가까운 유효 일정을 반환한다.
-- p_radius_m은 미터, p_max_age는 GPS 기록의 최대 경과 시간이다. 두 값은 호출자가 지정한다.
-- 이 단계에서 구한 거리와 실제 도로 접근 거리는 다르다. 접근 시간·예약 충돌 등은 배차 전에 재확인한다.
CREATE FUNCTION nearby_drivers(p_request_id text,p_as_of timestamptz,p_radius_m double precision,p_max_age interval)
RETURNS TABLE (driver_id text, vehicle_id text, availability_id text, fix_at timestamptz, distance_m double precision)
LANGUAGE sql STABLE STRICT SET search_path=pg_catalog,freight,public,extensions AS $near$
    WITH ranked AS (
        SELECT d.driver_id,v.vehicle_id,a.availability_id,a.location_at,
               ST_Distance(a.location_geog,h.routing_geog) AS distance_m,
               row_number() OVER (PARTITION BY d.driver_id
                    ORDER BY ST_Distance(a.location_geog,h.routing_geog),a.location_at DESC,a.availability_id) AS rn
        FROM requests q JOIN request_revisions r ON (r.request_id,r.revision)=(q.request_id,q.current_revision)
        JOIN hubs h ON h.hub_id=r.origin_hub_id
        JOIN driver_availability a ON a.origin_hub_id=r.origin_hub_id AND a.destination_hub_id=r.destination_hub_id
        JOIN drivers d ON d.driver_id=a.driver_id JOIN vehicles v ON v.vehicle_id=a.vehicle_id
        WHERE q.request_id=p_request_id AND q.status IN ('OPEN','OFFERING') AND q.created_at<=p_as_of
          AND a.data_mode=q.data_mode AND d.approval_status='APPROVED' AND d.accepting_calls
          AND v.vehicle_type=r.required_type AND v.capacity_kg>=r.weight_kg
          AND r.selected_pickup_at>=greatest(a.available_from,p_as_of)
          AND r.selected_pickup_at + make_interval(mins=>r.load_min+r.drive_min+r.unload_min)
              <= least(a.available_to,r.delivery_deadline_at)
          AND a.location_at BETWEEN p_as_of-p_max_age AND p_as_of
          AND p_radius_m>=0 AND ST_DWithin(a.location_geog,h.routing_geog,p_radius_m)
    )
    SELECT x.driver_id,x.vehicle_id,x.availability_id,x.location_at,x.distance_m
      FROM ranked x WHERE x.rn=1 ORDER BY x.distance_m,x.driver_id;
$near$;

-- 혼적 1차 검색. 두 거점이 모두 기존 선 주변에 있고 상차가 먼저인 운행만 남긴다.
-- 운행 중에는 최신 위치와 마지막 완료 방문 중 더 진행한 쪽을 기준으로 이미 지난 상차지를 제외한다.
-- 운행 중인 차량에 유효한 위치가 없거나 위치가 경로에서 크게 벗어나면 자동 후보를 보류한다.
-- 반복·교차 노선은 투영 지점이 모호할 수 있다. 실제 도로 경로, 방문 순서, 시간과 적재량을 다시 검증한다.
CREATE FUNCTION nearby_add_on_routes(p_request_id text,p_as_of timestamptz,p_corridor_m double precision,p_max_age interval)
RETURNS TABLE (trip_id text,driver_id text,vehicle_id text,base_route_revision integer,
               pickup_gap_m double precision,dropoff_gap_m double precision,
               pickup_fraction double precision,dropoff_fraction double precision,progress_fraction double precision)
LANGUAGE sql STABLE STRICT SET search_path=pg_catalog,freight,public,extensions AS $routes$
    WITH paths AS (
        SELECT t.trip_id,t.driver_id,t.vehicle_id,t.current_route_revision AS rev,t.status,
               rr.route_geom::geography AS path,oh.routing_geog AS pickup,dh.routing_geog AS dropoff
        FROM requests q JOIN request_revisions r ON (r.request_id,r.revision)=(q.request_id,q.current_revision)
        JOIN hubs oh ON oh.hub_id=r.origin_hub_id JOIN hubs dh ON dh.hub_id=r.destination_hub_id
        JOIN route_revisions rr ON rr.confirmed AND rr.route_geom IS NOT NULL
            AND ST_DWithin(rr.route_geom::geography,oh.routing_geog,p_corridor_m)
            AND ST_DWithin(rr.route_geom::geography,dh.routing_geog,p_corridor_m)
        JOIN trips t ON (t.trip_id,t.current_route_revision)=(rr.trip_id,rr.route_revision)
        JOIN vehicles v ON v.vehicle_id=t.vehicle_id
        WHERE q.request_id=p_request_id AND q.status IN ('OPEN','OFFERING') AND q.created_at<=p_as_of
          AND q.data_mode=t.data_mode AND t.status IN ('PLANNED','IN_TRANSIT') AND t.reserved_to>p_as_of
          AND r.allow_consolidation AND r.latest_at>=p_as_of AND p_corridor_m>=0
          AND r.required_type=v.vehicle_type AND r.weight_kg<=v.capacity_kg
          AND NOT EXISTS (
              SELECT FROM trip_orders z JOIN request_revisions old_req
              ON (old_req.request_id,old_req.revision)=(z.request_id,z.request_revision)
              WHERE z.trip_id=t.trip_id AND NOT old_req.allow_consolidation)
    ), projected AS (
        SELECT p.*,ST_LineLocatePoint(p.path,p.pickup) AS pick_pos,ST_LineLocatePoint(p.path,p.dropoff) AS drop_pos,
               CASE WHEN p.status='PLANNED' THEN 0::float8
                    WHEN gps.pos IS NOT NULL AND ST_DWithin(p.path,gps.pos,p_corridor_m)
                    THEN greatest(ST_LineLocatePoint(p.path,gps.pos),past.last_pos) END AS progress,
               past.last_pos
          FROM paths p
          LEFT JOIN LATERAL (
              SELECT ev.location_geog AS pos FROM assignments a JOIN transport_events ev USING(assignment_id)
               WHERE a.trip_id=p.trip_id AND ev.event_type='LOCATION'
                 AND ev.occurred_at BETWEEN p_as_of-p_max_age AND p_as_of AND ev.recorded_at<=p_as_of
               ORDER BY ev.occurred_at DESC,ev.recorded_at DESC,ev.event_id DESC LIMIT 1
          ) gps ON p.status='IN_TRANSIT'
          LEFT JOIN LATERAL (
              SELECT ST_LineLocatePoint(p.path,h.routing_geog) AS last_pos
              FROM trip_stops s JOIN hubs h USING(hub_id)
              WHERE s.trip_id=p.trip_id AND s.route_revision=p.rev AND s.actual_departure_at<=p_as_of
              ORDER BY s.stop_seq DESC LIMIT 1
          ) past ON true
    )
    SELECT x.trip_id,x.driver_id,x.vehicle_id,x.rev,ST_Distance(x.path,x.pickup),ST_Distance(x.path,x.dropoff),
           x.pick_pos,x.drop_pos,x.progress
    FROM projected x
    WHERE x.pick_pos<x.drop_pos AND x.pick_pos>=x.progress
      AND (x.last_pos IS NULL OR x.pick_pos>x.last_pos)
    ORDER BY ST_Distance(x.path,x.pickup)+ST_Distance(x.path,x.dropoff),x.trip_id;
$routes$;

COMMENT ON FUNCTION nearby_drivers(text,timestamptz,double precision,interval) IS '최초 배차용 기사 위치 반경 검색. 미터 단위 지표 거리이며 도로 이동 거리가 아니다.';
COMMENT ON FUNCTION nearby_add_on_routes(text,timestamptz,double precision,interval) IS '혼적용 경로 근접·방향 검색. 위치 비율은 경로 위에서의 투영 순서이며 경로 중복률이 아니다.';
-- 호출 예시. 30000m는 match_runs.max_deadhead_km의 시연 기본값 30km와 같다. 반경과 위치 유효 시간은 팀 정책에 맞게 바꾼다.
-- SELECT * FROM freight.nearby_drivers('요청번호', now(), 30000, interval '15 minutes');
-- SELECT * FROM freight.nearby_add_on_routes('요청번호', now(), 3000, interval '15 minutes');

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
