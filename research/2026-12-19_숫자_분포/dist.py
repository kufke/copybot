"""수익 결과는 보지 않고, 트레이더 '성향'의 분포만 보고 문턱 숫자를 정한다 (2026-12-19, 사용자 동의).
모집단: 지난 60일 동안 날마다 '그날까지 30일'을 잘라(창), 30일 수익률이 플러스인 트레이더×창 (= 후보가 될 수 있는 사람)
- A4 평균 레버리지: 창 안에서 연 거래들의 레버리지 평균 (거래 5건 이상)        → 높은 쪽 20%를 뺌
- A5 하루 평균 거래 수: 창 안에서 연 거래 수 ÷ 30                               → 높은 쪽 20%를 뺌
- A3 가장 큰 하루 이익 비중: 가장 많이 번 하루 ÷ 30일 손익 합                    → 높은 쪽 20%를 뺌
- A6 최근 7일 손익률: 창 끝 7일의 하루 손익률 합                                   → 낮은 쪽 20%를 뺌
그다음 오늘 기준으로 몇 명이 남는지 센다. A3의 '이긴 날'은 손익이 0이 아닌 날 중 비율.
사용: python fetch.py (약 4분) 다음 python dist.py"""
import json
import numpy as np
D = json.load(open('okx19.json')); now = D['now']; DAY = 86400000
today0 = now - now % DAY
P = {'A4': [], 'A5': [], 'A3': [], 'A6': []}
def window(r, E):
    daily = {t: (p, q) for t, p, q in r['daily']}
    return [daily[t] for t in sorted(daily) if E - 30 * DAY <= t < E]
for r in D['rows']:
    for E in [today0 - k * DAY for k in range(60)]:
        days = window(r, E)
        if len(days) < 28: continue
        pn = [p for p, q in days]; rt = [q for p, q in days]
        if sum(rt) <= 0: continue
        if sum(pn) > 0: P['A3'].append(max(pn) / sum(pn))
        P['A6'].append(sum(rt[-7:]))
        if r['trades'] is not None:
            tr = [t for t in r['trades'] if t[0] and E - 30 * DAY <= t[0] < E]
            P['A5'].append(len(tr) / 30)
            if len(tr) >= 5: P['A4'].append(float(np.mean([t[2] for t in tr if t[2]])))
T = {}
for k, q, name in [('A4', .8, '평균 레버리지(배)'), ('A5', .8, '하루 평균 거래(건)'), ('A3', .8, '가장 큰 하루 이익 ÷ 30일 합계'), ('A6', .2, '최근 7일 손익률')]:
    x = np.array(P[k]); T[k] = float(np.quantile(x, q))
    print(f"{k} {name}: 표본 {len(x)}  중간값 {np.median(x):.3g}  문턱 {T[k]:.3g}")
old = {'A4': np.mean(np.array(P['A4']) > 20), 'A5': np.mean(np.array(P['A5']) > 30),
       'A3': np.mean(np.array(P['A3']) >= 0.4), 'A6': np.mean(np.array(P['A6']) <= -0.10)}
print('예전 숫자로 걸리던 비율:', {k: f"{100*v:.0f}%" for k, v in old.items()})
# 오늘 기준 몇 명 남나
E = today0; n = hid = few = a45 = full = 0
for r in D['rows']:
    days = window(r, E)
    if len(days) < 28: continue
    pn = [p for p, q in days]; rt = [q for p, q in days]
    if sum(rt) <= 0: continue
    n += 1
    if r['trades'] is None: hid += 1; continue
    tr = [t for t in r['trades'] if t[0] and E - 30 * DAY <= t[0] < E]
    if len(tr) < 5: few += 1; continue
    a4 = np.mean([t[2] for t in tr if t[2]]) <= T['A4']; a5 = len(tr) / 30 <= T['A5']
    nz = [p for p in pn if p != 0]; pos = sum(p for p in pn if p > 0); neg = -sum(p for p in pn if p < 0)
    a3 = np.mean([p > 0 for p in nz]) >= 0.55 and (neg == 0 or pos / neg >= 1.5) and sum(pn) > 0 and max(pn) / sum(pn) < T['A3']
    a6 = sum(rt[-7:]) > T['A6']
    a45 += a4 and a5; full += a4 and a5 and a3 and a6
print(f"오늘 기준: 30일 플러스 {n}명 → 지난 거래 비공개 {hid}명, 30일 거래 5건 미만 {few}명 제외 → A4·A5 통과 {a45}명 → A3·A6까지 통과 {full}명")
