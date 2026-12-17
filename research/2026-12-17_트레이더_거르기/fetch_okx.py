import sys,json; sys.path.insert(0,__import__('os').path.abspath('../..'))
from copybot.okx import OKXAPI
o=OKXAPI(req_per_sec=4); out=[]
L=[x for x in o.lead_traders() if not x['tradfi']]
import time; now=int(time.time()*1000); since=now-92*86400000
for i,x in enumerate(L):
    try:
        d=o.daily_pnl(x['code'],'SWAP',3); s=o.stats(x['code'])
    except Exception as e: print('fail',x['name'],e); continue
    try: h=o.subpositions_history(x['code'],since,max_pages=12)
    except Exception as e: h=None
    out.append(dict(x,daily=d,invest=s.get('invest'),trades=None if h is None else [(t['open_t'],t['close_t'],t['pnl'],t['margin']) for t in h]))
    if i%20==0: print(i,len(L),flush=True)
json.dump({'now':now,'rows':out},open('okx.json','w')); print('done',len(out),'hist hidden',sum(r['trades'] is None for r in out))
