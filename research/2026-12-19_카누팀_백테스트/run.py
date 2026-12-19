"""카누팀 백테스트 (투자 지침 새 틀, 사용자 결정 12/19 19:24·19:32).

'이기적 유전자'의 코치 방식: 조건·장치(선수)를 무작위로 섞은 팀 1,000개를 59일 동안 돌리고,
어떤 선수가 탄 팀이 꾸준히 샤프 점수가 높은지 본다. 사용: python run.py [팀 수]

틀 (사용자):
- 누구를 따라 살 것인가 (1차 후보 35명): 전날 기준(전날 손익÷투자금) / 금일 기준(금일 손익÷투자금) / 한 달 기준(지난 30일 하루 손익÷투자금의 평균÷흔들림)
- 거르기 (2차 후보): A4 고레버리지(평균 64배 초과), A5 초단타(보유 시간 중간값 3시간 미만), A6 최근 부진(7일 손익÷투자금 −0.19% 이하) — 각각 켜고 끄기
- 살아남은 전부를 똑같이 나눠 따라 하기 / 상위 10명(한 사람 10분의 1, 남으면 현금)
- 전날·금일 기준은 30분마다, 한 달 기준은 하루마다 순위 갱신. 3분마다 확인
- 순위에서 빠지면 바로 팔기 / 끝까지 추적
- 안전장치 B1·B2·B3 켜고 끄기, B4 전체 상한 1·2·3배. 가감장치 C1·C2 켜고 끄기
Claude가 정한 세부 (돌리기 전에 알림, 12/19): 거래 5건 미만이면 A4·A5를 잴 수 없어 그 거르기를 켠 팀에서 뺌,
금일 기준은 명단이 비면 3분마다 다시 고름, 점수가 0 이하인 사람은 순위에 넣지 않음, 공통 규칙(코인 하나 1배, 0.2% 이하 차이는 매매 안 함) 그대로.
단순화 (4차와 같음): 금일 손익은 직접 계산(수수료·펀딩비 없음), 지난 거래 공개 84명만, 투자금은 오늘 값.
"""
import gzip, importlib.util, itertools, json, os, random, sys
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, '..', '2026-12-19_넓은_백테스트')
sys.path.insert(0, os.path.join(HERE, '..', '..'))
from copybot.guide_backtest import daily_returns, sharpe, simulate  # noqa: E402
from copybot.util import DAY_MS  # noqa: E402

STEP = 3 * 60_000
SEED, N_TEAMS = 1219, 1000

# 선수(조건·장치)와 고를 수 있는 값
OPTIONS = {
    'basis': ['day', 'intraday_roi', 'sharpe30'],
    'A4': [False, True], 'A5': [False, True], 'A6': [False, True],
    'count': ['all', 'top10'],
    'follow': ['cut', 'track'],
    'B1': [False, True], 'B2': [False, True], 'B3': [False, True],
    'B4': [1.0, 2.0, 3.0],
    'C1': [False, True], 'C2': [False, True],
}
NAMES = {'basis': {'day': '전날 기준', 'intraday_roi': '금일 기준', 'sharpe30': '한 달 기준'}}


def _load(mod):
    spec = importlib.util.spec_from_file_location(mod, os.path.join(SRC, mod + '.py'))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def all_teams():
    keys = list(OPTIONS)
    return [dict(zip(keys, vals)) for vals in itertools.product(*(OPTIONS[k] for k in keys))]


def sample_teams(n=N_TEAMS):
    teams = all_teams()
    idx = sorted(random.Random(SEED).sample(range(len(teams)), n))
    return [(i, teams[i]) for i in idx]


def team_cfg(team, thr):
    return {
        'basis': team['basis'], 'filters': tuple(k for k in ('A4', 'A5', 'A6') if team[k]),
        'pool': 35, 'max_n': None if team['count'] == 'all' else 10, 'slot': None if team['count'] == 'all' else 0.1,
        'follow': team['follow'], 'B1': team['B1'], 'B2': team['B2'], 'B3': team['B3'],
        'max_total_leverage': team['B4'], 'C1': team['C1'], 'C2': team['C2'],
        'step_ms': STEP, 'reselect_day': True, 'roi7_min': thr, 'a5_mode': 'hold',
    }


G = {}


def setup():
    """자료를 한 번 읽는다 (일꾼 프로세스는 fork로 그대로 물려받음)."""
    cwd = os.getcwd()
    os.chdir(SRC)
    try:
        r1, r2, r4 = _load('run'), _load('run2'), _load('run4')
        D, T, days = r1.load_data()
        prices, btc = r4.load_prices3(days[0], days[-1] + DAY_MS)
        thr, n = r2.a6_threshold(D, T)
    finally:
        os.chdir(cwd)
    # 수익률 = 손익 ÷ 투자금 (세 기준과 A6 모두, 사용자 동의 12/19)
    T2 = {c: dict(t, daily={d: (p, p / t['invest']) for d, (p, q) in t['daily'].items()}) for c, t in T.items() if t['invest'] > 0}
    G.update(T=T, T2=T2, days=days, prices=prices, btc=btc, thr=thr, n_thr=n)


def one(item):
    i, team = item
    data = {'traders': G['T2'], 'days': G['days'], 'btc_daily': G['btc']}
    res = simulate(data, G['prices'], team_cfg(team, G['thr']))
    return summarize(i, team, res)


def summarize(i, team, res):
    days = G['days']
    rets = daily_returns(res['curve'], days, 10000.0)
    r = res['metrics']
    return {'id': i, 'team': team, 'ret': r['ret'], 'mdd': r['mdd'], 'fees': r['fees'], 'fills': r['fills'],
            'avg_exposure': r['avg_exposure'], 'avg_n': r['avg_n'], 'zero_days': r['zero_days'],
            'sharpe': sharpe(rets), 'sharpe_front': sharpe(rets[:30]), 'sharpe_back': sharpe(rets[30:]), 'rets': rets}


def baseline():
    """비교 대상: 지금 모의투자 중인 OKX 기본 방식 (금일 번 금액 상위 35명, 똑같이 나눔, 거르기 없음, 30분마다). 4차와 같은 설정."""
    data = {'traders': G['T'], 'days': G['days'], 'btc_daily': G['btc']}
    res = simulate(data, G['prices'], {'basis': 'intraday_amt', 'slot': None, 'step_ms': STEP, 'a5_mode': 'count'})
    return summarize(-1, {'name': 'OKX 기본 방식'}, res)


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else N_TEAMS
    setup()
    out = os.path.join(HERE, '결과_팀.jsonl')
    done = set()
    if os.path.exists(out):
        done = {json.loads(l)['id'] for l in open(out, encoding='utf-8')}
    print(f"기간 {len(G['days'])}일, 트레이더 {len(G['T2'])}명, A6 문턱 {G['thr']*100:.2f}% (표본 {G['n_thr']}), 조합 {len(all_teams())}가지 중 {n}팀", flush=True)
    if -1 not in done:
        b = baseline()
        with open(out, 'a', encoding='utf-8') as f:
            f.write(json.dumps(b, ensure_ascii=False) + '\n')
        print(f"OKX 기본 방식: 수익률 {b['ret']*100:+.2f}%  최대낙폭 {b['mdd']*100:.2f}%  샤프 {b['sharpe']:.3f}", flush=True)
    todo = [x for x in sample_teams()[:n] if x[0] not in done]
    with Pool(2) as pool, open(out, 'a', encoding='utf-8') as f:
        for k, r in enumerate(pool.imap_unordered(one, todo, chunksize=4), 1):
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
            f.flush()
            if k % 50 == 0:
                print(f"{k}/{len(todo)}팀 끝", flush=True)


if __name__ == '__main__':
    main()
