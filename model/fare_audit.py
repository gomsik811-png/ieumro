"""Audit the released fare model with held-out region predictions, not training fit.

Run: python -B -m model.fare_audit ARCHIVE --output model/reports/fare-audit
Only aggregate results are exported; the original data and identifiers stay local.
"""
import argparse
import hashlib
from html import escape
from pathlib import Path

from model import fare_train
from model import fare

import numpy as np
import pandas as pd

BINS = [0, 30, 100, 200, 300, 400, np.inf]
DISTANCES = ["0–<30", "30–<100", "100–<200", "200–<300", "300–<400", "400+"]
SOURCE = "출발시군구"
DEST = "도착시군구"
VEHICLE = "차량조합"
ROAD = "도로거리km"
TARGET = "평균운임원"
PAIR = "왕복그룹ID"
ROUTE = "노선ID"


def service_round(estimate):
    """Replicate integer-krw model output followed by backend preview rounding."""
    return ((np.rint(estimate).astype(np.int64) + 50) // 100) * 100


def summarize(df, keys, score):
    for name, frame in df.groupby(keys, observed=True, sort=True):
        name = name if isinstance(name, tuple) else (name,)
        keep = frame["served"].to_numpy()
        actual = frame[TARGET].to_numpy()[keep]
        pred = frame["road_pred"].to_numpy()[keep]
        est = frame["rounded"].to_numpy()[keep]
        straight = frame["straight_pred"].to_numpy()[keep]
        record = dict(zip(keys, name))
        record.update(rows=len(frame), supported=int(frame.supported.sum()),
                      heldout_served=int(keep.sum()),
                      unsupported_vehicle=int((~frame.supported).sum()),
                      heldout_out_of_range=int((frame.supported & ~frame.served).sum()),
                      full_model_out_of_range=int((frame.supported & ~frame.full_range).sum()),
                      full_model_served=int((frame.supported & frame.full_range).sum()))
        if len(actual):
            err = pred - actual
            record.update(mae_krw=np.abs(err).mean(),
                          p90_krw=np.percentile(np.abs(err), 90),
                          bias_krw=err.mean(), within10_pct=100*np.mean(np.abs(err) <= actual*.1),
                          underest_pct=100*np.mean(err < 0),
                          baseline_mae_krw=np.abs(straight-actual).mean(),
                          rounded_mae_krw=np.abs(est-actual).mean(),
                          round_max_delta_krw=np.max(np.abs(est-np.rint(pred))),
                          mean_target_krw=actual.mean())
        yield dict(scope=score, **record)


def audit(df):
    preds, in_range, folds = fare_train.candidates(df)
    df = df.copy()
    df["supported"] = df[VEHICLE].isin(fare.VEHICLES.values())
    df["served"] = df.supported & in_range
    df["fold"] = folds
    df["road_pred"], df["straight_pred"] = preds["road"], preds["straight"]
    df["rounded"] = service_round(df.road_pred)
    models = fare._parse(fare.ARTIFACT.read_bytes())
    df["full_range"] = False
    for label, model in models.items():
        matching = df[VEHICLE].eq(label)
        df.loc[matching, "full_range"] = df.loc[matching, ROAD].between(model["km"][0], model["km"][-1])
    df["origin_province"] = df[SOURCE].str.split().str[0]
    df["dest_province"] = df[DEST].str.split().str[0]
    df["distance_band_km"] = pd.cut(df[ROAD], bins=BINS, labels=DISTANCES, right=False)
    df["all_rows"] = "total"

    slices = [
        ("overall", ["all_rows"]), ("vehicle", [VEHICLE]),
        ("distance", ["distance_band_km"]),
        ("origin_province", ["origin_province"]),
        ("dest_province", ["dest_province"]),
        ("route_provinces", ["origin_province", "dest_province"]),
        ("origin_district", [SOURCE]), ("destination_district", [DEST]),
        ("vehicle_distance", [VEHICLE, "distance_band_km"]),
        ("held_out_fold", ["fold"]),
    ]
    tables = {}
    for tag, keys in slices:
        tables[tag] = pd.DataFrame(summarize(df, keys, tag))
    overall = tables["overall"].iloc[0]
    assert overall.rows == 164989 and overall.supported == 77180
    assert overall.heldout_served == 77124 and overall.heldout_out_of_range == 56
    assert abs(overall.mae_krw - 25354.80) < .01
    assert overall.round_max_delta_krw <= 50
    for tag, table in tables.items():
        assert table.rows.sum() == len(df), tag
        assert table.heldout_served.sum() == df.served.sum(), tag
    # Verify each region and route group is isolated; no individual routes are exported.
    folds_summary = []
    for fold, tr, va in fare_train.split(df):
        train_regions = set(df.loc[tr, SOURCE]) | set(df.loc[tr, DEST])
        test_regions = set(df.loc[va, SOURCE]) | set(df.loc[va, DEST])
        overlap = {
            "regions": len(train_regions & test_regions),
            "round_trip_groups": len(set(df.loc[tr, PAIR]) & set(df.loc[va, PAIR])),
            "directed_routes": len(set(df.loc[tr, ROUTE]) & set(df.loc[va, ROUTE])),
        }
        assert all(n == 0 for n in overlap.values()), (fold, overlap)
        folds_summary.append(dict(fold=fold, train_rows=int(tr.sum()), test_rows=int(va.sum()),
                                  train_regions=len(train_regions), test_regions=len(test_regions),
                                  **{k+"_overlap": v for k, v in overlap.items()}))
    assert sum(row["test_rows"] for row in folds_summary) == len(df)
    # Direction comparisons are observational only: route-pair ID and vehicle grouping.
    pair = df[df.served].groupby([PAIR, VEHICLE], observed=True).agg(
        n=(TARGET, "size"), actual_min=(TARGET, "min"), actual_max=(TARGET, "max"),
        road_min=(ROAD, "min"), road_max=(ROAD, "max"))
    pair = pair[pair.n == 2]
    same_km = pair[(pair.road_max-pair.road_min) <= .001]
    summary = {
        "paired_rows": len(pair)*2,
        "pair_groups": len(pair),
        "direction_fare_different_pairs": int((pair.actual_max > pair.actual_min).sum()),
        "median_absolute_direction_gap_krw": float(np.median(pair.actual_max-pair.actual_min)),
        "same_distance_pairs": len(same_km),
        "same_distance_changed_price_pairs": int((same_km.actual_max>same_km.actual_min).sum()),
    }
    return tables, pd.DataFrame(folds_summary), summary


def render_svg(tables, output):
    """Portable, source-independent SVG panels; no font/package downloads."""
    panels = [
        ("차량 조합별 (지역 분리 평가)", tables["vehicle"].query("heldout_served > 0").sort_values("mae_krw", ascending=False), VEHICLE),
        ("도로거리 구간(km)", tables["distance"], "distance_band_km"),
        ("출발 광역 지역", tables["origin_province"].sort_values("mae_krw", ascending=False), "origin_province"),
        ("도착 광역 지역", tables["dest_province"].sort_values("mae_krw", ascending=False), "dest_province"),
    ]
    w = 1140
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="HEIGHT" viewBox="0 0 {w} HEIGHT">',
             '<rect width="100%" height="100%" fill="#fff"/>',
             '<g font-family="Arial, Malgun Gothic, sans-serif" fill="#14243c">',
             '<text x="28" y="38" font-size="24" font-weight="bold">Fare-v1 | 2026년 11월 카고링크 시장 예상 운임</text>',
             '<text x="28" y="65" font-size="14">지역 분리 검증 · 지원 차종 및 학습 거리 범위 · 실제 계약 운임 아님</text>',
             '<rect x="28" y="80" width="16" height="12" fill="#20749b"/><text x="50" y="91" font-size="13">도로거리 회귀 MAE</text>',
             '<rect x="250" y="80" width="16" height="12" fill="#aab3be"/><text x="272" y="91" font-size="13">직선거리 회귀 MAE</text>']
    y = 120
    max_val = max(float(t[1][["mae_krw", "baseline_mae_krw"]].max().max()) for t in panels)
    for title, table, key in panels:
        lines.append(f'<text x="28" y="{y}" font-size="20" font-weight="bold">{escape(title)}</text>')
        y += 25
        for _, row in table.iterrows():
            label = str(row[key])
            a, b = row.mae_krw, row.baseline_mae_krw
            if not np.isfinite(a):
                continue
            lines.append(f'<text x="28" y="{y+13}" font-size="13">{escape(label)}</text>')
            lines.append(f'<rect x="270" y="{y}" width="{a/max_val*520:.1f}" height="10" fill="#20749b"/>')
            lines.append(f'<rect x="270" y="{y+12}" width="{b/max_val*520:.1f}" height="10" fill="#aab3be"/>')
            lines.append(f'<text x="805" y="{y+9}" font-size="12">{a:,.0f}원 (n={int(row.heldout_served):,})</text>')
            lines.append(f'<text x="805" y="{y+22}" font-size="12">{b:,.0f}원 (직선)</text>')
            y += 28
        y += 24
    lines.append("</g></svg>")
    output.write_text("\n".join(lines).replace("HEIGHT", str(y)) + "\n", encoding="utf-8", newline="\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output", type=Path, default=Path(__file__).parent/"reports"/"fare-audit")
    args = parser.parse_args()
    tables, folds, directions = audit(fare_train.read(args.archive))
    args.output.mkdir(parents=True, exist_ok=True)
    for scope, table in tables.items():
        table.to_csv(args.output/(scope+".csv"), index=False, float_format="%.4f", lineterminator="\n")
    folds.to_csv(args.output/"fold_isolation.csv", index=False, lineterminator="\n")
    pd.DataFrame([directions]).to_csv(args.output/"direction.csv", index=False, lineterminator="\n")
    render_svg(tables, args.output/"segments.svg")
    print("Archive SHA-256", hashlib.sha256(args.archive.read_bytes()).hexdigest())
    print(tables["overall"].to_string(index=False))
    print(directions)


if __name__ == "__main__":
    main()
