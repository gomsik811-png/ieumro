-- 추천 이력(match_candidates)이 운행 정보를 참조하므로 행을 지우지 않고 지운 시각만 남긴다.
ALTER TABLE freight.driver_availability ADD COLUMN IF NOT EXISTS deleted_at timestamptz;
COMMENT ON COLUMN freight.driver_availability.deleted_at IS '기사가 일정을 지운 시각. 값이 있으면 후보 조회와 수락 검사에서 뺀다.';
