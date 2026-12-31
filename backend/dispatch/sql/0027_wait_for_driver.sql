-- 기사 기다리기(이슈 #72). 켜 두면 맞는 기사가 생겼을 때 서버가 같은 시각으로 다시 찾아 추천 콜을 보낸다.
ALTER TABLE freight.requests ADD COLUMN IF NOT EXISTS wait_for_driver boolean NOT NULL DEFAULT false;
CREATE INDEX IF NOT EXISTS ix_requests_waiting ON freight.requests(request_id) WHERE wait_for_driver AND status='ON_HOLD';
COMMENT ON COLUMN freight.requests.wait_for_driver IS '배차가 보류된 동안 새 기사를 자동으로 다시 찾을지. 화주가 켜고 끈다.';
