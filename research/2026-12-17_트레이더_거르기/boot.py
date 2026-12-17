import re,random,numpy as np
s=open('hl_test.py').read().split("base=res['전체 평균']")[0]
s=s.replace("f=dict(days","f=dict(who=x['a'],days")
s=s.replace("    def put(k,S):","    ALL.extend((f['who'],ok(f),bool(ok(f) and f['long'] and f['long']>0),b<-.2,clip(b)) for f,b in X)\n    def put(k,S):")
ALL=[]; exec(s)
import collections
by=collections.defaultdict(list); [by[a[0]].append(a[1:]) for a in ALL]; K=list(by); rng=random.Random(1)
def stat(keys):
    r=[y for k in keys for y in by[k]]; f=lambda sel,j: np.mean([y[j] for y in r if sel(y)]) if any(sel(y) for y in r) else np.nan
    return f(lambda y:y[0],2)-f(lambda y:not y[0],2), f(lambda y:y[1],2)-f(lambda y:not y[0],2), f(lambda y:y[0],3)-f(lambda y:not y[0],3)
obs=stat(K); B=np.array([stat([rng.choice(K) for _ in K]) for _ in range(1000)])
for n,o,c in zip(['기준 통과-탈락: 20%이상 손실 비율','통과+60일 이익-탈락: 20%이상 손실 비율','기준 통과-탈락: 하루 수익률'],obs,B.T): print(f"{n}: {o*100:+.2f}%p, 95% 범위 {np.nanpercentile(c,2.5)*100:+.2f} ~ {np.nanpercentile(c,97.5)*100:+.2f}")
print('통과한 사람 수',sum(any(y[0] for y in v) for v in by.values()),'/',len(by))
