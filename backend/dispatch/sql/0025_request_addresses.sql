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
