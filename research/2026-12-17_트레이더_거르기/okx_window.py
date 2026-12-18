import json, numpy as np, collections, random
D=json.load(open('okx.json')); R=[r for r in D['rows']]; DAY=86400000
for r in R: r['d']={int(t):(p,q) for t,p,q in r['daily']}
days=sorted({t for r in R for t in r['d']}); days=days[:-1]
WS=[1,7,14,30,60]
def run(test_days):
    out={}
    for W in WS:
        rows=[]
        for t in test_days:
            X=[]
            for r in R:
                o=r['d'].get(t); w=[r['d'][x] for x in range(t-W*DAY,t,DAY) if x in r['d']]
                n=[r['d'][x][0] for x in range(t-30*DAY,t,DAY) if x in r['d']]  # 잣대: 평소 하루 손익 크기(모든 기간에 같은 30일 잣대)
                if not o or len(w)<max(1,W-2) or len(n)<28: continue
                s=np.abs(n).mean()
                if s<=0: continue
                X.append((sum(q for _,q in w),float(np.clip(o[0]/s,-3,3)),o[0]>0,o[0]!=0,r['code']))
            if len(X)<30: continue
            top=sorted([x for x in X if x[0]>0],key=lambda x:-x[0])[:35]
            base=np.mean([x[1] for x in X])
            rows.append((t,np.mean([x[1] for x in top]),np.mean([x[2] for x in top if x[3]]),base))
        a=np.array([(m,w,b) for _,m,w,b in rows]); d=a[:,0]-a[:,2]
        h=len(a)//2
        out[W]=(len(a),a[:,1].mean(),a[:,0].mean(),d.mean(),d.mean()/(d.std(ddof=1)/len(d)**.5),d[:h].mean(),d[h:].mean())
    return out
lbl={1:'어제 하루 (지금 방식과 비슷)',7:'7일',14:'14일',30:'30일',60:'60일'}
common=[t for t in days if t>=days[0]+62*DAY]
for name,TD in [('각 기간이 쓸 수 있는 모든 날',days),(f'모든 기간이 같은 날로 비교 (최근 {len(common)}일)',common)]:
    print('###',name); print(f"{'고르는 기간':18s}{'날수':>4s}{'이익 낸 비율':>10s}{'평소 대비 손익':>10s}{'전체와 차이':>10s}{'t':>6s}  앞절반/뒤절반")
    for W,(n,win,m,d,t,a,b) in run(TD).items(): print(f"{lbl[W]:18s}{n:4d}{win*100:9.1f}%{m:+10.3f}{d:+10.3f}{t:+6.2f}  {a:+.3f}/{b:+.3f}")
