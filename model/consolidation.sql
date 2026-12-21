-- 서버에서 혼적 재조회 전 별도 트랜잭션으로 호출한다.
-- 기존 확정 트리거가 잠겨 있어 건너뛴 제안만, 실제 다음 배차 시각으로 닫는다.
-- 현재 경로와 최초 공개에 연계된 제안은 그대로 둔다.
CREATE OR REPLACE FUNCTION freight.close_stale_add_ons(p_trip_id text)
RETURNS integer LANGUAGE sql SET search_path=freight,pg_catalog AS $$
    WITH stale AS (
        SELECT o.offer_id, a.assigned_at
        FROM offers o
        JOIN trips t ON t.trip_id=o.trip_id
        JOIN assignments a ON a.trip_id=o.trip_id AND a.joined_revision-1=o.base_route_revision
        JOIN match_runs m ON m.run_id=o.run_id
        WHERE o.trip_id=p_trip_id AND o.match_mode='ADD_ON' AND m.broadcast_run_id IS NULL
          AND o.response='PENDING' AND o.base_route_revision<t.current_route_revision
        FOR UPDATE OF o SKIP LOCKED
    ), closed AS (
        UPDATE offers o
        SET response='CANCELLED', cancel_reason='STALE_ROUTE', closed_at=s.assigned_at
        FROM stale s WHERE o.offer_id=s.offer_id AND o.response='PENDING'
        RETURNING o.offer_id
    )
    SELECT count(*)::integer FROM closed;
$$;
