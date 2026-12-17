import json, numpy as np, collections
D=json.load(open('okx.json')); R=D['rows']; DAY=86400000
print('트레이더',len(R),'| 거래 기록 공개',sum(r['trades'] is not None for r in R))
print('기록 길이(일) 분포',np.percentile([len(r['daily']) for r in R],[10,50,90]))
# 날짜별 손익 -> {day: (pnl, roi)}
for r in R: r['d']={int(t):(p,q) for t,p,q in r['daily']}
days=sorted({t for r in R for t in r['d']}); last=days[-1]; days=[t for t in days if t<last]  # 오늘(미완성) 제외
def feats(r,t,W=30):
    """t일 '전날까지'의 W일 기록만 사용(미래를 보지 않음)"""
    w=[r['d'][x] for x in range(t-W*DAY,t,DAY) if x in r['d']]
    if len(w)<W-2: return None
    p=np.array([a for a,_ in w]); q=np.array([b for _,b in w]); act=p!=0
    g=p[p>0].sum(); l=-p[p<0].sum()
    f=dict(days=act.sum(),win=(p>0).sum()/max(act.sum(),1),pf=g/l if l>0 else (9 if g>0 else 0),
           top=p.max()/p.sum() if p.sum()>0 else 9,sum=p.sum(),roi=q.sum(),last=p[-1],lastroi=q[-1])
    if r['trades'] is not None:
        tr=[x for x in r['trades'] if x[1] and t-W*DAY<=x[1]<t]; pn=np.array([x[2] for x in tr]) if tr else np.zeros(1)
        G=pn[pn>0].sum(); L=-pn[pn<0].sum(); f.update(n=len(tr),twin=(pn>0).mean(),tpf=G/L if L>0 else (9 if G>0 else 0),ttop=pn.max()/pn.sum() if pn.sum()>0 else 9)
    else: f.update(n=0,twin=0,tpf=0,ttop=9)
    return f
passA=lambda f: f['n']>=50 and f['twin']>=.55 and f['tpf']>=1.5 and f['ttop']<.4        # 저장소 권장 기준(거래 단위)
passB=lambda f: f['days']>=15 and f['win']>=.55 and f['pf']>=1.5 and f['top']<.4        # 같은 뜻을 하루 단위로
clip=lambda x: np.clip(x,-.2,.2)
res=collections.defaultdict(dict); cnt=collections.defaultdict(list)
for t in days:
    X=[(feats(r,t),r['d'].get(t)) for r in R]; X=[(f,o) for f,o in X if f and o]
    if len(X)<30: continue
    def put(k,S):
        cnt[k].append(len(S))
        if len(S)>=5: res[k][t]=np.mean([clip(o[1]) for f,o in S])
    top=lambda S,key,k=35: sorted([x for x in S if x[0][key]>0],key=lambda x:-x[0][key])[:k]
    put('전체 평균',X); put('지금 방식: 어제 수익 상위 35',top(X,'last')); put('어제 수익 상위 10',top(X,'last',10))
    A=[x for x in X if passA(x[0])]; B=[x for x in X if passB(x[0])]
    put('기준 통과(거래 단위)만',A); put('기준 통과(하루 단위)만',B); put('기준 탈락(하루 단위)',[x for x in X if not passB(x[0])])
    put('기준 통과 + 어제 수익 상위 35',top(B,'last')); put('30일 수익률 상위 35',top(X,'roi')); put('30일 수익률 상위 10',top(X,'roi',10))
base=res['전체 평균']; print('시험한 날',len(base))
print(f"{'방식':26s}{'평균 인원':>6s}{'하루 평균':>9s}{'이긴 날':>7s}  전체 대비 차이   t")
for k,v in res.items():
    ks=sorted(v); a=np.array([v[x] for x in ks]); d=a-np.array([base[x] for x in ks])
    tv=d.mean()/(d.std(ddof=1)/len(d)**.5) if d.std()>0 else 0
    print(f"{k:26s}{np.mean(cnt[k]):6.0f}{a.mean()*100:+8.3f}%{(a>0).mean()*100:6.0f}%  {d.mean()*100:+8.3f}%p  {tv:+.2f}  ({len(a)}일)")
