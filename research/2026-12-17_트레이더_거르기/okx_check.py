import random
src=open('okx_test.py').read().split("clip=lambda")[0]; exec(src)
# 잣대: 다음 날 손익 ÷ 그 사람의 평소 하루 손익 크기(계좌가 큰 사람·작은 사람을 같은 자로 잼), 그리고 다음 날 이익이었는지
ALL=[]
for t in days:
    for r in R:
        f=feats(r,t); o=r['d'].get(t)
        if not f or not o: continue
        w=np.array([r['d'][x][0] for x in range(t-30*DAY,t,DAY) if x in r['d']]); s=np.abs(w).mean()
        if s<=0: continue
        ALL.append((t,r['code'],f,float(np.clip(o[0]/s,-3,3)),o[0]>0,o[0]!=0))
def grp(name):
    out=[]
    for t in days:
        X=[a for a in ALL if a[0]==t]
        if len(X)<30: continue
        top=lambda key,k: sorted([a for a in X if a[2][key]>0],key=lambda a:-a[2][key])[:k]
        out+={'전체':X,'지금 방식: 어제 수익 상위 35':top('last',35),'30일 수익률 상위 35':top('roi',35),'30일 수익액 상위 35':top('sum',35),'30일 번 돈÷잃은 돈 상위 35':top('pf',35),
              '기준 통과(하루 단위)':[a for a in X if passB(a[2])],'기준 통과(거래 단위)':[a for a in X if passA(a[2])]}[name]
    return out
dd=[t for t in days if sum(a[0]==t for a in ALL)>=30]; mid=dd[len(dd)//2]
print('시험한 날',len(dd)); base=grp('전체')
def m(S,f=lambda a:True): v=[a[3] for a in S if f(a)]; return np.mean(v) if v else np.nan
print(f"{'방식':26s}{'평소 대비 손익':>8s}{'이익 난 날':>8s}   앞 절반 / 뒤 절반   전체와 차이의 95% 범위(사람 단위)")
rng=random.Random(7)
for n in ['전체','지금 방식: 어제 수익 상위 35','30일 수익률 상위 35','30일 수익액 상위 35','30일 번 돈÷잃은 돈 상위 35','기준 통과(하루 단위)','기준 통과(거래 단위)']:
    S=grp(n); act=[a for a in S if a[5]]
    by=collections.defaultdict(lambda:[0,0.,0,0.])
    for a in base: by[a[1]][0]+=1; by[a[1]][1]+=a[3]
    for a in S: by[a[1]][2]+=1; by[a[1]][3]+=a[3]
    K=list(by); B=[]
    for _ in range(2000):
        z=np.sum([by[rng.choice(K)] for _ in K],axis=0); B.append(z[3]/max(z[2],1)-z[1]/z[0])
    print(f"{n:26s}{m(S):+8.3f}{np.mean([a[4] for a in act])*100:8.1f}%   {m(S,lambda a:a[0]<mid):+.3f} / {m(S,lambda a:a[0]>=mid):+.3f}   {np.percentile(B,2.5):+.3f} ~ {np.percentile(B,97.5):+.3f}   사람 {len({a[1] for a in S})}명")
