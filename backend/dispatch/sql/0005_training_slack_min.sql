-- docs/upgrade_v0_4_to_v0_5.sql의 마지막 뷰와 같다. 0004를 이미 적용한 DB에도 slack_min이 들어가도록 나눴다.
-- 실측 최초 자동 추천 학습의 기본 입력 5개와 그룹 분할·추적용 키, 점수 계산에 쓴 실제 여유(slack_min).
-- 이미 만든 뷰에도 다시 적용되도록 slack_min은 맨 뒤에 붙인다.
CREATE OR REPLACE VIEW freight.auto_training_examples AS
SELECT offer_id,request_id,revision,run_id,deadhead_km,fare_per_km,remaining_min,load_ratio,prefers_destination,label,slack_min
FROM freight.offer_training_examples
WHERE data_mode='REAL' AND dispatch_mode='AUTO' AND match_mode='INITIAL';
COMMENT ON VIEW freight.auto_training_examples IS '실측 최초 자동 제안 중 명시적 응답만. 식별자는 추적·분할용이며 학습 피처에서 제외한다. slack_min은 배송 마감과 다음 예약까지 고려한 여유(분)이고 기록이 없으면 NULL이다.';
