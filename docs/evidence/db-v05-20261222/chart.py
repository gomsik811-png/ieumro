import csv, sys
from pathlib import Path
import matplotlib.pyplot as p
d=Path(sys.argv[1])
rows=list(csv.DictReader((d/'time_feature_comparison.csv').open(encoding='utf-8-sig')))
models=['LogisticRegression','RandomForest','LightGBM']
scenes=['no_time','remaining_threshold','slack_threshold']
labels=['No time effect','Work-end buffer drives response','Deadline / booking buffer drives response']
p.rcParams.update({'font.size':12,'axes.spines.top':False,'axes.spines.right':False})
fig,ax=p.subplots(1,figsize=(11,5.4))
colors=['#1976A4','#329566','#784DB2']
for i,(model,color) in enumerate(zip(models,colors)):
    points=[]
    for s in scenes:
        q={r['input']:int(r['accepted']) for r in rows if r['method']==model and r['response_assumption']==s}
        points.append(100*(q['slack_min']-q['remaining_min'])/4716)
    y=[j+(i-1)*.22 for j in range(len(scenes))]
    ax.barh(y,points,height=.17,color=color,label=model)
    for x,j in zip(points,y):
        ax.annotate(f'{x:+.2f}',(x,j),xytext=(6 if x>=0 else -6,0),textcoords='offset points',ha='left' if x>=0 else 'right',va='center',fontsize=10,color='#18273A')
ax.set(yticks=range(3),yticklabels=labels,xlim=(-.68,1.92),xlabel='Top-1 synthetic acceptance change (percentage points)')
ax.axvline(0,color='#5f6c78',lw=.8)
ax.invert_yaxis()
ax.grid(axis='x',alpha=.2)
ax.legend(loc='upper right',frameon=False,fontsize=10)
fig.text(.02,.95,'slack_min versus remaining_min',fontsize=20,weight='bold')
fig.text(.02,.89,'Same 4,716 held-out requests per assumption; no actual driver responses.',fontsize=11,color='#475569')
fig.subplots_adjust(left=.37,right=.95,bottom=.15,top=.82)
for ext in ('png','svg'): fig.savefig(d/f'time_feature_comparison.{ext}',dpi=150)
