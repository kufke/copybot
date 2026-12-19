"""넓은 백테스트(투자 지침 3단계)에 쓸 OKX 자료를 받는다 (2026-12-19).
1단계 `python fetch.py traders`: 코인 선물 리드 트레이더별 90일 하루 손익, 투자금, 지난 거래(약 95일), 열린 거래
   → data.json.gz. 지난 거래를 숨긴 사람은 '숨김'으로만 셈 (사용자 결정 12/19: 제외).
2단계 `python fetch.py prices START END [K N]`: 시험 기간에 등장한 코인의 5분봉 시가 → prices_K.json.gz
   (빨리 받으려고 N개로 나눠 동시에 받음. 끝에 1을 붙이면 뒤에서부터 받음, 코인마다 이어 받기 가능)
3단계 `python fetch.py merge START END`: 나눠 받은 것을 합치고 비트코인 1일봉을 더함 → prices.json.gz
받은 파일은 저장소에 올리지 않음."""
import gzip, json, os, sys, time
sys.path.insert(0, os.path.abspath('../..'))
from copybot.okx import OKXAPI
from copybot.util import DAY_MS

o = OKXAPI(req_per_sec=4, market_req_per_sec=8)
BAR = os.environ.get('BAR', '5m')  # 시세 간격 (12/19 3차 뒤: 실제 계좌처럼 3분으로 다시 받음, BAR=3m)
PRE = os.environ.get('PRE') or ('prices' if BAR == '5m' else f'prices{BAR}')  # 앞쪽 30일 시세는 PRE=pre3m


def load(p):
    return json.load(gzip.open(p, 'rt')) if os.path.exists(p) else None


def save(p, d):
    tmp = p + '.tmp'
    with gzip.open(tmp, 'wt') as f:
        json.dump(d, f)
    os.replace(tmp, p)


def traders():
    now = int(time.time() * 1000)
    ins = o.instruments('SWAP')
    leads = [x for x in o.lead_traders('SWAP') if not x['tradfi']]
    out, hidden = {}, 0
    for i, x in enumerate(leads):
        c = x['code']
        try:
            daily = o.daily_pnl(c, 'SWAP', 3)
            inv = o.stats(c, 'SWAP').get('invest', 0.0)
        except Exception as e:
            print('손익 실패', x['name'], e); continue
        try:
            hist = o.subpositions_history(c, now - 95 * DAY_MS, 'SWAP', 60)
            cur = o.current_subpositions(c, 'SWAP')
        except Exception:
            hidden += 1; continue
        iv = []
        for rows, is_open in ((hist, False), (cur, True)):
            for s in rows:
                m = ins.get(s['inst'])
                # 코인 선물만, 크기가 코인 개수로 정해지는 상품만(코인 담보 inverse는 뺌)
                if not m or m['ct_val'] <= 0 or s['open_t'] is None or m['category'] not in ('1', '') or m['ct_ccy'] == 'USD':
                    continue
                if not is_open and s['close_t'] is None:
                    continue
                size = s['contracts'] * m['ct_val'] * (1 if s['side'] == 'long' else -1)
                iv.append([s['id'], s['inst'], size, s['open_t'], None if is_open else s['close_t'], s['lever']])
        out[c] = {'name': x['name'], 'invest': inv, 'daily': daily, 'intervals': iv}
        if i % 20 == 0:
            print(i, len(leads), flush=True)
    save('data.json.gz', {'now': now, 'traders': out, 'hidden': hidden, 'n_leads': len(leads)})
    print('done', len(out), '명, 지난 거래 숨김', hidden, '명')


def coins(start, end):
    d = load('data.json.gz')
    return sorted({iv[1] for t in d['traders'].values() for iv in t['intervals']
                   if iv[3] < end and (iv[4] is None or iv[4] > start)} | {'BTC-USDT-SWAP'})


def prices(start, end, k=0, n=1, rev=0):
    path = f'{PRE}_{k}{"r" if rev else ""}.json.gz'
    P = load(path) or {'bars': {}}
    insts = [c for i, c in enumerate(coins(start, end)) if i % n == k][::-1 if rev else 1]
    print('코인', len(insts), '종', flush=True)
    for j, inst in enumerate(insts):
        if inst in P['bars']:
            continue
        try:
            cs = o.candles(inst, BAR, start, end)
        except Exception as e:
            print('시세 실패', inst, e); cs = []
        P['bars'][inst] = [[c[0], c[1]] for c in cs]
        save(path, P); print(j, len(insts), inst, len(cs), flush=True)
    print('done', len(P['bars']))


def merge(start, end, n):
    bars = {}
    for p in [f'{PRE}.json.gz'] + [f'{PRE}_{k}{r}.json.gz' for k in range(n) for r in ('', 'r')]:
        x = load(p)
        if x:
            bars.update({k: v for k, v in x['bars'].items() if v})
    btc = [[c[0], c[4]] for c in o.candles('BTC-USDT-SWAP', '1D', start - 200 * DAY_MS, end)]
    save(f'{PRE}.json.gz', {'bars': bars, 'btc_daily': btc})
    print('합침', len(bars), '종, 빠진 코인', sorted(set(coins(start, end)) - set(bars)))


if __name__ == '__main__':
    if sys.argv[1] == 'traders':
        traders()
    elif sys.argv[1] == 'prices':
        prices(int(sys.argv[2]), int(sys.argv[3]), *(int(x) for x in sys.argv[4:7]))
    else:
        merge(int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]))
