import sys,time,random; sys.path.insert(0,__import__('os').path.abspath('../..'))
from copybot.okx import OKXAPI
o=OKXAPI(req_per_sec=4); L=[x for x in o.lead_traders() if not x['tradfi']]; random.seed(3); S=random.sample(L,12)
now=time.time()*1000
for x in S:
    try: h=o.subpositions_history(x['code'],0,max_pages=60)
    except Exception as e: print(x['name'][:18],'기록 비공개'); continue
    ts=[t['open_t'] for t in h if t['open_t']]
    print(f"{x['name'][:18]:18s} 리드 {x['lead_days']:4d}일  지난 거래 {len(h):5d}건  가장 오래된 거래 {(now-min(ts))/864e5 if ts else 0:6.0f}일 전")
