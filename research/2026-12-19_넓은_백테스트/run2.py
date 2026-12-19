"""(A5는 이 시험 때의 하루 거래 수 기준으로 다시 돌리도록 a5_mode=count를 넘김)
넓은 백테스트 2차 (2026-12-19, 1차 결과를 본 뒤 사용자 요청). 사용: python run2.py (fetch.py로 받은 자료 필요)
바꾼 것 (돌리기 전에 정함):
- 수익률 = 손익 ÷ 투자금 (OKX 하루 손익률 대신). 고르는 기준(1번 전날 수익률, 3번 평균÷흔들림)과 A6에 씀
- A6 문턱: 같은 방법(30일 수익률이 플러스인 트레이더×창의 최근 7일 손익률, 낮은 쪽 20%)으로 다시 계산
- 한 사람 노출 상한 1배 (한 사람의 포지션 합이 투자금의 1배를 넘으면 1배로 줄여 따라 함)
- 고르는 기준은 1번과 3번만 (2번은 사용자 결정으로 뺌) × 바로 정리·끝까지 추적 = 4가지 조합, 누적 시험 17번
- 비교 기준(OKX 기본 방식, 30일 계좌 방식)은 실제 계좌 방식 그대로 (OKX 손익률, 노출 상한 없음)"""
import importlib.util, json, os, sys, time
import numpy as np
sys.path.insert(0, os.path.abspath('../..'))
from copybot.guide_backtest import simulate
from copybot.util import DAY_MS

spec = importlib.util.spec_from_file_location('bt_run', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'run.py'))
run = importlib.util.module_from_spec(spec); spec.loader.exec_module(run)


def a6_threshold(D, T):
    now = D['now']; today0 = now - now % DAY_MS; r7 = []
    for t in T.values():
        inv = t['invest']
        if inv <= 0:
            continue
        for k in range(60):
            E = today0 - k * DAY_MS
            ds = sorted(d for d in t['daily'] if E - 30 * DAY_MS <= d < E)
            if len(ds) < 28 or sum(t['daily'][d][0] for d in ds) <= 0:
                continue
            r7.append(sum(t['daily'][d][0] / inv for d in ds if d >= E - 7 * DAY_MS))
    return float(np.quantile(r7, 0.2)), len(r7)


def main():
    D, T, days = run.load_data()
    prices, btc = run.load_prices(days[0], days[-1] + DAY_MS)
    thr, n = a6_threshold(D, T)
    T2 = {c: dict(t, daily={d: (p, p / t['invest']) for d, (p, q) in t['daily'].items()}) for c, t in T.items() if t['invest'] > 0}
    lines = [f"A6 문턱(손익÷투자금, 낮은 쪽 20%, 표본 {n}): {thr*100:.2f}%", ""]
    R = {}

    def go(name, data, cfg):
        r = simulate(data, prices, dict(cfg, a5_mode='count'))['metrics']; R[name] = r
        lines.append(f"{name:24s} 수익률 {r['ret']*100:+7.2f}%  최대낙폭 {r['mdd']*100:6.2f}%  하루흔들림 {r['daily_std']*100:5.2f}%  "
                     f"수수료 {r['fees']:7.1f}  매매 {r['fills']:5d}  평균노출 {r['avg_exposure']:.2f}배  평균인원 {r['avg_n']:.1f}  0명인날 {r['zero_days']}")
        print(lines[-1], flush=True)
        return r

    d1 = {'traders': T, 'days': days, 'btc_daily': btc}
    d2 = {'traders': T2, 'days': days, 'btc_daily': btc}
    lines.append('[비교 기준 — 1차와 같음]')
    base = go('OKX 기본 방식', d1, {'basis': 'base_now', 'slot': None})
    go('30일 계좌 방식', d1, {'basis': 'base_30', 'slot': None})
    lines.append('[2차 조합 4가지] 수익률=손익÷투자금, 한 사람 노출 상한 1배')
    names = {'day': '1번 전날 수익률', 'sharpe30': '3번 평균÷흔들림'}
    for b in ('day', 'sharpe30'):
        for f, fn in (('cut', '바로 정리'), ('track', '끝까지 추적')):
            r = go(f"{names[b]}·{fn}", d2, {'basis': b, 'follow': f, 'trader_cap': 1.0, 'roi7_min': thr})
            lines.append(f"  → {'통과' if run.better(r, base) else '탈락'} (OKX 기본 방식과 비교)")
    lines.append('누적 시험 횟수: 17번 (1차 13 + 2차 4)')
    open('결과_2차.txt', 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    json.dump(R, open('결과_2차.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
