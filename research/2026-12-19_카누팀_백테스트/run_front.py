"""카누팀 앞쪽 30일 확인 (판정 기준 3단계, 사용자 동의 12/19 20:42). 사용: python run_front.py

고를 때 쓰지 않은 앞쪽 30일(9/21~10/20, 비트코인 85,888 → 84,502 거의 제자리)에서 같은 팀들을 다시 돌린다.
정한 것과 다른 점 (돌리기 전에 알리고 동의받음):
- 하루 손익 기록이 9/21부터라 한 달 기준 팀은 못 돌림 → 1,000팀 중 전날 기준·금일 기준 팀 663개만
- A4·A5는 처음에 30일보다 짧은 거래 기록으로 잼
- A6은 최근 7일 기록이 다 쌓인 사람부터 적용 (9/28부터)
- 전날 기준은 9/21에 '전날' 기록이 없어 9/22부터 사람을 고름
나머지 설정은 run.py와 같음.
"""
import gzip, json, os, sys
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import run as R  # noqa: E402
from copybot.guide_backtest import simulate  # noqa: E402

START, END = 1789920000000, 1792512000000  # 9/21 01:00 ~ 10/21 01:00 (한국시간)


def load_pre3m():
    P = json.load(gzip.open(os.path.join(R.SRC, 'pre3m.json.gz'), 'rt'))
    out, n = {}, (END - START) // R.STEP
    for inst, bars in P['bars'].items():
        m = {int(t): px for t, px in bars}
        xs, last = [], None
        for k in range(n):
            last = m.get(START + k * R.STEP, last)
            xs.append(last)
        out[inst] = (START, R.STEP, xs)
    return out, P['btc_daily']


def setup():
    R.setup()  # 트레이더 자료, A6 문턱(−0.19%)
    prices, btc = load_pre3m()
    days = sorted({d for t in R.G['T'].values() for d in t['daily'] if START <= d < END})
    R.G.update(prices=prices, btc=btc, days=days)


def front_cfg(team):
    return dict(R.team_cfg(team, R.G['thr']), a6_min_days=7)


def one(item):
    i, team = item
    data = {'traders': R.G['T2'], 'days': R.G['days'], 'btc_daily': R.G['btc']}
    return R.summarize(i, team, simulate(data, R.G['prices'], front_cfg(team)))


def main():
    setup()
    out = os.path.join(HERE, '결과_앞쪽.jsonl')
    done = {json.loads(l)['id'] for l in open(out, encoding='utf-8')} if os.path.exists(out) else set()
    teams = [x for x in R.sample_teams() if x[1]['basis'] in ('day', 'intraday_roi')]
    print(f"앞쪽 기간 {len(R.G['days'])}일, 시세 코인 {len(R.G['prices'])}종, 팀 {len(teams)}개", flush=True)
    if -1 not in done:
        b = R.baseline()
        with open(out, 'a', encoding='utf-8') as f:
            f.write(json.dumps(b, ensure_ascii=False) + '\n')
        print(f"OKX 기본 방식: 수익률 {b['ret']*100:+.2f}%  최대낙폭 {b['mdd']*100:.2f}%  샤프 {b['sharpe']:.3f}", flush=True)
    todo = [x for x in teams if x[0] not in done]
    with Pool(2) as pool, open(out, 'a', encoding='utf-8') as f:
        for k, r in enumerate(pool.imap_unordered(one, todo, chunksize=4), 1):
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
            f.flush()
            if k % 50 == 0:
                print(f"{k}/{len(todo)}팀 끝", flush=True)


if __name__ == '__main__':
    main()
