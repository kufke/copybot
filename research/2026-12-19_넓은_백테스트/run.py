"""(A5는 이 시험 때의 하루 거래 수 기준으로 다시 돌리도록 a5_mode=count를 넘김)
넓은 백테스트(투자 지침 3단계) 실행 (2026-12-19). 사용: python fetch.py traders → python run.py window → python fetch.py prices START END → python run.py
비교 기준 2개 + 조합 6개 → 가장 나은 조합(수익률 ÷ 최대 낙폭) 위에 안전장치 7개. 시험은 6 + 7 = 13번.
통과 조건(미리 정함): 비교 대상보다 수익률과 최대 낙폭이 둘 다 나음, 또는 최대 낙폭은 줄고 수익률은 1%p 넘게 나빠지지 않음."""
import gzip, json, os, sys, time
sys.path.insert(0, os.path.abspath('../..'))
from copybot.guide_backtest import simulate
from copybot.util import DAY_MS, fmt_kst

STEP = 5 * 60_000


def load_data():
    D = json.load(gzip.open('data.json.gz', 'rt'))
    T = {}
    for code, t in D['traders'].items():
        T[code] = {'name': t['name'], 'invest': t['invest'] or 0.0,
                   'daily': {int(a): (b, c) for a, b, c in t['daily']}, 'intervals': t['intervals']}
    now = D['now']
    all_days = sorted({d for t in T.values() for d in t['daily'] if d + DAY_MS <= now})
    first = all_days[0]
    days = [S for S in all_days if S >= first + 30 * DAY_MS and S + DAY_MS <= now]
    return D, T, days


def load_prices(start, end):
    P = json.load(gzip.open('prices.json.gz', 'rt'))
    out, n = {}, (end - start) // STEP
    for inst, bars in P['bars'].items():
        if not bars:
            continue
        m = {int(t): px for t, px in bars}
        xs, last = [], None
        for k in range(n):
            last = m.get(start + k * STEP, last)
            xs.append(last)
        out[inst] = (start, STEP, xs)
    return out, P['btc_daily']


def better(a, b):
    """a가 b보다 나은가 (통과 조건)."""
    return (a['ret'] > b['ret'] and a['mdd'] < b['mdd']) or (a['mdd'] < b['mdd'] and a['ret'] >= b['ret'] - 0.01)


def main():
    D, T, days = load_data()
    if len(sys.argv) > 1 and sys.argv[1] == 'window':
        print(days[0], days[-1] + DAY_MS); return
    prices, btc = load_prices(days[0], days[-1] + DAY_MS)
    data = {'traders': T, 'days': days, 'btc_daily': btc}
    lines = [f"기간 {fmt_kst(days[0])} ~ {fmt_kst(days[-1] + DAY_MS)} (KST), {len(days)}일",
             f"리드 트레이더 {D['n_leads']}명 중 지난 거래 공개 {len(T)}명 (숨김 {D['hidden']}명), 시세 받은 코인 {len(prices)}종", ""]
    R = {}

    def go(name, cfg):
        t = time.time()
        r = simulate(data, prices, dict(cfg, a5_mode='count'))['metrics']
        R[name] = r
        lines.append(f"{name:24s} 수익률 {r['ret']*100:+7.2f}%  최대낙폭 {r['mdd']*100:6.2f}%  하루흔들림 {r['daily_std']*100:5.2f}%  "
                     f"수수료 {r['fees']:7.1f}  매매 {r['fills']:5d}  평균노출 {r['avg_exposure']:.2f}배  평균인원 {r['avg_n']:.1f}  "
                     f"0명인날 {r['zero_days']}  ({time.time()-t:.0f}초)")
        print(lines[-1], flush=True)
        return r

    lines.append('[비교 기준]')
    go('OKX 기본 방식', {'basis': 'base_now', 'slot': None})
    go('30일 계좌 방식', {'basis': 'base_30', 'slot': None})
    lines.append('[조합 6가지] 통과 조건은 "OKX 기본 방식"과 비교')
    names = {'day': '1번 전날 수익률', 'roi30': '2번 30일 수익률', 'sharpe30': '3번 평균÷흔들림'}
    combos = {}
    for b in ('day', 'roi30', 'sharpe30'):
        for f, fn in (('cut', '바로 정리'), ('track', '끝까지 추적')):
            n = f"{names[b]}·{fn}"
            combos[n] = ({'basis': b, 'follow': f}, go(n, {'basis': b, 'follow': f}))
    for n, (_, r) in combos.items():
        lines.append(f"  {n}: {'통과' if better(r, R['OKX 기본 방식']) else '탈락'} (30일 계좌 방식과 비교: {'통과' if better(r, R['30일 계좌 방식']) else '탈락'})")
    key = lambda kv: kv[1][1]['ret'] / kv[1][1]['mdd'] if kv[1][1]['mdd'] > 0 else kv[1][1]['ret'] * 1e6
    best_name, (best_cfg, best) = max(combos.items(), key=key)
    lines.append(f"[안전장치 7가지] '{best_name}' 위에 하나씩 얹음 (수익률 ÷ 최대 낙폭이 가장 큰 조합). 통과 조건은 이 조합과 비교")
    safety = {'B1 계좌 낙폭 정지': {'B1': True}, 'B2 손절 몰림 정지': {'B2': True}, 'B3 거래별 손절': {'B3': True},
              'B4 전체 1배': {'max_total_leverage': 1.0}, 'B4 전체 2배': {'max_total_leverage': 2.0},
              'C1 큰 추세': {'C1': True}, 'C2 흔들림 맞춤': {'C2': True}}
    for n, extra in safety.items():
        r = go(n, dict(best_cfg, **extra))
        lines.append(f"  {n}: {'통과' if better(r, best) else '탈락'}")
    lines.append('시험 횟수: 13번 (조합 6 + 안전장치 7). 비교 기준 2개는 시험 횟수에 넣지 않음')
    open('결과.txt', 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    json.dump(R, open('결과.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
