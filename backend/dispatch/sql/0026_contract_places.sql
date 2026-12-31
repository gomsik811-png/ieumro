-- 계약서에 화주가 입력한 주소와 받는 사람을 넣는다(이슈 #72). 이미 만든 계약서는 바뀌지 않는다.
-- 주소를 입력하지 않은 요청은 지금처럼 거점의 이름과 주소를 쓴다. 받는 사람의 연락처는 넣지 않는다.
CREATE OR REPLACE FUNCTION freight.contract_terms(p_assignment_id text) RETURNS jsonb
LANGUAGE sql STABLE SET search_path=freight,pg_catalog AS $$
    SELECT jsonb_build_object(
        'request_id',r.request_id,'request_revision',r.revision,
        'shipper',jsonb_build_object('name',s.display_name,'contact_name',s.contact_name,'phone',s.contact_phone),
        'loading_requester',jsonb_build_object('name',COALESCE(r.loading_requester_name,s.display_name),
            'phone',CASE WHEN r.loading_requester_name IS NULL THEN s.contact_phone ELSE r.loading_requester_phone END),
        'driver',jsonb_build_object('name',d.display_name,'phone',d.contact_phone),
        'vehicle',jsonb_build_object('plate_no',v.plate_no,'vehicle_type',v.vehicle_type,'body_type',bt.name,'tonnage_class',tc.name,'capacity_kg',v.capacity_kg),
        'cargo',(SELECT jsonb_agg(jsonb_build_object('category',i.cargo_category,'category_name',k.name,'quantity',i.quantity,'weight_kg',i.weight_kg,
                    'volume_m3',i.volume_m3,'length_m',i.length_m,'width_m',i.width_m,'height_m',i.height_m) ORDER BY i.cargo_item_id)
                 FROM cargo_items i LEFT JOIN cargo_categories k ON k.code=i.category_code
                 WHERE i.request_id=r.request_id AND i.revision=r.revision),
        'origin',jsonb_build_object('name',COALESCE(r.origin_address,oh.name),'address',COALESCE(r.origin_address,oh.address)),
        'destination',jsonb_build_object('name',COALESCE(r.destination_address,dh.name),'address',COALESCE(r.destination_address,dh.address)),
        'pickup_at',CASE WHEN o.match_mode='ADD_ON' THEN b.reserved_from ELSE r.selected_pickup_at END,'pickup_latest_at',r.latest_at,
        'expected_dropoff_at',CASE WHEN o.match_mode='ADD_ON' THEN b.reserved_to
            ELSE r.selected_pickup_at+make_interval(mins=>r.load_min+r.drive_min+r.unload_min) END,
        'delivery_deadline_at',r.delivery_deadline_at,'allow_consolidation',r.allow_consolidation,
        'fare_krw',o.offered_krw,'extra_cost_rule','화주가 승인한 추가 비용만 정산액에 더한다.',
        'receiver_name',q.receiver_name)
      FROM assignments b JOIN offers o USING(offer_id)
      JOIN request_revisions r ON (r.request_id,r.revision)=(b.request_id,b.request_revision)
      JOIN requests q ON q.request_id=b.request_id JOIN shippers s ON s.shipper_id=q.shipper_id
      JOIN drivers d ON d.driver_id=b.driver_id JOIN vehicles v ON v.vehicle_id=b.vehicle_id
      JOIN hubs oh ON oh.hub_id=r.origin_hub_id JOIN hubs dh ON dh.hub_id=r.destination_hub_id
      LEFT JOIN body_types bt ON bt.code=v.body_type LEFT JOIN tonnage_classes tc ON tc.code=v.tonnage_class
     WHERE b.assignment_id=p_assignment_id
$$;
