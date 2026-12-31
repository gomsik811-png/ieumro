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
