"""Run from the ieumro repo: PYTHONPATH=. python compare_time_features.py.
Uses only the repository's synthetic candidates and synthetic deadlines/labels.
"""
import csv, math, sys
from collections import defaultdict
from pathlib import Path
import numpy as np
import sklearn
import lightgbm
from sklearn.metrics import log_loss
from model.experiment import SEED, SPLIT, REPEATS, simulate, fit, rank
from model.scoring import score_candidate

out=Path(sys.argv[1]) if len(sys.argv)>1 else Path.cwd()
out.mkdir(parents=True,exist_ok=True)
totals=defaultdict(lambda:[0,0,0,0.0,0,0,0])
cases=[]
for seed in range(SEED,SEED+REPEATS):
    rows=simulate(seed)
    ids=np.array([r.request_id for r in rows])
    driver=np.array([r.driver_id for r in rows])
    rem=np.array([r.slack_min for r in rows])
    pre=np.array([r.preference for r in rows])
    km=np.array([r.distance_km for r in rows])
    fee=np.array([r.fee_per_km for r in rows])
    load=np.array([r.weight_kg/r.capacity_kg for r in rows])
    state=np.array([r.state for r in rows])
    train=ids<SPLIT
    rng=np.random.default_rng(seed+4_825_177)
    # Deadlines are request-level; reserve departure (next pickup minus transfer) is driver-level.
    # Only nonnegative limits are added, so eligibility/candidate pool stays fixed by construction.
    deadline=rng.choice([10,25,45,90,150],size=2500)[ids]
    has_deadline=(rng.random(2500)<0.30)[ids]
    depart=rng.integers(5,151,len(rows))
    slack=np.minimum(np.where(has_deadline,deadline,rem),np.where(state=='RESERVED',depart,rem))
    slack=np.minimum(slack,rem)
    assert (slack>=0).all() and (slack<=rem).all()
    base=np.column_stack([km,fee,np.zeros(len(rows)),load,pre])
    X={n:base.copy() for n in ['remaining_min','slack_min']}
    X['remaining_min'][:,2]=rem; X['slack_min'][:,2]=slack
    held=np.flatnonzero(~train)
    groups=np.split(held,np.flatnonzero(np.diff(ids[held]))+1)
    groups=[g for g in groups if len(g)>=2]
    assert not set(ids[train])&set(ids[held])
    diff=np.array([np.any(slack[g]!=rem[g]) for g in groups])
    formula=(0.25 - .06*km + (fee-1500)/600 + .85*pre - .55*(load>.85)+rng.normal(0,.5,len(rows)))
    u=rng.random(len(rows))
    score=np.full(len(rows),np.nan)
    for i in held:
        r=rows[i]
        score[i]=score_candidate(r.driver_id,r.state,r.distance_km,int(slack[i]),r.weight_kg,r.capacity_kg,r.preference)['score']
    for scenario,time_effect in [('no_time',0),('remaining_threshold',-1.2*(rem<45)),('slack_threshold',-1.2*(slack<45))]:
        y=(u<1/(1+np.exp(-(formula+time_effect)))).astype(int)
        preds={('DISTANCE','fixed'):-km,('score-v1.1','fixed_slack'):score}
        for f,D in X.items():
            for m,model in fit(D[train],y[train]).items():
                out_scores=np.full(len(rows),np.nan)
                out_scores[held]=model.booster_.predict(D[held],num_threads=1) if m=='LightGBM' else model.predict_proba(D[held])[:,1]
                preds[m,f]=out_scores
        for (m,f),p in preds.items():
            picked=np.array([g[rank(p[g],km[g],driver[g])[0]] for g in groups])
            t=totals[scenario,m,f]
            t[0]+=len(groups);t[1]+=int(y[picked].sum());t[2]+=int(diff.sum());t[4]+=int(y[picked[diff]].sum())
            if f in X:
                t[3]+=log_loss(y[held],p[held],normalize=False,labels=[0,1]);t[5]+=len(held)
            if f=='slack_min':
                other=preds[m,'remaining_min']
                alt=np.array([g[rank(other[g],km[g],driver[g])[0]] for g in groups])
                t[6]+=int((picked!=alt).sum())
                if scenario=='no_time' and m=='LightGBM' and not cases:
                    for g,i,j in zip(groups,alt,picked,strict=True):
                        if y[i]!=y[j] and np.any(slack[g]!=rem[g]):
                            cases.append(dict(seed=seed,scenario=scenario,request_id=int(ids[i]),remaining_choice=int(driver[i]),remaining_values=[int(rem[i]),int(slack[i]),int(y[i])],slack_choice=int(driver[j]),slack_values=[int(rem[j]),int(slack[j]),int(y[j])]))
                            break
fieldnames='response_assumption method input requests accepted top1_pct changed_context_requests changed_context_accepted changed_context_pct heldout_candidate_logloss top1_choice_changed requests_without_adjustment'.split()
with (out/'time_feature_comparison.csv').open('w',encoding='utf-8-sig',newline='') as f:
    w=csv.writer(f); w.writerow(fieldnames)
    for (s,m,k),(n,h,nd,ll,hd,rows,ch) in totals.items():
        assert n==4716
        row=[s,m,k,n,h,round(100*h/n,3),nd,hd,round(100*hd/nd,3),round(ll/rows,6) if rows else '',ch if k=='slack_min' else '',n-nd]
        w.writerow(row)
        print(*row,sep='\t')
print("versions:",sys.version.split()[0],np.__version__,sklearn.__version__,lightgbm.__version__)
print("example (remaining, slack, accepted):",cases)
