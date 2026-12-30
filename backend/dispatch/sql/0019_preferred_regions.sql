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
