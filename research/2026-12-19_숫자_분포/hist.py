"""A3의 '이긴 날 비율'과 '번 돈÷잃은 돈'이 후보들 사이에 어떻게 퍼져 있는지 센다 (2026-12-19, 사용자 질문).
자료: fetch.py가 OKX 공개 창구(copytrading/public-pnl)에서 받은 코인 선물 리드 트레이더의 90일 날짜별 손익.
모으는 법: 지난 60일 동안 날마다 '그날까지 30일'을 잘라, 기록 28일 이상이고 30일 수익률이 플러스인 경우만 (같은 사람이 날마다 들어감).
이긴 날 비율 = 손익이 0이 아닌 날 중 수익 난 날의 비율. 사용: python fetch.py 다음 python hist.py"""
import json, numpy as np
D = json.load(open('okx19.json')); now = D['now']; DAY = 86400000; today0 = now - now % DAY
win, pf = [], []
for r in D['rows']:
    daily = {t: (p, q) for t, p, q in r['daily']}
    for k in range(60):
        E = today0 - k * DAY; days = [daily[t] for t in sorted(daily) if E - 30 * DAY <= t < E]
        if len(days) < 28: continue
        pn = [p for p, q in days]; rt = [q for p, q in days]
        if sum(rt) <= 0: continue
        nz = [p for p in pn if p != 0]
        if nz: win.append(100 * np.mean([p > 0 for p in nz]))
        pos = sum(p for p in pn if p > 0); neg = -sum(p for p in pn if p < 0)
        pf.append(pos / neg if neg > 0 else 99)
win = np.array(win); pf = np.array(pf)
bins = list(range(25, 101, 5)); h, _ = np.histogram(np.clip(win, 25, 99.9), bins=bins)
print(f"이긴 날 비율: 값 {len(win)}개")
for a, c in zip(bins, h): print(f"  {a}~{a+5}%: {100*c/len(win):.1f}%")
print("줄 세웠을 때 (100명 중 몇 번째): " + ", ".join(f"{q}번째 {np.percentile(win, q):.1f}%" for q in (20, 50)))
print("번 돈÷잃은 돈 줄 세웠을 때: " + ", ".join(f"{q}번째 {np.percentile(pf, q):.2f}" for q in (20, 31, 50)))
