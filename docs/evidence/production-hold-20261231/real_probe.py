# 기록용 재현 코드. 정상 테스트에는 포함하지 않는다.
# 절대로 실제/공유 DB에서 실행하지 않는다.
# backend/tests/test_production_probe.py로 복사한 뒤 별도 격리 테스트 DB에서
# python -m pytest tests/test_production_probe.py::test_route_parser_probe -s
# python -m pytest tests/test_production_probe.py::test_real_fallback_probe -s
# 두 명령을 별개 DB로 실행한다. REAL 행을 만든 다음 fixture의 seed_demo가
# 안전상 reset을 거부하므로 첫 명령과 두 번째 명령을 한 DB로 이어 실행하지 않는다.
# REAL fallback test는 기대 안전 조건을 단언하며 기준 커밋에서 실패했다.
import pytest
from dispatch import places
from .test_dispatch import new_request

def test_real_fallback_probe(login,demo,settings,scalar):
    settings.DATA_MODE = "REAL"
    settings.KAKAO_REST_KEY = ""
    shipper=login("shipper")
    preview=shipper.post("/api/routes/preview/",{"origin_hub_id":"YI","destination_hub_id":"HS"})
    print("REAL_PREVIEW",preview.status_code, preview.data)
    created=new_request(shipper,demo)
    print("REAL_CREATE",created.status_code,created.data)
    if created.status_code == 201:
        print("REAL_TIME_SOURCE",scalar("SELECT time_source FROM request_revisions WHERE request_id=%s",created.data["request_id"]))
    assert preview.status_code == 503 and created.status_code != 201

def test_route_parser_probe():
    for name,summary,sections in [
        ("negative",{"distance":-1000,"duration":-60,"fare":{"toll":-100}},[]),
        ("empty",{"distance":1000,"duration":60,"fare":{"toll":0}},[]),
        ("nan",{"distance":float("nan"),"duration":60,"fare":{"toll":0}},[]),
    ]:
        try:
            route=places._parse({"routes":[{"result_code":0,"summary":summary,"sections":sections}]})
            print("ROUTE_PARSE", name, route)
        except Exception as exc:
            print("ROUTE_PARSE", name,type(exc).__name__,str(exc))
