"""시연 구간의 거리와 주행 시간. 실제 도로 경로를 계산하지 않고 정해 둔 가상 값을 쓴다."""

import json
from pathlib import Path

# (출발 거점, 도착 거점): (거리 km, 주행 분)
LANES = {
    ("YI", "HS"): (55, 80),
    ("DJ", "BS"): (260, 210),
    ("GJ", "GN"): (420, 300),
}

# 지도에 그릴 도로 경로 [[위도, 경도], …]. OSRM으로 한 번 받아 줄여 둔 값이다. © OpenStreetMap contributors (ODbL)
# 위의 거리와 시간은 배차 계산용 가상 값이라 이 선의 길이와 조금 다르다.
PATHS = {
    tuple(lane.split("-")): path
    for lane, path in json.loads(Path(__file__).with_name("demo").joinpath("lane_paths.json").read_text()).items()
}

# 이미 들르는 곳에서 화물을 더 싣고 내릴 때 늘어나는 운행 비용(원). 실제 유류비가 아니라 정해 둔 가상 값이다.
# 여기에 없는 구간은 비용을 알 수 없어 혼적을 제안하지 않는다.
ADD_ON_COST_KRW = {
    ("YI", "HS"): 3000,
    ("DJ", "BS"): 3000,
    ("GJ", "GN"): 5000,
    # 기획서 시나리오 6
    ("CA", "DG"): 5000,
    ("DG", "BS"): 3000,
    ("DG", "DJ"): 5000,
}

# 시나리오 6의 두 제안만 기존 총액을 예시로 나눴다. 실측이나 별도 청구액이 아니다.
ADD_ON_COST_PARTS = {
    ("CA", "DG"): {"fuel_krw": 3500, "toll_krw": 0, "other_krw": 1500},
    ("DG", "BS"): {"fuel_krw": 2200, "toll_krw": 0, "other_krw": 800},
}
