"""넓은 백테스트 3차 (2026-12-19, 사용자 요청): 'OKX 기본 방식'을 뼈대로 장치를 하나씩 얹기. 사용: python run3.py
돌리기 전에 정한 것:
- 뼈대: OKX 기본 방식 (전날 손익 금액 상위 35명 전부, 1/N, 바로 정리, 거르기 없음, OKX 자료 그대로)
- 하나씩 얹기: 한 사람 노출 상한 1배 / C1 큰 추세 / C2 흔들림 맞춤 → 3번
- 통과한 것이 2개 이상이면 통과한 것끼리 함께 얹어 1번 더
- 통과 조건은 1차와 같음 (OKX 기본 방식과 비교). 1·2차 결과를 보고 고른 장치라, 다른 기간에 다시 확인해야 함"""
import importlib.util, json, os, sys
sys.path.insert(0, os.path.abspath('../..'))
from copybot.guide_backtest import simulate
from copybot.util import DAY_MS

spec = importlib.util.spec_from_file_location('bt_run', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'run.py'))
run = importlib.util.module_from_spec(spec); spec.loader.exec_module(run)


def main():
    D, T, days = run.load_data()
    prices, btc = run.load_prices(days[0], days[-1] + DAY_MS)
    data = {'traders': T, 'days': days, 'btc_daily': btc}
    lines, R = [], {}

    def go(name, extra):
        r = simulate(data, prices, dict({'basis': 'base_now', 'slot': None}, **extra))['metrics']; R[name] = r
        lines.append(f"{name:28s} 수익률 {r['ret']*100:+7.2f}%  최대낙폭 {r['mdd']*100:6.2f}%  하루흔들림 {r['daily_std']*100:5.2f}%  "
                     f"수수료 {r['fees']:7.1f}  매매 {r['fills']:5d}  평균노출 {r['avg_exposure']:.2f}배")
        print(lines[-1], flush=True)
        return r

    base = go('OKX 기본 방식 (뼈대)', {})
    tests = {'+ 한 사람 노출 상한 1배': {'trader_cap': 1.0}, '+ C1 큰 추세': {'C1': True}, '+ C2 흔들림 맞춤': {'C2': True}}
    passed = {}
    for n, extra in tests.items():
        ok = run.better(go(n, extra), base)
        lines.append(f"  → {'통과' if ok else '탈락'}")
        if ok:
            passed[n] = extra
    count = 17 + len(tests)
    if len(passed) >= 2:
        both = {}
        for e in passed.values():
            both.update(e)
        r = go('+ 통과한 것 함께: ' + ', '.join(k[2:] for k in passed), both)
        lines.append(f"  → {'통과' if run.better(r, base) else '탈락'}")
        count += 1
    lines.append(f"누적 시험 횟수: {count}번")
    open('결과_3차.txt', 'w', encoding='utf-8').write('\n'.join(lines) + '\n')
    json.dump(R, open('결과_3차.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


if __name__ == '__main__':
    main()
