# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["numpy==2.5.5", "scikit-learn==1.9.1", "lightgbm==4.7.0"]
# ///
"""가상 응답으로 다섯 가지 순위 결정 방법을 비교한다.

uv run --script model/experiment.py
uv run --script model/experiment.py --predict-1042

기존 모델비교/compare.py에서 난수 호출 순서, 응답 생성식, 모델 설정과 분할을
유지했다. 차량 상태, score-v1.1, 입력 검증, 결과 내보내기와 추론 예시는 새로 추가했다.
학습용 가정의 재현 실험이므로 등급별 공개, 선착순 배차와 실제 수락률은 측정하지 않는다.
"""
import argparse
import csv
import hashlib
import json
import platform
from collections import Counter
from dataclasses import astuple, dataclass
from pathlib import Path

import lightgbm as lgb
import numpy as np
import sklearn
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import log_loss
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

if __package__:
    from .scoring import score_candidate
else:
    from scoring import score_candidate

OUT = Path(__file__).resolve().parent / "results"
SEED = 20261214
N, SPLIT, REPEATS = 2500, 2000, 10
STATE_OFFSET = 1_000_000
STATE_PROBS = {"EMPTY": 0.50, "RESERVED": 0.20, "CONSOLIDATION": 0.10, "DRIVING": 0.20}
FEATURES = ("distance_km", "fee_per_km", "slack_min", "load_ratio", "preference")
LEGACY_HITS = {"DISTANCE": 2292, "LogisticRegression": 2566, "RandomForest": 2593, "LightGBM": 2624}
MODEL_FILE = OUT / "lightgbm_20261214.txt"


@dataclass(frozen=True)
class Candidate:
    request_id: int
    driver_id: int
    distance_km: float
    fee_per_km: float
    slack_min: int
    weight_kg: int
    capacity_kg: int
    preference: bool
    accepted: int
    state: str

    def features(self):
        return (self.distance_km, self.fee_per_km, self.slack_min,
                self.weight_kg / self.capacity_kg, int(self.preference))


# 기존 실험. 결정한 가상 확률에서 독립적으로 수락 여부를 추첨한다.
def response(rng, x):
    km, fee, spare, load, preferred = x
    z = (0.25 - 0.06 * km + (fee - 1500) / 600 + 0.85 * preferred
         - 1.2 * (spare < 45) - 0.55 * (load > 0.85) + rng.normal(0, 0.5))
    return int(rng.random() < 1 / (1 + np.exp(-z)))


def simulate(seed=SEED):
    rng = np.random.default_rng(seed)
    rows = []
    for request in range(N):
        pickup = int(rng.integers(8, 15)) * 60
        minutes = int(rng.integers(2, 6)) * 60
        kg = int(rng.choice([500, 800, 900, 1200]))
        fee = rng.uniform(900, 2200)
        for i in range(18):
            route_ok, vehicle_ok = rng.random() < 0.8, rng.random() < 0.75
            capacity = int(rng.choice([700, 1000, 1200, 1500]))
            start = pickup + int(rng.integers(-120, 46))
            end = pickup + minutes + int(rng.integers(-60, 241))
            km, preference = rng.uniform(1, 30), rng.random() < 0.4
            slack = end - (pickup + minutes)
            if route_ok and vehicle_ok and capacity >= kg and start <= pickup and slack >= 0:
                y = response(rng, (km, fee, slack, kg / capacity, int(preference)))
                rows.append((request, i, km, fee, slack, kg, capacity, preference, y))

    # 추가. 차량 상태는 모든 후보와 응답을 생성한 뒤 별도 난수로만 부여한다.
    # 기존 거리·여유·중량을 상태별 판정이 끝난 유효 입력으로 간주한다.
    states = np.random.default_rng(seed + STATE_OFFSET).choice(
        list(STATE_PROBS), size=len(rows), p=list(STATE_PROBS.values()))
    return [Candidate(*row, str(state)) for row, state in zip(rows, states, strict=True)]


# 기존 세 모델의 매개변수와 학습 난수는 매 회차 동일하다.
def fit(X, y):
    models = {
        "LogisticRegression": make_pipeline(StandardScaler(), LogisticRegression()),
        "RandomForest": RandomForestClassifier(
            n_estimators=100, min_samples_leaf=25, n_jobs=1, random_state=SEED),
        "LightGBM": lgb.LGBMClassifier(
            objective="binary", n_estimators=70, learning_rate=0.05, num_leaves=9,
            random_state=SEED, n_jobs=1, verbosity=-1),
    }
    for model in models.values():
        model.fit(X, y)
    return models


# 아래는 새 실험 및 검증 코드다.
def save_csv(name, rows):
    with (OUT / name).open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def rank(scores, km, driver_ids):
    """고득점 → 짧은 접근 거리 → 작은 숫자 ID. 거리순에서는 음의 거리를 쓴다."""
    return np.lexsort((driver_ids, km, -scores))


def infer_1042(booster):
    # 기사 H는 선호 미설정이다. 학습 때 없던 값을 비선호로 간주하지 않는다.
    examples = [("B", "EMPTY", 9, 150, True), ("A", "EMPTY", 4, 10, False),
                ("H", "DRIVING", 26, 45, None)]
    rows = []
    for driver_id, state, km, slack, pref in examples:
        result = score_candidate(driver_id, state, km, slack, 800, 1000, pref)
        probability = ""
        if pref is not None:
            X = np.array([[km, 1200, slack, 0.8, int(pref)]])
            probability = round(float(booster.predict(X, num_threads=1)[0]), 8)
        rows.append(dict(request_id=1042, pickup="11:00", driver_id=driver_id, state=state,
                         distance_km=km, fee_per_km=1200, slack_min=slack, weight_kg=800,
                         capacity_kg=1000, preference=pref, score=float(result["score"]),
                         grade=result["grade"], p_lightgbm=probability,
                         note="선호 미설정으로 추론 생략" if pref is None else "별도 시연 입력"))
    assert [(r["score"], r["grade"]) for r in rows] == [(91.5, "A"), (67.3, "B"), (29.8, "C")]
    return rows


def run_seed(seed, writer):
    candidates = simulate(seed)
    ids = np.array([r.request_id for r in candidates])
    X = np.array([r.features() for r in candidates])
    y = np.array([r.accepted for r in candidates])
    train = ids < SPLIT
    overlap = np.intersect1d(ids[train], ids[~train])
    missing = int((~np.isfinite(X)).sum())
    assert not overlap.size and not missing and np.isin(y, [0, 1]).all()
    assert len({(r.request_id, r.driver_id) for r in candidates}) == len(candidates)
    digest = hashlib.sha256(np.column_stack((ids, X, y)).astype("<f8").tobytes()).hexdigest()
    models = fit(X[train], y[train])
    test = [r for r in candidates if r.request_id >= SPLIT]
    ids, X, y = ids[~train], X[~train], y[~train]
    drivers = np.array([r.driver_id for r in test])
    # 등급별 공개 실험과 구분하기 위해 여기서는 1순위만 평가한다.
    scored = [score_candidate(r.driver_id, r.state, r.distance_km, r.slack_min,
                              r.weight_kg, r.capacity_kg, r.preference) for r in test]
    assert all(r["eligible"] and r["model_version"] == "score-v1.1" for r in scored)
    scores = {"DISTANCE": -X[:, 0], "score-v1.1": np.array([r["score"] for r in scored])}
    for name, model in models.items():
        scores[name] = (model.booster_.predict(X, num_threads=1) if name == "LightGBM"
                        else model.predict_proba(X)[:, 1])
    if seed == SEED:
        models["LightGBM"].booster_.save_model(str(MODEL_FILE))
        restored = lgb.Booster(model_file=str(MODEL_FILE))
        np.testing.assert_allclose(restored.predict(X, num_threads=1), scores["LightGBM"],
                                   atol=1e-12, rtol=0)
        save_csv("demo_1042.csv", infer_1042(restored))

    groups = np.split(np.arange(len(ids)), np.flatnonzero(np.diff(ids)) + 1)
    many = [g for g in groups if len(g) >= 2]
    runs = []
    for name, values in scores.items():
        assert np.isfinite(values).all()
        chosen = [g[rank(values[g], X[g, 0], drivers[g])[0]] for g in many]
        hits = int(y[chosen].sum())
        loss = round(log_loss(y, values), 4) if name in models else None
        ties = sum(int(np.count_nonzero(values[g] == values[k]) > 1)
                   for g, k in zip(many, chosen, strict=True))
        runs.append(dict(seed=seed, method=name, requests=len(many), accepted=hits,
                         top1_pct=round(100 * hits / len(many), 2), top_ties=ties,
                         mean_km=round(float(X[chosen, 0].mean()), 6), log_loss=loss))
    # 모든 방법의 결과를 한 행에 둬 같은 요청의 같은 후보인지 확인할 수 있다.
    for i, r in enumerate(test):
        writer.writerow([seed, *astuple(r), scored[i]["score"], scored[i]["grade"],
                         *(scores[name][i] for name in models)])
    audit = dict(seed=seed, state_seed=seed + STATE_OFFSET, train_rows=int(train.sum()),
                 test_rows=len(test), requests_0=N-SPLIT-len(groups),
                 requests_1=len(groups)-len(many), requests_2plus=len(many),
                 split_overlap=int(overlap.size), missing_features=missing,
                 test_states=dict(Counter(r.state for r in test)),
                 test_grades=dict(Counter(r["grade"] for r in scored)),
                 original_inputs_and_labels_sha256=digest)
    return runs, audit


def summarize(runs):
    summary = []
    for name in dict.fromkeys(r["method"] for r in runs):
        group = [r for r in runs if r["method"] == name]
        total = sum(r["requests"] for r in group)
        accepted = sum(r["accepted"] for r in group)
        assert len(group) == REPEATS and total == 4716
        if name in LEGACY_HITS:
            assert accepted == LEGACY_HITS[name], (name, accepted)
        pct = [r["top1_pct"] for r in group]
        losses = [r["log_loss"] for r in group if r["log_loss"] is not None]
        summary.append(dict(method=name, repeats=len(group), requests=total, accepted=accepted,
                            top1_pct=round(100 * accepted / total, 2),
                            delta_distance_pp=round(100 * (accepted-LEGACY_HITS["DISTANCE"]) / total, 2),
                            min_pct=min(pct), max_pct=max(pct),
                            top_ties=sum(r["top_ties"] for r in group),
                            mean_km=round(sum(r["mean_km"] * r["requests"] for r in group) / total, 3),
                            mean_log_loss=round(float(np.mean(losses)), 4) if losses else None))
    return summary


def run():
    OUT.mkdir(exist_ok=True)
    assert rank(np.array([80, 80, 80]), [9, 4, 4], [1, 3, 2]).tolist() == [2, 1, 0]
    assert not score_candidate(1, "EMPTY", None, 0, 800, 1000, True)["eligible"]
    runs, checks = [], []
    with (OUT / "test_candidates.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["seed", *Candidate.__annotations__, "score", "grade",
                         "p_logistic", "p_random_forest", "p_lightgbm"])
        for seed in range(SEED, SEED + REPEATS):
            rows, audit = run_seed(seed, writer)
            runs.extend(rows)
            checks.append(audit)
            print(seed, "top-1 hits", [row["accepted"] for row in rows], flush=True)
    summary = summarize(runs)
    save_csv("runs.csv", runs)
    save_csv("summary.csv", summary)
    evidence = {
        "versions": dict(python=platform.python_version(), numpy=np.__version__,
                         sklearn=sklearn.__version__, lightgbm=lgb.__version__),
        "features": FEATURES, "requests_per_run": N, "model_seed": SEED,
        "split": "각 회차 요청 ID 0~1999 학습, 2000~2499 평가. 같은 요청의 후보는 분리하지 않음.",
        "state_probabilities": STATE_PROBS,
        "state_assumption": "기존 가상 응답과 독립적으로 상태를 부여. 상태는 점수식에만 사용. "
                            "기존 거리·여유·중량을 상태별 판정 후 값으로 간주. 혼적의 중량은 최대 구간 중량으로 가정.",
        "limits": "기존 적격 조건과 선호 참·거짓을 유지. 접근 시간·운행 겹침과 실제 운행 기록은 생성하지 않음. "
                  "상태가 응답에 미치는 영향, 공개 순서와 최종 배차 효과, 실제 수락률은 검증하지 않음.",
        "top1_pct": "평가 후보 2명 이상인 요청 중 첫 추천 기사의 가상 수락 비율. 동점은 가까운 거리, 숫자 ID 오름차순.",
        "log_loss": "모든 평가 후보에 대한 확률 예측 오차. 각 회차 소수 넷째 자리 반올림 후 단순 평균. 비확률 방법은 공란.",
        "digest": "생성 순서대로 [request_id, 입력 5개, accepted]를 little-endian float64 행렬로 변환한 SHA-256.",
        "checks_passed": ["원래 네 방법의 합계와 분모 일치", "요청별 후보 중복 없음", "학습·평가 요청 분리",
                          "모델 입력과 출력 유한값", "거리 누락 제외", "동점 시 거리와 ID 순",
                          "첫 회차 LightGBM 저장·복원 후 전체 평가 예측 일치", "1042 A·B·H 점수와 등급 일치"],
        "per_run": checks,
    }
    (OUT / "validation.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
                                         encoding="utf-8")
    for row in summary:
        print(row)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--predict-1042", action="store_true", help="저장된 첫 회차 모델로 예시만 추론")
    if parser.parse_args().predict_1042:
        print(json.dumps(infer_1042(lgb.Booster(model_file=str(MODEL_FILE))),
                         ensure_ascii=False, indent=2))
    else:
        run()
