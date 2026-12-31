-- 모의 결제는 시연 자료에만 쓴다. 승인되면 정산이 끝나므로 실제 거래에 남으면 받지 않은 돈이 정산된다.
-- NOT VALID: 이미 저장된 행은 검사하지 않아 이관이 멈추지 않는다. 새 결제와 결과 저장은 모두 검사한다.
ALTER TABLE freight.payments DROP CONSTRAINT IF EXISTS payments_mock_demo_only;
ALTER TABLE freight.payments ADD CONSTRAINT payments_mock_demo_only
    CHECK (provider<>'MOCK' OR data_mode='DEMO') NOT VALID;
