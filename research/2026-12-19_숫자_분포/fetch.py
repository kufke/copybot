"""OKX 코인 선물 리드 트레이더 전원의 90일 날짜별 손익과 지난 거래를 받는다 (2026-12-19).
결과: okx19.json (저장소에 올리지 않음)"""
import sys, os, json, time
sys.path.insert(0, os.path.abspath('../..'))
from copybot.okx import OKXAPI
o = OKXAPI(req_per_sec=4)
L = [x for x in o.lead_traders() if not x['tradfi']]
now = int(time.time() * 1000); since = now - 92 * 86400000
out = []
for i, x in enumerate(L):
    try:
        d = o.daily_pnl(x['code'], 'SWAP', 3)
    except Exception as e:
        print('손익 실패', x['name'], e); continue
    try:
        h = o.subpositions_history(x['code'], since, max_pages=30)
        h = [(t['open_t'], t['close_t'], t['lever'], t['margin'], t['pnl']) for t in h]
    except Exception:
        h = None  # 지난 거래 비공개
    out.append(dict(code=x['code'], name=x['name'], daily=d, trades=h))
    if i % 20 == 0: print(i, len(L), flush=True)
json.dump({'now': now, 'rows': out}, open('okx19.json', 'w'))
print('done', len(out), '지난 거래 비공개', sum(r['trades'] is None for r in out))
