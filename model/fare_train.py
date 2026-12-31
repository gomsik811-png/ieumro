"""Run at repository root with python -m model.fare_train APC_EDA_최종_202611.zip."""
import argparse
import json
import os
from pathlib import Path
from zipfile import ZipFile

for name in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[name] = "1"

import numpy as np
import pandas as pd

from model.fare import ARTIFACT, MONTH, VEHICLES, VERSION, _digest, _parse


SEED = 20261228
METHODS = ("median", "straight", "road", "curve20", "curve40", "robust", "spline")
LABELS = list(VEHICLES.values())


def read(archive):
    with ZipFile(archive) as z:
        name = "APC_EDA/results/final/road_ready.csv"
        if z.namelist().count(name) != 1 or z.getinfo(name).file_size > 100_000_000:
            raise ValueError("unexpected input archive")
        with z.open(name) as stream:
            df = pd.read_csv(stream, encoding="utf-8-sig", usecols=[
                "기준월", "노선ID", "왕복그룹ID", "차량조합", "경로판정",
                "출발시군구", "도착시군구", "직선거리km", "도로거리km", "평균운임원",
            ])
    for key in ("출발시군구", "도착시군구"):
        df[key] = df[key].str.normalize("NFC").str.strip().str.replace(r"\s+", " ", regex=True)
    numbers = df[["직선거리km", "도로거리km", "평균운임원"]].to_numpy()
    if (len(df) != 164989 or df.isna().any().any()
            or not df["기준월"].eq(MONTH).all() or not df["경로판정"].eq("사용가능").all()
            or not (np.isfinite(numbers) & (numbers > 0)).all()
            or df.duplicated(["노선ID", "차량조합"]).any()
            or df["노선ID"].nunique() != 5525 or df["왕복그룹ID"].nunique() != 2763
            or df["차량조합"].nunique() != 32 or not set(LABELS) <= set(df["차량조합"])):
        raise ValueError("expected final November APC road sample")
    return df


def split(df):
    a, b = df["출발시군구"], df["도착시군구"]
    regions = sorted(set(a) | set(b))
    if len(regions) != 60 or not all(regions):
        raise ValueError("expected 60 regions")
    order = np.random.default_rng(SEED).permutation(regions)
    groups = {name: i % 5 for i, name in enumerate(order)}
    x, y = a.map(groups), b.map(groups)
    for i in range(5):
        for j in range(i, 5):
            test = ((x == i) & (y == j)) | ((x == j) & (y == i))
            train = ~x.isin([i, j]) & ~y.isin([i, j])
            shared = (set(a[train]) | set(b[train])) & (set(a[test]) | set(b[test]))
            pairs = set(df.loc[train, "왕복그룹ID"]) & set(df.loc[test, "왕복그룹ID"])
            if shared or pairs or not train.any() or not test.any():
                raise ValueError("invalid or overlapping folds")
            yield f"{i+1}-{j+1}", train.to_numpy(), test.to_numpy()


def curve(km, fare, bins):
    """Ordered median knots. A flat segment replaces any drop in the estimates."""
    idx = np.argsort(km, kind="stable")
    parts = np.array_split(idx, min(bins, len(idx)//10))
    x = np.array([np.median(km[p]) for p in parts])
    y = np.array([np.median(fare[p]) for p in parts])
    # Coalesce tied distances, then use the nearest median at the two edges.
    knots = np.unique(x)
    values = np.maximum.accumulate([np.median(y[x == k]) for k in knots])
    bound = np.unique(np.r_[km.min(), knots, km.max()])
    return bound, np.interp(bound, knots, values)


def fitted_line(km, fare, method):
    """Store only knot pairs; the same interpolation is used for every fitted family."""
    if method.startswith("curve"):
        return curve(km, fare, int(method[5:]))
    bounds = np.array([km.min(), km.max()])
    if method == "road":
        return bounds, np.polyval(np.polyfit(km, fare, deg=1), bounds)
    # Fit continuous lines with three additional breaks for the optional spline.
    breaks = np.array([50., 150., 300.] if method == "spline" else [])
    breaks = breaks[(bounds[0] < breaks) & (breaks < bounds[1])]

    def design(d):
        return np.column_stack([np.ones_like(d), d, np.maximum(d[:, None] - breaks, 0)])

    x = design(km)
    beta = np.linalg.lstsq(x, fare, rcond=None)[0]
    # Approximate least absolute deviations; avoid infinite weights at zero residual.
    for _ in range(12):
        weights = 1 / np.sqrt(np.maximum(np.abs(fare - x @ beta), 1000))
        beta = np.linalg.lstsq(x * weights[:, None], fare * weights, rcond=None)[0]
    knots = np.r_[bounds[0], breaks, bounds[1]]
    return knots, np.maximum.accumulate(np.maximum(1, design(knots) @ beta))


def candidates(df):
    masks = {v: df["차량조합"].eq(v).to_numpy() for v in df["차량조합"].unique()}
    straight, road, fare = (df[c].to_numpy(float) for c in ("직선거리km", "도로거리km", "평균운임원"))
    predicted = {m: np.full(len(df), np.nan) for m in METHODS}
    in_range = np.zeros(len(df), bool)
    folds = np.full(len(df), "", dtype="U3")
    for fold, train, test in split(df):
        if (folds[test] != "").any():
            raise ValueError("duplicate evaluation")
        folds[test] = fold
        for mask in masks.values():
            tr, va = train & mask, test & mask
            if tr.sum() < 20:
                raise ValueError("too few training examples")
            if not va.any():
                continue
            d, f = road[tr], fare[tr]
            in_range[va] = (road[va] >= d.min()) & (road[va] <= d.max())
            predicted["median"][va] = np.median(f)
            for name, dist in (("straight", straight), ("road", road)):
                slope, intercept = np.polyfit(dist[tr], f, deg=1)
                predicted[name][va] = slope * dist[va] + intercept
            for method in METHODS[3:]:
                predicted[method][va] = np.interp(road[va], *fitted_line(d, f, method))
    if (folds == "").any() or not all(np.isfinite(v).all() for v in predicted.values()):
        raise ValueError("incomplete evaluation")
    return predicted, in_range, folds


def train(df, out):
    predictions, in_range, folds = candidates(df)
    target = df["평균운임원"].to_numpy()
    eligible = df["차량조합"].isin(LABELS).to_numpy()
    served = eligible & in_range
    scopes = {"all": np.ones(len(df), bool), "supported": eligible,
              "served": served, "served_short": served & (df["직선거리km"].to_numpy() < 30)}
    scopes.update({v: served & df["차량조합"].eq(v).to_numpy() for v in LABELS})
    scopes.update({"fold_" + f: served & (folds == f) for f in np.unique(folds)})
    rows = []
    for name, pred in predictions.items():
        for scope, keep in scopes.items():
            e = np.abs(pred[keep] - target[keep])
            rows.append(dict(scope=scope, method=name, rows=int(keep.sum()),
                             mae_krw=round(float(e.mean()), 2), p90_abs_krw=round(float(np.percentile(e, 90)), 2),
                             within10_pct=round(100 * float(np.mean(e <= target[keep] * .1)), 3)))
    report = pd.DataFrame(rows)
    metrics = report.pivot(index="scope", columns="method", values="mae_krw")
    if abs(metrics.loc["all", "road"] - 33164.29) > 0.01:
        raise ValueError("original distance baseline did not reproduce")
    # Among low-complexity monotone candidates require an MAE gain over ordinary regression.
    pick = min(METHODS[3:], key=lambda m: metrics.loc["served", m])
    if metrics.loc["served", pick] > .99 * metrics.loc["served", "road"]:
        pick = "road"
    print(report[report.scope.isin(["all", "supported", "served", "served_short"])].to_string(index=False))
    print(metrics.loc[LABELS].to_string())
    print("Selected:", pick)
    if pick != "road":
        raise ValueError("a candidate cleared the release threshold; review before publishing a new version")
    models = {}
    for label in LABELS:
        sample = df.loc[df["차량조합"].eq(label)]
        x, y = fitted_line(sample["도로거리km"].to_numpy(), sample["평균운임원"].to_numpy(), pick)
        models[label] = dict(km=x.round(6).tolist(), krw=y.tolist(),
                             count=int(scopes[label].sum()), mae=round(metrics.loc[label, pick]))
    data = dict(version=VERSION, month=MONTH, vehicles=models)
    data["sha256"] = _digest(data)
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    _parse(raw.encode("utf-8"))
    out = Path(out)
    (out / "reports").mkdir(exist_ok=True, parents=True)
    (out / "artifacts").mkdir(exist_ok=True, parents=True)
    report.to_csv(out / "reports" / "fare-validation.csv", index=False, lineterminator="\n")
    (out / "artifacts" / ARTIFACT.name).write_text(raw, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output", type=Path, default=Path(__file__).parent)
    args = parser.parse_args()
    train(read(args.archive), args.output)
