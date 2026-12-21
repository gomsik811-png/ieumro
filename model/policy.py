"""동일한 가상 후보로 공개 간격 세 가지를 비교한다. 실행 전 experiment.py를 실행한다."""
import csv
import hashlib
import json
import statistics as stats
from collections import defaultdict, Counter
from pathlib import Path

if __package__:
    from .scoring import opening_offsets, advance_after_rejections
else:
    from scoring import opening_offsets, advance_after_rejections

OUT = Path(__file__).resolve().parent / 'results'
TIMEOUT = 600


def behavior(candidate):
    """비교 방식과 무관하게 한 후보의 수락·거절·미응답과 공개 후 지연을 고정한다."""
    key = '/'.join(candidate[k] for k in ('seed', 'request_id', 'driver_id'))
    digest = hashlib.sha256(key.encode()).digest()
    delay = 5 + int.from_bytes(digest[:4], 'big') % 116
    action = 'accept' if candidate['accepted'] == '1' else (
        'reject' if digest[4] < 128 else 'silent')
    return action, delay


def replay(candidates, speed):
    # 공개 전 응답은 없고, 1초 이내 동시 수락의 모의 처리 순서는 작은 기사 번호 우선.
    start = {g: int(t * speed) for g, t in
             opening_offsets(c['grade'] for c in candidates).items()}
    todo = [(c, *behavior(c)) for c in candidates]
    rejected = set()
    while True:
        events = [(start[c['grade']] + delay, int(c['driver_id']), i)
                  for i, (c, action, delay) in enumerate(todo)
                  if action != 'silent' and i not in rejected]
        if not events or min(events)[0] >= TIMEOUT:
            return None, len(todo), None
        now, _, i = min(events)
        c, action, _ = todo[i]
        shown = sum(start[item['grade']] <= now for item, _, _ in todo)
        if action == 'accept':
            return now, shown, c
        rejected.add(i)
        if len(rejected) == shown and shown < len(todo):
            start = advance_after_rejections(start, now)


def write(name, rows):
    with (OUT / name).open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def run():
    groups = defaultdict(list)
    with (OUT / 'test_candidates.csv').open(encoding='utf-8-sig') as f:
        for c in csv.DictReader(f):
            groups[(c['seed'], c['request_id'])].append(c)
    many = {key: group for key, group in groups.items() if len(group) >= 2}
    assert len(many) == 4716
    # 같은 요청에서 두 모델이 고른 기사와 가상 수락을 직접 대조한다.
    def best(group, column):
        return min(group, key=lambda x: (-float(x[column]), float(x['distance_km']),
                                         int(x['driver_id'])))
    pair = Counter()
    for group in many.values():
        lgb, rf = (best(group, k) for k in ('p_lightgbm', 'p_random_forest'))
        pair['same_driver' if lgb['driver_id'] == rf['driver_id'] else 'different_driver'] += 1
        pair['lgb_' + lgb['accepted'] + '_rf_' + rf['accepted']] += 1
    assert pair['lgb_1_rf_0'] - pair['lgb_0_rf_1'] == 31
    (OUT / 'paired.json').write_text(json.dumps(pair, indent=2) + '\n', encoding='utf-8')
    summary, rounds = [], []
    for policy, speed in [('all', 0), ('half', .5), ('v0.7', 1)]:
        results = [(key[0], *replay(group, speed)) for key, group in many.items()]
        for seed in ['total', *sorted(set(row[0] for row in results))]:
            rows = [r for r in results if seed == 'total' or r[0] == seed]
            times = [t for _, t, _, _ in rows if t is not None]
            assigned = [d for _, _, _, d in rows if d is not None]
            item = dict(policy=policy, seed=seed, requests=len(rows), matched=len(times),
                        within_60s=sum(t <= 60 for t in times),
                        within_60s_pct=round(100 * sum(t <= 60 for t in times) / len(rows), 2),
                        median_seconds=stats.median(times),
                        p90_seconds=sorted(times)[(9 * len(times) - 1) // 10],
                        mean_shown=round(stats.mean(n for _, _, n, _ in rows), 3),
                        mean_score=round(stats.mean(float(c['score']) for c in assigned), 2),
                        mean_km=round(stats.mean(float(c['distance_km']) for c in assigned), 2),
                        assigned_grade_A=sum(c['grade'] == 'A' for c in assigned))
            (summary if seed == 'total' else rounds).append(item)
    # 최장 공개 대기 180초 + 최장 응답 지연 120초 < 공통 기한 600초
    assert all(s['matched'] == sum(any(c['accepted'] == '1' for c in g)
                                   for g in many.values()) for s in summary)
    write('policy_runs.csv', rounds)
    write('policy_summary.csv', summary)
    print(dict(pair), *summary, sep='\n')


if __name__ == '__main__':
    run()
