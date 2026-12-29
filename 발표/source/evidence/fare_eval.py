"""Estimate the November market quote, never a driver's acceptance or actual pay.
Usage: python fare_eval.py PRIVATE_ARCHIVE.zip --output report
Do not publish the archive. Writes only aggregate tables without place names or IDs.
"""
import os
for _var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_var] = "1"
import argparse
from pathlib import Path
import json
from zipfile import ZipFile
import numpy as np
import pandas as pd

SEED = 20261228
BLOCKS = 5
Y = '평균운임원'
VEHICLE = ['톤수','차종']
CAT = ['톤수','차종','출발시도','도착시도','출발시군구','도착시군구','추정통행차종']
KM, ROAD = '직선거리km','도로거리km'


def read(path):
    with ZipFile(path) as z:
        matches = [x for x in z.namelist() if x.endswith('/road_ready.csv')]
        if len(matches) != 1:
            raise ValueError('Expected a single prepared road sample')
        prefix = matches[0].rsplit('/', 1)[0] + '/'
        spec = json.loads(z.read(prefix + 'features.json'))
        data = pd.read_csv(z.open(matches[0]), encoding='utf-8-sig', low_memory=False)
    cols = spec['base_features'], spec['road_features'], spec['sensitivity_features']
    assert data.shape == (164989, 46) and data['경로판정'].eq('사용가능').all()
    assert data['기준월'].eq('2026-11').all() and data[Y].gt(0).all()
    assert not data.duplicated(['기준월','노선ID','톤수','차종']).any()
    assert data['노선ID'].nunique() == 5525 and data['왕복그룹ID'].nunique() == 2763
    assert [len(set(c)) for c in cols] == [21, 28, 25] and set(cols[0]) < set(cols[1])
    allowed = {'출발위도','출발경도','도착위도','도착경도','출발시도','도착시도','출발시군구','도착시군구',
               '위도차이','경도차이','동일시도','동일시군구','톤수','차종','명목톤수','냉장','냉동','리프트',
               '축차표기','플러스표기',KM,'추정통행차종',ROAD,'예상소요시간분','통행료원','우회율',
               '평균속도kmh','통행료원km'}
    assert set(cols[1]) == allowed and set(cols[1]).isdisjoint(spec['targets'])
    assert set(cols[2]) == allowed - {'추정통행차종','통행료원','통행료원km'}
    assert set(spec['targets']) == {'최소운임원','평균운임원','최대운임원'}
    assert set(spec['audit_only']).isdisjoint(allowed)
    assert data['보완매핑'].isin([0,1]).all() and data['보완매핑'].sum() == 22312
    assert data['명목톤수'].isna().sum() == 212
    assert data['명목톤수'].isna().equals(data['톤수'].eq('1톤미만'))
    assert not data[cols[1]].drop(columns='명목톤수').isna().any().any()
    assert data['통행료원'].eq(0).sum() == 11712
    for c in ['출발시군구','도착시군구']:
        data[c] = data[c].str.normalize('NFC').str.strip().str.replace(r'\s+', ' ', regex=True)
        assert data[c].ne('').all()
    return data, cols


def split(df):
    """Each route and all its vehicles enter evaluation once, both endpoint regions unseen."""
    a, b = df['출발시군구'], df['도착시군구']
    regions = sorted(set(a) | set(b))
    assert len(regions) == 60
    assert df["왕복그룹ID"].notna().all()
    order = np.random.default_rng(SEED).permutation(regions)
    groups = {name:i % BLOCKS for i, name in enumerate(order)}
    x, y = a.map(groups), b.map(groups)
    for i in range(BLOCKS):
        for j in range(i, BLOCKS):
            test = ((x == i) & (y == j)) | ((x == j) & (y == i))
            if not test.any():
                continue
            train = ~x.isin([i,j]) & ~y.isin([i,j])
            shared = (set(a[train]) | set(b[train])) & (set(a[test]) | set(b[test]))
            pair_overlap = set(df.loc[train,'왕복그룹ID']) & set(df.loc[test,'왕복그룹ID'])
            assert not shared and not pair_overlap and train.any()
            yield f'{i+1}-{j+1}', train, test


def metrics(actual, estimate):
    err = np.abs(estimate - actual)
    ratio = err / actual
    return dict(mae_won=round(float(err.mean()),2),mape_pct=round(float(ratio.mean()*100),3),
                within10_pct=round(float((ratio<=.10).mean()*100),3),
                within20_pct=round(float((ratio<=.20).mean()*100),3))


def fit(df, train, test, cols):
    """Same preprocessing and fit parameters with and without road inputs."""
    tr, va = df.loc[train, cols].copy(), df.loc[test, cols].copy()
    cat = [c for c in CAT if c in cols]
    num = [c for c in cols if c not in cat]
    # Under-one-ton vehicles have no measured nominal load; use the training fold only.
    fill = tr['명목톤수'].median()
    assert np.isfinite(fill)
    for part in (tr, va):
        part['명목톤수_누락'] = part['명목톤수'].isna().astype(float)
        part['명목톤수'] = part['명목톤수'].fillna(fill)
    num.append('명목톤수_누락')
    # Scaling, categories and unknown-category handling are learned only from training data.
    mean = tr[num].mean()
    std = tr[num].std(ddof=0).replace(0, 1)
    a = pd.get_dummies(tr[cat].astype(str), dtype=float)
    b = pd.get_dummies(va[cat].astype(str), dtype=float).reindex(columns=a.columns, fill_value=0)
    x = np.column_stack([((tr[num] - mean) / std).to_numpy(), a.to_numpy()])
    z = np.column_stack([((va[num] - mean) / std).to_numpy(), b.to_numpy()])
    y = df.loc[train,Y].to_numpy(dtype=float)
    ctr = x.mean(axis=0)
    x = x - ctr
    beta = np.linalg.solve(x.T @ x + 1.0 * np.eye(x.shape[1]), x.T @ (y-y.mean()))
    return (z-ctr) @ beta + y.mean()


def evaluate(df, cols, out):
    methods = ['median_vehicle','line_vehicle_straight','line_vehicle_road','ridge21','ridge28','ridge25']
    y = df[Y].to_numpy(float)
    pred = {key: np.full(len(df), np.nan) for key in methods}
    assigned = np.zeros(len(df), dtype=int)
    folds = []
    vehicles = {v:df['차량조합'].eq(v).to_numpy() for v in df['차량조합'].unique()}
    assert len(vehicles) == 32
    for fold, train, test in split(df):
        assigned[test] += 1
        # Simple benchmarks fitted independently for each vehicle category.
        for vehicle, mask in vehicles.items():
            use = train & mask
            pick = test & mask
            assert use.sum() > 1
            pred['median_vehicle'][pick] = np.median(y[use])
            for name, dist in [('line_vehicle_straight',KM),('line_vehicle_road',ROAD)]:
                gradient, intercept = np.polyfit(df.loc[use,dist], y[use], deg=1)
                pred[name][pick] = gradient * df.loc[pick,dist] + intercept
        for name, f in zip(['ridge21','ridge28','ridge25'], cols):
            pred[name][test] = fit(df, train, test, f)
        fold_summary = dict(fold=fold, train_rows=int(train.sum()), test_rows=int(test.sum()),
                            train_directions=df.loc[train,'노선ID'].nunique(),
                            test_directions=df.loc[test,'노선ID'].nunique(),
                            shared_regions=0, shared_route_pairs=0)
        folds.append(dict(**fold_summary, **{m:metrics(y[test],pred[m][test])['mae_won'] for m in methods}))
        print('Fold',fold, 'training',train.sum(), 'test',test.sum(), flush=True)
    assert np.all(assigned==1) and all(np.isfinite(arr).all() for arr in pred.values())
    masks = {'all':np.ones(len(df),bool),'straight_lt30km': df[KM]<30,
             'cold':(df['냉장']==1)|(df['냉동']==1),'refrigerated':df['냉장']==1,
             'frozen':df['냉동']==1}
    masks.update({'toll_class_supplemented':df['보완매핑'].eq(1),
                  'toll_class_default':df['보완매핑'].eq(0),
                  'nominal_tons_missing':df['명목톤수'].isna()})
    masks.update({v:df['차량조합'].eq(v) for v in sorted(df['차량조합'].unique())})
    rows = []
    for segment,mask in masks.items():
        for method in methods:
            if not mask.sum():
                continue
            rows.append(dict(segment=segment,method=method,rows=int(mask.sum()),
                             directions=df.loc[mask,'노선ID'].nunique(),
                             **metrics(y[mask],pred[method][mask])))
    summary = pd.DataFrame(rows)
    overall = summary.loc[summary.segment=='all']
    by_fold = pd.DataFrame(folds)
    out.mkdir(parents=True,exist_ok=True)
    for table,name in [(overall,'summary'),(summary,'segments'),(by_fold,'folds')]:
        table.to_csv(out/(name+'.csv'),index=False,encoding='utf-8-sig')
    print(overall.to_string(index=False))
    print('Distinct directions:',df['노선ID'].nunique(), 'regions: 60. No shared regions or route pairs.')
    print('Number of folds:',len(folds), 'lower MAE with 28 features:',sum(by_fold.ridge28<by_fold.ridge21))
    print('Lower MAE on road vs straight:',sum(by_fold.line_vehicle_road < by_fold.line_vehicle_straight),'of',len(folds),'folds')
    print('Numpy',np.__version__,'Pandas',pd.__version__,'seed',SEED)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('archive', type=Path)
    parser.add_argument('--output',type=Path,default=Path('report'))
    args = parser.parse_args()
    evaluate(*read(args.archive),args.output)
