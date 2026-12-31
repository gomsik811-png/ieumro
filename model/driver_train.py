# /// script
# requires-python = ">=3.12,<3.13"
# dependencies = ["numpy==2.5.5", "scikit-learn==1.9.1", "lightgbm==4.7.0"]
# ///
"""uv run --script model/driver_train.py. 가상 응답으로 적격 후보를 비교한다."""
import csv
import json
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.tree import DecisionTreeClassifier

if __package__:
    from . import driver_model as dm, experiment as exp
else:
    import driver_model as dm
    import experiment as exp

REPORTS = Path(__file__).parent / "reports"
SEEDS = range(exp.SEED, exp.SEED + exp.REPEATS)
MODEL = dm.MODEL_VERSION
NEW_SEED = exp.SEED + 1000


def split_features(X, slack, load):
    values = X.copy()
    values[:, 2] = X[:, 2] < slack
    values[:, 3] = X[:, 3] > load
    return values


def train():
    # 평가 요청 전체를 제외한다. 시드별 요청 번호를 합치기 전에 분리한다.
    data = [row for seed in SEEDS for row in exp.simulate(seed) if row.request_id < exp.SPLIT]
    X = np.array([row.features() for row in data])
    y = np.array([row.accepted for row in data])

    # 한 번만 나누는 결정 트리가 시간·적재율 각각에서 응답이 다른 경계를 고른다.
    def find_cut(col):
        stump = DecisionTreeClassifier(max_depth=1, min_samples_leaf=0.05, random_state=exp.SEED)
        stump.fit(X[:, [col]], y)
        # sklearn의 float32 경계 0.849999994… 때문에 정확히 85%인 입력이
        # '초과'로 분류되지 않도록 서비스에서 정의한 적재율 소수 6자리로 맞춘다.
        return round(float(stump.tree_.threshold[0]), 6)

    slack, load = find_cut(2), find_cut(3)
    values = split_features(X, slack, load)
    scaler = StandardScaler().fit(values)
    logit = LogisticRegression(tol=1e-8).fit(scaler.transform(values), y)
    weights = logit.coef_[0] / scaler.scale_
    raw = dict(version=MODEL, synthetic=True, features=list(dm.FEATURES),
               slack_cut=slack, load_cut=load, rows=len(y), weights=list(weights),
               intercept=float(logit.intercept_[0] - weights @ scaler.mean_))
    doc = dict(model=raw, sha256=dm._digest(raw))
    dm.ARTIFACT.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8", newline="\n")
    dm._load.cache_clear()
    # 독립 실행 서비스에서 불러온 값과 scikit-learn 예측을 모든 평가 후보에서 비교한다.
    return (logit, scaler, slack, load), exp.fit(X, y)


def score(row):
    return dm.predict_driver(distance_km=float(row["distance_km"]), fee_per_km=float(row["fee_per_km"]),
                             slack_min=int(row["slack_min"]),
                             load_ratio=int(row["weight_kg"]) / int(row["capacity_kg"]),
                             preference=row["preference"] == "True")


def matrix(rows):
    return np.array([[float(r["distance_km"]), float(r["fee_per_km"]), int(r["slack_min"]),
                      int(r["weight_kg"]) / int(r["capacity_kg"]), int(r["preference"] == "True")]
                     for r in rows])


def grade_priority(row, method=MODEL):
    # 순위 평가용 보조값이다. 0~100의 점수가 다른 공개 등급의 순서를 뒤집지 못하게 한다.
    return row[method] + 101 * "CBA".index(row["grade"])


def rank(group, key):
    return min(group, key=lambda row: (-row[key], float(row["distance_km"]), int(row["driver_id"])))


def groups(rows):
    for _, iterator in groupby(rows, lambda r: (r["seed"], r["request_id"])):
        group = list(iterator)
        if len(group) >= 2:
            yield group


def write(name, rows):
    with (REPORTS / name).open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def summarize(grouped, methods, scenario):
    records = []
    baseline = [rank(group, "score") for group in grouped]
    for method in methods:
        chosen = [rank(group, method) for group in grouped]
        hits = np.array([int(r["accepted"]) for r in chosen])
        delta = hits - np.array([int(r["accepted"]) for r in baseline])
        ties = sum(sum(r[method] == winner[method] for r in group) > 1
                   for group, winner in zip(grouped, chosen, strict=True))
        records.append(dict(
            scenario=scenario, method=method, requests=len(chosen), hits=int(hits.sum()),
            top1_pct=round(100 * hits.mean(), 3),
            delta_score_pp=round(100 * delta.mean(), 3),
            wins=int((delta > 0).sum()), losses=int((delta < 0).sum()),
            changed=sum(a is not b for a, b in zip(chosen, baseline, strict=True)), ties=ties,
            mean_km=round(np.mean([float(r["distance_km"]) for r in chosen]), 3),
            preferred_pct=round(100 * np.mean([r["preference"] == "True" for r in chosen]), 2),
            empty_pct=round(100 * np.mean([r["state"] == "EMPTY" for r in chosen]), 2),
        ))
    return records


def pooled(rows, models, name):
    """각 후보 모델에 같은 학습 행과 같은 공개 등급 제약을 준다."""
    X = matrix(rows)
    for key, m in models.items():
        pred = (m.booster_.predict(X, num_threads=1) if key == "LightGBM"
                else m.predict_proba(X)[:, 1])
        for row, value in zip(rows, pred, strict=True):
            row[key] = round(100 * value, 4)
            row["grade_" + key] = grade_priority(row, key)
    for row in rows:
        row[MODEL] = score(row)
        row["grade_first"] = grade_priority(row)
        row["distance"] = -float(row["distance_km"])
    methods = ["distance", "score", *models, MODEL, *("grade_" + k for k in models), "grade_first"]
    return summarize(list(groups(rows)), methods, name)


def blind(models):
    """알고리즘과 모든 파라미터를 정한 뒤 한 번 확인할 별도 시드. 결과로 재학습하지 않는다."""
    assert NEW_SEED not in SEEDS
    rows = []
    for c in exp.simulate(NEW_SEED):
        baseline = exp.score_candidate(c.driver_id, c.state, c.distance_km, c.slack_min,
                                       c.weight_kg, c.capacity_kg, c.preference)
        rows.append({**vars(c), "preference": str(c.preference), "seed": NEW_SEED,
                     "score": baseline["score"], "grade": baseline["grade"]})
    return pooled(rows, models, "fresh_holdout")


def stress(rows):
    """응답 생성 가정을 바꾸거나 선호가 누락될 때 달라지는 선택을 비교한다."""
    rng = np.random.default_rng(exp.SEED + 5000)
    n = len(rows)
    # 각 가정 안에서 기사별 난수는 모든 추천 방식이 공유한다.
    observed = rng.random(n)
    noise = rng.normal(0, 0.5, n)
    reserved_in = rng.integers(0, 61, n)
    missing = rng.random(n) < .10
    results = []
    for scenario in ("deadline_sensitive", "shift_only", "state_sensitive", "missing_pref"):
        changed = [r.copy() for r in rows]
        for i, r in enumerate(changed):
            km, fee, remaining = float(r["distance_km"]), float(r["fee_per_km"]), int(r["slack_min"])
            pref, load = r["preference"] == "True", int(r["weight_kg"]) / int(r["capacity_kg"])
            if scenario == "missing_pref":
                if missing[i]:
                    r["preference"] = None
                else:
                    continue
            if scenario in ("deadline_sensitive", "shift_only") and r["state"] == "RESERVED":
                r["slack_min"] = min(remaining, int(reserved_in[i]))
            baseline = exp.score_candidate(r["driver_id"], r["state"], km, int(r["slack_min"]),
                                           int(r["weight_kg"]), int(r["capacity_kg"]),
                                           None if r["preference"] is None else pref)
            r.update(score=baseline["score"], grade=baseline["grade"])
            if scenario != "missing_pref":
                spare = remaining if scenario == "shift_only" else int(r["slack_min"])
                state_bonus = (1 if r["state"] == "EMPTY" else -1) if scenario == "state_sensitive" else 0
                z = (0.25 - .06 * km + (fee - 1500) / 600 + .85 * pref + state_bonus
                     - 1.2 * (spare < 45) - .55 * (load > .85) + noise[i])
                r["accepted"] = int(observed[i] < 1 / (1 + np.exp(-z)))
                r[MODEL] = score(r)
                r["grade_first"] = grade_priority(r)
        many = list(groups(changed))
        if scenario == "missing_pref":
            fallback = [g for g in many if any(r["preference"] is None for r in g)]
            for group in fallback:
                for row in group:
                    row[MODEL] = row["grade_first"] = row["score"]
            print("Fallback requests:", len(fallback))
        results += summarize(many, ["score", MODEL, "grade_first"], scenario)
    return results


def evaluate(model, models):
    logit, scaler, slack, load = model
    with (exp.OUT / "test_candidates.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len({(r["seed"], r["request_id"], r["driver_id"]) for r in rows}) == len(rows)
    assert {int(r["seed"]) for r in rows} == set(SEEDS)
    assert all(exp.SPLIT <= int(r["request_id"]) < exp.N for r in rows)
    X = matrix(rows)
    expected = 100 * logit.predict_proba(scaler.transform(split_features(X, slack, load)))[:, 1]
    for row in rows:
        row["distance"] = -float(row["distance_km"])
        for key in ("score", "p_logistic", "p_random_forest", "p_lightgbm"):
            row[key] = float(row[key])
        row[MODEL] = score(row)
        row["grade_first"] = grade_priority(row)
    np.testing.assert_allclose([r[MODEL] for r in rows], expected, rtol=0, atol=0.00005001)
    candidates = list(groups(rows))
    assert len(candidates) == 4716
    methods = ["distance", "score", "p_logistic", "p_random_forest", "p_lightgbm", MODEL, "grade_first"]
    result = summarize(candidates, methods, "existing_holdout")
    assert [r["hits"] for r in result[:5]] == [2292, 2352, 2566, 2593, 2624]
    for seed in SEEDS:
        subset = [g for g in candidates if int(g[0]["seed"]) == seed]
        result.extend(summarize(subset, methods, f"holdout_{seed}"))
    result += pooled(rows, models, "pooled_training")
    result += blind(models)
    result += stress(rows)
    for r in result:
        if r["method"] in ("score", "grade_first") and not r["scenario"].startswith("holdout_"):
            print(r["scenario"], r["method"], f'{r["hits"]}/{r["requests"]}', f'{r["top1_pct"]}%')
    write("driver_comparison.csv", result)


if __name__ == "__main__":
    REPORTS.mkdir(exist_ok=True)
    # 훈련이나 평가가 실패해도 직전 배포본은 유지한다.
    target = dm.ARTIFACT
    target.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as temp:
        dm.ARTIFACT = Path(temp) / target.name
        evaluate(*train())
        dm.ARTIFACT.replace(target)
