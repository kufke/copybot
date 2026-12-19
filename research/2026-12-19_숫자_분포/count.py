"""30일 기준(고르는 기준 2·3번)에서 거르기를 거친 뒤 날마다 몇 명이 남는지 센다 (2026-12-19).
지난 60일 날마다, 지난 거래 공개 + 30일 수익률 플러스 + 기록 28일 이상 + 30일 거래 5건 이상인 사람 중에서 셈.
수익 결과는 보지 않음. 사용: python fetch.py 다음 python count.py"""
import json, numpy as np
D = json.load(open('okx19.json')); now = D['now']; DAY = 86400000; today0 = now - now % DAY
T = {'A4': 64, 'A5': 2.97, 'A3': 1.61, 'A6': -0.0014}
res = {'A4·A5만': [], 'A4·A5·A6': [], 'A4·A5·A3': [], 'A4·A5·A3·A6 (지금 결정)': []}
for k in range(60):
    E = today0 - k * DAY; c = dict.fromkeys(res, 0)
    for r in D['rows']:
        if r['trades'] is None: continue
        daily = {t: (p, q) for t, p, q in r['daily']}; days = [daily[t] for t in sorted(daily) if E - 30 * DAY <= t < E]
        if len(days) < 28: continue
        pn = [p for p, q in days]; rt = [q for p, q in days]
        if sum(rt) <= 0: continue
        tr = [t for t in r['trades'] if t[0] and E - 30 * DAY <= t[0] < E]
        if len(tr) < 5: continue
        if not (np.mean([t[2] for t in tr if t[2]]) <= T['A4'] and len(tr) / 30 <= T['A5']): continue
        nz = [p for p in pn if p != 0]; pos = sum(p for p in pn if p > 0); neg = -sum(p for p in pn if p < 0)
        a3 = np.mean([p > 0 for p in nz]) >= 0.55 and (neg == 0 or pos / neg >= 1.5) and sum(pn) > 0 and max(pn) / sum(pn) < T['A3']
        a6 = sum(rt[-7:]) > T['A6']
        c['A4·A5만'] += 1; c['A4·A5·A6'] += a6; c['A4·A5·A3'] += a3; c['A4·A5·A3·A6 (지금 결정)'] += a3 and a6
    for x in res: res[x].append(c[x])
for x, v in res.items():
    v = np.array(v); print(f"{x}: 중간값 {np.median(v):g}명, 최소 {v.min()}, 최대 {v.max()}, 10명 채운 날 {(v >= 10).sum()}일")
