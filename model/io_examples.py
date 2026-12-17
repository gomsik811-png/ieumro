"""팀의 시연 CSV를 계약 예시와 JSON Schema로 내보낸다. 사용자 데이터는 읽지 않는다."""

import json
from pathlib import Path

from .io_types import Evaluation, Result
from .recommendation import ContractError, recommend
from .test_slots import make_cases


DEST = Path(__file__).parent / "fixtures" / "io_v1"


def scenario_1042():
    payload = next(p for p, _ in make_cases()
                   if p["request"]["request_id"] == "1042" and p["pickup_at"] == p["request"]["latest_at"])
    payload.update(run_id="demo-1042-r2-1100", purpose="SELECTED",
                   evaluated_at="2026-12-24T10:15:00+09:00")
    payload["request"].update(revision=2, selected_pickup_at=payload["pickup_at"])
    # 11시 등급 시연에만 H를 넣는다. C·D·E는 제외 사유 확인용이다.
    drivers = {c["driver_id"]: c for c in payload["candidates"]}
    payload["candidates"] = [drivers[k] for k in "ABCDE"] + [
        dict(drivers["A"], driver_id="H", vehicle_id="v-H", availability_id="av-H",
             driver_state="DRIVING", current_unload_at="2026-12-24T10:20:00+09:00",
             available_from="2026-12-24T08:00:00+09:00",
             available_to="2026-12-24T15:45:00+09:00",
             prefers_destination=None, deadhead_km=26, approach_min=35)
    ]
    return payload


def artifacts():
    for name, model in (("input", Evaluation), ("output", Result)):
        yield name + ".schema.json", {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            **model.model_json_schema(),
        }

    main = scenario_1042()
    yield "1042.input.json", main
    yield "1042.output.json", recommend(main)

    cases = []
    for p, expected in make_cases():
        result = recommend(p)
        actual = sorted(c["driver_id"] for c in result["candidates"] if c["eligible"])
        cases.append(dict(request_id=p["request"]["request_id"], pickup_at=p["pickup_at"],
                          expected_ids=expected, actual_ids=actual, passed=expected == actual))
    yield "slots.json", cases

    # 미리보기에는 운임 미정이 허용된다. 선택 후 발송 준비 시에는 필수다.
    invalid = {**main, "request": {**main["request"], "request_id": 1042}}
    try:
        recommend(invalid)
    except ContractError as exc:
        yield "invalid-id.json", {"invalid_field": {"request_id": 1042}, **exc.as_dict()}
    else:
        raise AssertionError("숫자 ID가 통과했습니다.")


if __name__ == "__main__":
    DEST.mkdir(parents=True, exist_ok=True)
    for filename, data in artifacts():
        (DEST / filename).write_text(
            json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n",
            encoding="utf-8", newline="\n",
        )
        print(filename)
