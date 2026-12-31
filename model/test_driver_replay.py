"""모델 결과표를 서버가 쓰는 순위 함수까지 다시 재생한다. DB를 건드리지 않는다."""
import csv
import unittest
from itertools import groupby
from pathlib import Path

if __package__:
    from . import driver_model, service_ranking
else:
    from model import driver_model, service_ranking


def as_candidate(row, rank):
    return {
        # experiment.py가 숫자 ID를 사용하므로 2자리 문자열로 같은 순서를 보장한다.
        "driver_id": row["driver_id"].zfill(2),
        "eligible": True, "grade": row["grade"], "rank": rank,
        "score": float(row["score"]), "deadhead_km": float(row["distance_km"]),
        "prefers_destination": row["preference"] == "True",
        "feature_snapshot": {
            "weight_kg": int(row["weight_kg"]), "capacity_kg": int(row["capacity_kg"]),
            "slack_min": int(row["slack_min"]),
        },
    }


class DriverReplayTests(unittest.TestCase):
    def test_same_winner_for_all_recorded_multi_candidate_requests(self):
        path = Path(__file__).parent / "results" / "test_candidates.csv"
        hits = changed = wins = losses = count = 0
        with path.open(encoding="utf-8-sig") as f:
            for _, rows in groupby(csv.DictReader(f), lambda r: (r["seed"], r["request_id"])):
                rows = sorted(rows, key=lambda r: (-float(r["score"]), float(r["distance_km"]),
                                                   int(r["driver_id"])))
                if len(rows) < 2:
                    continue
                original = [as_candidate(row, i) for i, row in enumerate(rows, start=1)]
                result = {"run": {"data_mode": "DEMO", "policy": "SCORE", "fallback_reason": None},
                          "candidates": original}
                # 합성 자료에는 운송 거리별 총운임이 없다. 정수 운임과 100km 구간을 사용한다.
                rate = float(rows[0]["fee_per_km"])
                service_ranking.rank_for_service(result, route_km=100, fare_krw=round(rate * 100), enabled=True)
                best = result["candidates"][0]
                actual = best["feature_snapshot"]["ranking"]
                self.assertEqual(actual["model_version"], driver_model.MODEL_VERSION)
                self.assertEqual(best["grade"], rows[0]["grade"])
                expected = min((r for r in original if r["grade"] == rows[0]["grade"]),
                               key=lambda c: (-c["feature_snapshot"]["ranking"]["score"],
                                              c["deadhead_km"], c["driver_id"]))
                self.assertEqual(best["driver_id"], expected["driver_id"])
                self.assertEqual(best["rank"], 1)
                outcome = int(rows[actual["baseline_rank"] - 1]["accepted"])
                hits += outcome
                count += 1
                changed += actual["baseline_rank"] != 1
                wins += outcome > int(rows[0]["accepted"])
                losses += outcome < int(rows[0]["accepted"])
        self.assertEqual((count, hits, changed, wins, losses), (4716, 2508, 1190, 347, 191))
