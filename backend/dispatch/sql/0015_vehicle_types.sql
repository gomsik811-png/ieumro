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
