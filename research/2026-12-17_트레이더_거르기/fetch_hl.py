import sys,json,random,time; sys.path.insert(0,__import__('os').path.abspath('../..'))
from copybot.hyperliquid import HyperliquidAPI
a=HyperliquidAPI('https://api.hyperliquid.xyz','https://stats-data.hyperliquid.xyz/Mainnet/leaderboard',1100)
B=a.leaderboard(); U=[b for b in B if b['perf'].get('month',{}).get('vlm',0)>=3e6]
print('한 달 거래량 300만 달러 이상',len(U),flush=True)
random.seed(20261217); random.shuffle(U); U=U[:900]; out=[]; t=time.time()
for i,b in enumerate(U):
    try: p=a.portfolio(b['address'])
    except Exception as e: print('fail',e); continue
    out.append({'a':b['address'],'av_now':b['account_value'],'vlm_m':b['perf']['month']['vlm'],'month':p.get('perpMonth'),'all':p.get('perpAllTime')})
    if i%60==59: json.dump(out,open('hl.json','w')); print(i+1,round(time.time()-t),flush=True)
json.dump(out,open('hl.json','w')); print('done',len(out))
