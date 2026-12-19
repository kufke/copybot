"""(A5는 이 시험 때의 하루 거래 수 기준으로 다시 돌리도록 a5_mode=count를 넘김)
넓은 백테스트 4차 (2026-12-19, 사용자 결정 13:18·13:31): 합의대로 '금일 기준'을 다시 돌림. 사용: python run4.py
1~3차는 금일 기준을 '전날 하루, 하루 한 번'으로 대신했음(사전 동의 없이, 합의와 다름). 이번에는:
- 금일 손익 = 그날 새벽 1시(OKX 하루 시작)부터 그 시각까지 트레이더 거래의 가격 변화 (수수료·펀딩비 없음, 3분봉 시가)
- 30분마다 다시 고름. 명단이 비면(새벽 1시 초기화 직후 등) 실제 계좌처럼 확인할 때마다 다시 고름
- 확인 간격 3분 (실제 계좌와 같음), 지난 거래 공개 84명, 투자금은 오늘 값, 지난 거래 6,000건 한도
돌릴 것 (돌리기 전에 사용자에게 알림): OKX 기본 방식(비교 기준, 금일 번 금액 상위 35명) / + 한 사람 노출 상한 / + C1 / + C2 /
금일 수익률 기준(금일 손익÷투자금 상위 30 → A4·A5 → 최대 10명, 10분의 1, 바로 정리, 노출 상한 1배). 시험 4번, 누적 24번.
참고(시험 아님): 30일 계좌 방식을 3분 간격으로 다시, 하루 시간대별(6시간씩) 손익."""
import gzip, importlib.util, json, os, sys
sys.path.insert(0, os.path.abspath('../..'))
from copybot.guide_backtest import simulate
from copybot.util import DAY_MS

here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location('bt_run', os.path.join(here, 'run.py'))
run = importlib.util.module_from_spec(spec); spec.loader.exec_module(run)
STEP = 3 * 60_000


def load_prices3(start, end):
    P = json.load(gzip.open('prices3m.json.gz', 'rt'))
    out, n = {}, (end - start) // STEP
    for inst, bars in P['bars'].items():
        m = {int(t): px for t, px in bars}
        xs, last = [], None
        for k in range(n):
            last = m.get(start + k * STEP, last)
            xs.append(last)
        out[inst] = (start, STEP, xs)
    return out, P['btc_daily']


def blocks(curve):
    """하루를 한국시간 6시간씩 4토막으로 나눠, 그 시간대에 계좌가 번 돈의 합."""
    names = ['01~07시', '07~13시', '13~19시', '19~01시']
    out = dict.fromkeys(names, 0.0)
    for (t0, e0), (t1, e1) in zip(curve, curve[1:]):
        h = ((t0 // 3_600_000) + 9 - 1) % 24  # 새벽 1시를 0으로
        out[names[h // 6]] += e1 - e0
    return out


def main():
    D, T, days = run.load_data()
    prices, btc = load_prices3(days[0], days[-1] + DAY_MS)
    data = {'traders': T, 'days': days, 'btc_daily': btc}
    lines, R, B = [f"기간 59일, 확인 간격 3분, 시세 코인 {len(prices)}종", ""], {}, {}

    def go(name, cfg):
        res = simulate(data, prices, dict({'step_ms': STEP}, **cfg, a5_mode='count')); r = res['metrics']; R[name] = r; B[name] = blocks(res['curve'])
        lines.append(f"{name:30s} 수익률 {r['ret']*100:+7.2f}%  최대낙폭 {r['mdd']*100:6.2f}%  하루흔들림 {r['daily_std']*100:5.2f}%  "
                     f"수수료 {r['fees']:7.1f}  매매 {r['fills']:5d}  평균노출 {r['avg_exposure']:.2f}배  평균인원 {r['avg_n']:.1f}")
        print(lines[-1], flush=True)
        return r

    lines.append('[비교 기준]')
    base = go('OKX 기본 방식 (금일 금액, 30분마다)', {'basis': 'intraday_amt', 'slot': None})
    go('30일 계좌 방식 (참고)', {'basis': 'base_30', 'slot': None})
    lines.append('[시험 4번] 통과 조건은 OKX 기본 방식과 비교')
    tests = {'OKX 기본 방식 + 한 사람 노출 상한 1배': {'basis': 'intraday_amt', 'slot': None, 'trader_cap': 1.0},
             'OKX 기본 방식 + C1 큰 추세': {'basis': 'intraday_amt', 'slot': None, 'C1': True},
             'OKX 기본 방식 + C2 흔들림 맞춤': {'basis': 'intraday_amt', 'slot': None, 'C2': True},
             '금일 수익률 기준 (바로 정리)': {'basis': 'intraday_roi', 'trader_cap': 1.0}}
    for n, cfg in tests.items():
        lines.append(f"  → {'통과' if run.better(go(n, cfg), base) else '탈락'}")
    lines.append('누적 시험 횟수: 24번 (1~3차 20 + 4차 4)')
    lines.append('')
    lines.append('[참고] 하루 시간대별로 번 돈 (한국시간)')
    for n in ('OKX 기본 방식 (금일 금액, 30분마다)', '금일 수익률 기준 (바로 정리)'):
        lines.append(f"  {n}: " + ', '.join(f"{k} {v:+.0f}" for k, v in B[n].items()))
    open('결과_4차.txt', 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    json.dump({'metrics': R, 'blocks': B}, open('결과_4차.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
