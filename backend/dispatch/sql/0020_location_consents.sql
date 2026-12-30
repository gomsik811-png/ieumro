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
