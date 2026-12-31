"""Replay one automatic-publication round with fixed synthetic driver responses.

No DB or live driver data. Every candidate within a grade is published concurrently.
Run: python -m model.publication_evidence (standard library only).
"""
import csv
import hashlib
import math
import statistics
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from . import driver_model, service_ranking
from .scoring import opening_offsets, advance_after_rejections, score_candidate

ROOT = Path(__file__).parent
REPORTS = ROOT / "reports"
METHODS = ("score", "distance", "logistic", "random_forest", "lightgbm", "service_model")
POLICIES = {"immediate": 0, "half_interval": 0.5, "current": 1}
SEEDS = range(20261214, 20261224)


@dataclass(frozen=True)
class Response:
    action: str
    delay: int


@dataclass(frozen=True)
class Outcome:
    winner: str | None
    seconds: int | None
    shown: frozenset


def response(row, scenario):
    """Candidate-keyed randomness is reused by all methods and policies."""
    data = hashlib.sha256("/".join(row[k] for k in ("seed", "request_id", "driver_id")).encode()).digest()
    delay = 5 + int.from_bytes(data[:4], "big") % 116
    accepted = row["accepted"] == "1"
    if scenario == "state_sensitive":
        # Alternative response law, not an inferred behavioral law.
        km, fee, slack = map(float, (row["distance_km"], row["fee_per_km"], row["slack_min"]))
        load = int(row["weight_kg"]) / int(row["capacity_kg"])
        preferred = row["preference"] == "True"
        z = (.25 - .06 * km + (fee - 1500) / 600 + .85 * preferred
             - 1.2 * (slack < 45) - .55 * (load > .85)
             + (1 if row["state"] == "EMPTY" else -1))
        uniform = int.from_bytes(data[8:16], "big") / (2**64)
        accepted = uniform < 1 / (1 + math.exp(-z))
    if scenario == "slow_dropout":
        delay = 30 + int.from_bytes(data[:4], "big") % 391
        if data[5] < 38:
            return Response("silent", delay)  # ~15% hypothetical notification loss
    return Response("accept" if accepted else "reject" if data[4] < 128 else "silent", delay)


def replay(rows, responses, speed=1, ttl=600):
    """Fixed eligibility; no re-publication, cross-request competition or live polling.

    Grade release is independent of list order. A rejection advances a later grade
    only when no visible pending candidate remains. Expiry is exclusive.
    """
    if ttl <= 0 or speed < 0:
        raise ValueError("nonpositive TTL or negative interval")
    by_id = {r["driver_id"]: r for r in rows}
    if len(by_id) != len(rows):
        raise ValueError("duplicate driver in one request")
    if set(by_id) != responses.keys():
        raise ValueError("responses and candidates do not match")
    starts = {g: int(s * speed) for g, s in opening_offsets(r["grade"] for r in rows).items()}
    pending = set(by_id)
    shown = set()
    now = 0
    while pending and now < ttl:
        # Release every candidate in the grade as one set.
        shown.update(i for i in pending if starts[by_id[i]["grade"]] <= now)
        events = [(starts[by_id[i]["grade"]] + responses[i].delay, int(i), i)
                  for i in pending if responses[i].action != "silent"]
        next_release = min((starts[by_id[i]["grade"]] for i in pending
                            if starts[by_id[i]["grade"]] > now), default=ttl)
        event = min(events, default=(ttl, 0, ""))
        if next_release <= event[0]:
            now = next_release
            continue
        now, _, i = event
        if now >= ttl:
            break
        shown.update(j for j in pending if starts[by_id[j]["grade"]] <= now)
        if responses[i].action == "accept":
            return Outcome(i, now, frozenset(shown))
        pending.remove(i)
        if pending and not any(starts[by_id[j]["grade"]] <= now for j in pending):
            starts = advance_after_rejections(starts, now)
    return Outcome(None, None, frozenset(shown))


def load_groups():
    groups = defaultdict(list)
    with (ROOT / "results" / "test_candidates.csv").open(encoding="utf-8-sig") as file:
        for row in csv.DictReader(file):
            groups[(int(row["seed"]), int(row["request_id"]))].append(row)
    expected = [(s, n) for s in SEEDS for n in range(2000, 2500)]
    if not groups.keys() <= set(expected):
        raise ValueError("unexpected evaluation request IDs")
    return [groups[k] for k in expected]


def as_candidate(row, rank):
    return dict(driver_id=row["driver_id"].zfill(2), eligible=True, grade=row["grade"],
                rank=rank, score=float(row["score"]), deadhead_km=float(row["distance_km"]),
                prefers_destination=row["preference"] == "True",
                feature_snapshot=dict(weight_kg=int(row["weight_kg"]), capacity_kg=int(row["capacity_kg"]),
                                      slack_min=int(row["slack_min"])))


def ordering(rows, method, *, regional=False):
    """Candidate order is presentation/evaluation only, never the release schedule."""
    def key(r):
        values = {
            "score": float(r["score"]),
            "distance": -float(r["distance_km"]),
            "logistic": float(r["p_logistic"]),
            "random_forest": float(r["p_random_forest"]),
            "lightgbm": float(r["p_lightgbm"]),
        }
        return (r["grade"], -values[method], float(r["distance_km"]), int(r["driver_id"]))

    if method != "service_model":
        # Missing preference is not non-preference; each learned alternative
        # gets the same whole-request score fallback as the deployed model.
        if regional and method in ("logistic", "random_forest", "lightgbm") and any(
                r.get("missing_pref", False) for r in rows):
            method = "score"
        return sorted(rows, key=key)
    if not rows:
        return []
    base = ordering(rows, "score")
    candidates = [as_candidate(r, n) for n, r in enumerate(base, 1)]
    # Existing synthetic rows do not have route totals; same approximation as the
    # service replay test: 100km reference route and integer won.
    if regional:
        for candidate, row in zip(candidates, base, strict=True):
            if row.get("missing_pref"):
                candidate["prefers_destination"] = None
    result = {"run": {"data_mode": "DEMO", "policy": "SCORE", "fallback_reason": None,
                      "model_version": "score-v1.2" if regional else "score-v1.1"},
              "candidates": candidates}
    service_ranking.rank_for_service(result, route_km=100,
                                     fare_krw=round(float(base[0]["fee_per_km"]) * 100), enabled=True)
    return [base[r["feature_snapshot"]["ranking"]["baseline_rank"] - 1]
            for r in result["candidates"]]


def with_regional_grades(rows):
    """Origin preference was not measured. Add explicit hypothetical origin/unknown values."""
    converted = []
    for item in rows:
        row = item.copy()
        data = hashlib.sha256(("regional/" + "/".join(row[k] for k in
                                                       ("seed", "request_id", "driver_id"))).encode()).digest()
        missing = data[1] < 26
        origin = None if missing else data[0] < 102
        dest = None if missing else row["preference"] == "True"
        result = score_candidate(row["driver_id"], row["state"], float(row["distance_km"]),
                                 int(row["slack_min"]), int(row["weight_kg"]),
                                 int(row["capacity_kg"]), dest, prefers_origin=origin)
        if not result["eligible"]:
            raise AssertionError("previously eligible row failed score recalculation")
        row.update(score=result["score"], grade=result["grade"], missing_pref=missing)
        converted.append(row)
    return converted


def summarize(outcomes, groups):
    matched = [o for o in outcomes if o.winner is not None]
    times = sorted(o.seconds for o in matched)
    winners = [next(r for r in rows if r["driver_id"] == o.winner)
               for o, rows in zip(outcomes, groups, strict=True) if o.winner is not None]
    count = len(outcomes)
    return dict(requests=count, matched=len(matched), matched_pct=round(100 * len(matched) / count, 3),
                within_60s=sum(t <= 60 for t in times),
                within_60s_pct=round(100 * sum(t <= 60 for t in times) / count, 3),
                median_s=statistics.median(times) if times else None,
                p90_s=times[(9 * len(times) - 1) // 10] if times else None,
                mean_shown=round(statistics.mean(len(o.shown) for o in outcomes), 3),
                mean_deadhead_km=round(statistics.mean(float(r["distance_km"]) for r in winners), 3)
                if winners else None,
                grade_a=sum(r["grade"] == "A" for r in winners))


def run():
    all_groups = load_groups()
    assert (len(all_groups), sum(not g for g in all_groups), sum(len(g) == 1 for g in all_groups),
            sum(len(g) >= 2 for g in all_groups)) == (5000, 57, 227, 4716)
    rows_out, top_out = [], []
    for scenario, ttl, regional in (("original", 600, False), ("short_window", 90, False),
                                    ("slow_dropout", 600, False), ("state_sensitive", 600, False),
                                    ("regional_missing", 600, True)):
        all_rows = [with_regional_grades(g) if regional else g for g in all_groups]
        for pop in ("all", "multi", "initial_like"):
            if pop == "initial_like":
                # Synthetic CONSOLIDATION rows cannot be sent by the initial
                # automatic-dispatch SQL. This is only a state-filtered proxy.
                groups = [[r for r in g if r["state"] != "CONSOLIDATION"] for g in all_rows]
            else:
                groups = all_rows if pop == "all" else [g for g in all_rows if len(g) >= 2]
            response_maps = [{r["driver_id"]: response(r, scenario) for r in g} for g in groups]
            orders = {method: [ordering(g, method, regional=regional) for g in groups] for method in METHODS}
            for method, candidates in orders.items():
                tops = [(g[0], m[g[0]["driver_id"]]) for g, m in zip(candidates, response_maps, strict=True) if g]
                top_out.append(dict(scenario=scenario, population=pop, method=method,
                                    requests=len(tops), fallback_requests=sum(any(r.get("missing_pref", False) for r in g) for g in groups)
                                    if method in ("logistic", "random_forest", "lightgbm", "service_model") else 0,
                                    accepted=sum(a.action == "accept" for _, a in tops),
                                    top1_pct=round(100 * sum(a.action == "accept" for _, a in tops) / len(tops), 3),
                                    mean_top_deadhead_km=round(statistics.mean(float(c["distance_km"])
                                                                              for c, _ in tops), 3)))
            for policy, speed in POLICIES.items():
                baseline = [replay(g, m, speed, ttl) for g, m in zip(orders["score"], response_maps, strict=True)]
                for method, candidates in orders.items():
                    actual = [replay(g, m, speed, ttl) for g, m in zip(candidates, response_maps, strict=True)]
                    # Equality includes winner, time and exact disclosed candidate IDs.
                    mismatches = sum(a != b for a, b in zip(actual, baseline, strict=True))
                    if mismatches:
                        raise AssertionError((scenario, pop, policy, method, mismatches))
                    rows_out.append(dict(scenario=scenario, population=pop, policy=policy, horizon_s=ttl,
                                         method=method, **summarize(actual, groups), mismatch_count=mismatches))
    return rows_out, top_out


def write_csv(name, rows):
    with (REPORTS / name).open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_chart(rows, top):
    # Portable SVG without external chart dependencies.
    def label(x, y, value, size=14, color="#17233b", anchor="start"):
        return f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" text-anchor="{anchor}">{value}</text>'
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="470" viewBox="0 0 1000 470">',
             '<rect width="1000" height="470" fill="#f6faff"/>',
             '<g font-family="Arial, sans-serif">', label(32, 40, "Synthetic dispatch replay: ranking vs. policy", 23),
             label(32, 65, "4,716 multi-candidate requests; fixed synthetic responses; current simultaneous grade policy", 14),
             label(32, 105, "Top-1 synthetic response (ranking metric)", 17),
             label(520, 105, "Request-level matching (same exposure set)", 17)]
    colors = ("#94a3b8", "#a9becf", "#4885a6", "#4885a6", "#4885a6", "#287a58")
    names = ("Score", "Distance", "Logistic", "Random forest", "LightGBM", "Service model")
    for idx, (method, name, color) in enumerate(zip(METHODS, names, colors, strict=True)):
        t = next(r for r in top if r["scenario"] == "original" and r["population"] == "multi" and r["method"] == method)
        p = next(r for r in rows if r["scenario"] == "original" and r["population"] == "multi"
                 and r["policy"] == "current" and r["method"] == method)
        y = 130 + idx * 44
        parts.extend([label(32, y + 15, name, 13),
                      f'<rect x="158" y="{y}" width="{t["top1_pct"] * 3:.2f}" height="20" rx="4" fill="{color}"/>',
                      label(165 + t["top1_pct"] * 3, y + 15, f'{t["top1_pct"]:.2f}%'),
                      f'<rect x="520" y="{y}" width="{p["matched_pct"] * 3:.2f}" height="20" rx="4" fill="#287a58"/>',
                      label(527 + p["matched_pct"] * 3, y + 15, f'{p["matched_pct"]:.2f}%')])
    parts.extend([label(32, 422, "Top-1 changes do not imply dispatch rate changes. No real driver response data.", 15),
                  label(32, 445, "Same winner, timing and exposed IDs verified request-by-request.", 14), "</g></svg>"])
    (REPORTS / "publication-comparison.svg").write_text("\n".join(parts) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    result, top = run()
    write_csv("publication-replay.csv", result)
    write_csv("publication-top1.csv", top)
    write_chart(result, top)
    for row in result:
        if row["population"] == "multi" and row["method"] == "score":
            print(row)
