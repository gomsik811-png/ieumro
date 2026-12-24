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
