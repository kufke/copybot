import json, numpy as np, collections, sys
D=json.load(open('hl.json')); H=3600000; DAY=24*H
W=int(sys.argv[1]) if len(sys.argv)>1 else 14
def step(P,t):  # t 시각까지 '이미 나온' 마지막 값(미래를 보지 않음)
    i=np.searchsorted(P[:,0],t,side='right')-1
    return P[i,1] if i>=0 else None
T=[]
for r in D:
    m=r['month']
    if not m or len(m['pnl'])<25: continue
    P=np.array(m['pnl'],float); A=np.array(m['account_value'],float)
    L=np.array(r['all']['pnl'],float) if r['all'] and r['all']['pnl'] else None
    T.append(dict(a=r['a'],P=P,A=A,L=L,vm=r['vlm_m'],av_now=r['av_now']))
end=max(x['P'][-1,0] for x in T); grid=[end-k*DAY for k in range(29,-1,-1)]
print('받은 사람',len(D),'쓸 수 있는 사람',len(T),'| 지금 계좌 1천 달러 미만(거의 다 잃음 포함)',sum(x['av_now']<1e3 for x in T))
for x in T:
    x['g']=[step(x['P'],t) for t in grid]; x['v']=[step(x['A'],t) for t in grid]
    x['turn']=x['vm']/30/max(np.mean(x['A'][:,1]),1)
clip=lambda z: float(np.clip(z,-.2,.2))
res=collections.defaultdict(dict); med=collections.defaultdict(list); cnt=collections.defaultdict(list); blow=collections.defaultdict(list)
for i in range(W,len(grid)-1):
    X=[]
    for x in T:
        g,v=x['g'],x['v']
        if None in g[i-W:i+2] or v[i] is None or v[i]<1e4 or x['turn']>100: continue
        d=np.diff(np.array(g[i-W:i+1])); act=d!=0
        if act.sum()==0: continue
        G=d[d>0].sum(); Ls=-d[d<0].sum(); S=d.sum(); avm=np.mean([u for u in v[i-W:i+1] if u is not None]) or 1
        f=dict(days=act.sum(),win=(d>0).sum()/act.sum(),pf=G/Ls if Ls>0 else 9,top=d.max()/S if S>0 else 9,sum=S,roi=S/max(avm,1),last=d[-1],lastroi=d[-1]/v[i],long=None)
        if x['L'] is not None:
            t0=grid[i]-W*DAY; a=step(x['L'],t0); b=step(x['L'],t0-60*DAY)
            if a is not None and b is not None: f['long']=a-b
        X.append((f,(g[i+1]-g[i])/v[i]))
    ok=lambda f: f['days']>=W*.5 and f['win']>=.55 and f['pf']>=1.5 and f['top']<.4
    top=lambda S,key,k=35: sorted([x for x in S if x[0][key]>0],key=lambda x:-x[0][key])[:k]
    def put(k,S):
        cnt[k].append(len(S))
        if len(S)>=5:
            o=[clip(b) for _,b in S]; res[k][i]=np.mean(o); med[k].append(np.median(o)); blow[k]+= [b<-.2 for _,b in S]
    B=[x for x in X if ok(x[0])]; LG=[x for x in B if x[0]['long'] and x[0]['long']>0]
    put('전체 평균',X); put('지금 방식: 어제 수익 상위 35',top(X,'last')); put('어제 수익 상위 10',top(X,'last',10))
    put('기준 통과만',B); put('기준 탈락',[x for x in X if not ok(x[0])]); put('기준 통과 + 어제 수익 상위 35',top(B,'last'))
    put('기준 통과 + 그 전 60일도 이익',LG); put(f'{W}일 수익률 상위 35',top(X,'roi')); put(f'{W}일 수익액 상위 35',top(X,'sum'))
base=res['전체 평균']; print(f'관찰 {W}일, 시험한 날',len(base))
print(f"{'방식':24s}{'인원':>5s}{'하루평균':>9s}{'중간값':>9s}{'이긴날':>6s}{'20%이상 손실':>8s}  전체대비      t")
for k,v in res.items():
    ks=sorted(v); a=np.array([v[x] for x in ks]); d=a-np.array([base[x] for x in ks]); tv=d.mean()/(d.std(ddof=1)/len(d)**.5) if len(d)>1 and d.std()>0 else 0
    print(f"{k:24s}{np.mean(cnt[k]):6.0f}{a.mean()*100:+9.3f}%{np.mean(med[k])*100:+8.3f}%{(a>0).mean()*100:5.0f}%{np.mean(blow[k])*100:8.2f}%  {d.mean()*100:+8.3f}%p {tv:+.2f} ({len(a)}일)")
