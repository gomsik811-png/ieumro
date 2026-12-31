-- 인수 번호 확인(이슈 #72). 받는 사람, 하차지 도착 시각, 인수 번호, 화주 승인, 확인 기록, 모의 메시지를 저장한다.
-- 확인 없이 하차 완료를 막는 검사는 여기에 없다. 서버의 인수 번호 API와 함께 병합한다.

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
