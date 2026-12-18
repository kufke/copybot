import json, numpy as np
D=json.load(open('okx.json')); R=D['rows']; DAY=86400000
for r in R: r['d']={int(t):(p,q) for t,p,q in r['daily']}
days=sorted({t for r in R for t in r['d']})[:-1]
def pick(t,W):
    X=[]
    for r in R:
        o=r['d'].get(t); w=[r['d'][x] for x in range(t-W*DAY,t,DAY) if x in r['d']]
        n=[r['d'][x][0] for x in range(t-30*DAY,t,DAY) if x in r['d']]
        if not o or len(w)<max(1,W-2) or len(n)<28: continue
        s=np.abs(n).mean()
        if s>0: X.append((sum(q for _,q in w),float(np.clip(o[0]/s,-3,3))))
    top=sorted([x for x in X if x[0]>0],key=lambda x:-x[0])[:35]
    return (np.mean([x[1] for x in top]), np.mean([x[1] for x in X])) if len(X)>=30 else None
rows=[(pick(t,30),pick(t,1)) for t in days]; rows=[(a,b) for a,b in rows if a and b]
for name,d in [('30일 방식과 지금 방식(어제 하루)의 차이',np.array([a[0]-b[0] for a,b in rows])),('30일 방식과 전체 평균의 차이',np.array([a[0]-a[1] for a,b in rows]))]:
    k=d.mean()/d.std(ddof=1)
    print(f"{name}: {len(d)}일, 하루 평균 차이 {d.mean():+.3f}, 하루 흔들림 {d.std(ddof=1):.3f}")
    for f,lab in [(1,'시험만큼 효과가 있으면'),(0.5,'효과가 절반이면'),(0.25,'효과가 4분의 1이면')]:
        kk=k*f; print(f"   {lab}: 운이 아니라고 말하려면 약 {4/kk**2:.0f}일, 진짜 효과를 놓치지 않으려면(80%) 약 {7.85/kk**2:.0f}일")
