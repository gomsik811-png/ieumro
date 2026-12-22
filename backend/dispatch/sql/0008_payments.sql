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
