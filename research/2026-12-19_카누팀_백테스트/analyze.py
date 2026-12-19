"""카누팀 백테스트 결과 정리. 사용: python analyze.py (run.py가 만든 결과_팀.jsonl 필요)

1. 선수 점수: 각 조건·장치를 켠 팀들의 평균 샤프 점수 − 끈 팀들의 평균 (값이 여럿이면 값마다 평균).
   59일 전체, 앞 30일, 뒤 29일을 따로 계산하고, 앞뒤 모두에서 도움이 된 선수만 '좋은 선수'로 본다.
2. 좋은 팀: 샤프 점수 상위 팀. 상위 5팀은 판정 기준(사용자 결정 12/19 16:43)으로 운인지 확인:
   - 샤프 점수가 0보다 크고 OKX 기본 방식보다 높은가
   - 부트스트랩: 5일씩 묶어 날짜를 다시 뽑은 가상의 기간 10,000개에서 OKX 기본 방식보다 높은 비율 (95% 이상이면 운이 아닐 가능성 높음)
   - 보정한 샤프 점수(Bailey·López de Prado): 1,000팀을 시험한 걸 감안해, 이 점수가 우연히 나올 확률을 뺀 값 (95% 이상이면 통과)
"""
import json, math, os, random
from statistics import NormalDist, mean

HERE = os.path.dirname(os.path.abspath(__file__))
N01 = NormalDist()
BLOCK, N_BOOT, SEED = 5, 10_000, 1219
LABEL = {
    'basis': '고르는 기준', 'A4': 'A4 고레버리지 제외', 'A5': 'A5 초단타 제외', 'A6': 'A6 최근 부진 제외',
    'count': '따라 할 인원', 'follow': '순위에서 빠지면', 'B1': 'B1 계좌 낙폭 정지', 'B2': 'B2 손절 몰림 정지',
    'B3': 'B3 거래별 손절', 'B4': 'B4 전체 상한', 'C1': 'C1 큰 추세', 'C2': 'C2 흔들림 맞춤',
}
VAL = {'day': '전날 기준', 'intraday_roi': '금일 기준', 'sharpe30': '한 달 기준', 'all': '살아남은 전부', 'top10': '상위 10명',
       'cut': '바로 팔기', 'track': '끝까지 추적', 1.0: '1배', 2.0: '2배', 3.0: '3배'}


def sharpe(rets):
    if not rets:
        return 0.0
    m = sum(rets) / len(rets)
    sd = math.sqrt(sum((r - m) ** 2 for r in rets) / len(rets))
    return m / sd if sd > 0 else 0.0


def load():
    rows = [json.loads(l) for l in open(os.path.join(HERE, '결과_팀.jsonl'), encoding='utf-8')]
    base = next(r for r in rows if r['id'] == -1)
    teams = [r for r in rows if r['id'] != -1]
    return base, teams


def players(teams):
    """선수마다 (전체, 앞, 뒤) 점수. 켜고 끄는 선수는 '켠 팀 평균 − 끈 팀 평균', 값이 여럿이면 값마다 평균."""
    out = {}
    for k in LABEL:
        vals = sorted({t['team'][k] for t in teams}, key=str)
        per = {}
        for v in vals:
            g = [t for t in teams if t['team'][k] == v]
            per[v] = tuple(mean(t[s] for t in g) for s in ('sharpe', 'sharpe_front', 'sharpe_back')) + (len(g),)
        nz = noise(teams, k)
        if set(vals) == {False, True}:
            on, off = per[True], per[False]
            out[k] = {'type': 'onoff', 'diff': [on[i] - off[i] for i in range(3)], 'n_on': on[3], 'n_off': off[3], 'noise': nz}
        else:
            out[k] = {'type': 'levels', 'levels': {str(v): list(per[v]) for v in vals}, 'noise': nz}
    return out


def noise(teams, k, n=1000, seed=SEED):
    """우연 범위: 이 선수의 값(켬/끔 등)을 팀들 사이에 무작위로 섞어 n번 다시 계산했을 때
    차이(켜고 끄는 선수는 |켠 − 끈|, 값이 여럿이면 가장 큰 평균 − 가장 작은 평균)의 95% 지점. 실제 차이가 이보다 커야 우연이 아님."""
    rnd, labels, sr = random.Random(seed), [t['team'][k] for t in teams], [t['sharpe'] for t in teams]
    vals, out = sorted(set(labels), key=str), []
    for _ in range(n):
        rnd.shuffle(labels)
        ms = [mean(x for x, l in zip(sr, labels) if l == v) for v in vals]
        out.append(max(ms) - min(ms))
    out.sort()
    return out[int(0.95 * n)]


def block_boot(a, b, seed=SEED):
    """짝지은 5일 묶음 부트스트랩: 같은 날짜들을 다시 뽑아 a의 샤프가 b보다 높은 비율."""
    n, rnd, win = len(a), random.Random(seed), 0
    for _ in range(N_BOOT):
        idx = []
        while len(idx) < n:
            s = rnd.randrange(n)
            idx.extend((s + j) % n for j in range(BLOCK))
        idx = idx[:n]
        if sharpe([a[i] for i in idx]) > sharpe([b[i] for i in idx]):
            win += 1
    return win / N_BOOT


def deflated(rets, sr_all):
    """보정한 샤프 점수: 시험한 팀 수(N)와 팀들 점수의 퍼짐으로 '우연히 나올 만한 최고 점수'(SR0)를 구하고,
    이 팀 점수가 SR0보다 높을 확률을 준다 (수익률 분포의 치우침·뾰족함 반영)."""
    N, T, g = len(sr_all), len(rets), 0.5772156649
    m = mean(sr_all)
    v = sum((x - m) ** 2 for x in sr_all) / (N - 1)
    sr0 = math.sqrt(v) * ((1 - g) * N01.inv_cdf(1 - 1 / N) + g * N01.inv_cdf(1 - 1 / (N * math.e)))
    sr = sharpe(rets)
    mu = mean(rets)
    sd = math.sqrt(sum((r - mu) ** 2 for r in rets) / T)
    skew = sum((r - mu) ** 3 for r in rets) / T / sd ** 3 if sd > 0 else 0.0
    kurt = sum((r - mu) ** 4 for r in rets) / T / sd ** 4 if sd > 0 else 3.0
    den = 1 - skew * sr + (kurt - 1) / 4 * sr ** 2
    return sr0, N01.cdf((sr - sr0) * math.sqrt(T - 1) / math.sqrt(den)) if den > 0 else 0.0


def team_text(team):
    f = [k for k in ('A4', 'A5', 'A6') if team[k]] or ['거르기 없음']
    s = [k for k in ('B1', 'B2', 'B3', 'C1', 'C2') if team[k]]
    return (f"{VAL[team['basis']]} · {'·'.join(f)} · {VAL[team['count']]} · {VAL[team['follow']]} · "
            f"B4 {VAL[team['B4']]}" + (f" · {'·'.join(s)}" if s else ''))


def main():
    base, teams = load()
    L = [f"팀 {len(teams)}개 (조합 9,216가지 중 무작위), 기간 {len(base['rets'])}일 (앞 30일 + 뒤 {len(base['rets']) - 30}일)",
         f"비교 대상 OKX 기본 방식: 수익률 {base['ret']*100:+.2f}%, 최대 낙폭 {base['mdd']*100:.2f}%, "
         f"샤프 {base['sharpe']:.3f} (앞 {base['sharpe_front']:.3f}, 뒤 {base['sharpe_back']:.3f})", "",
         "[선수 점수] 켠 팀 평균 샤프 − 끈 팀 평균 샤프 (전체 / 앞 30일 / 뒤 29일), 우연 범위",
         "  좋은 선수: 앞뒤 모두 + 이고 전체 차이가 우연 범위보다 큼. 나쁜 선수: 그 반대. 나머지는 '엇갈림' 또는 '우연 범위 안'"]
    P = players(teams)
    for k, p in P.items():
        if p['type'] == 'onoff':
            d = p['diff']
            if d[1] * d[2] <= 0:
                tag = '엇갈림'
            elif abs(d[0]) <= p['noise']:
                tag = '우연 범위 안'
            else:
                tag = '좋은 선수' if d[0] > 0 else '나쁜 선수'
            p['tag'] = tag
            L.append(f"  {LABEL[k]:14s} {d[0]:+.3f} / {d[1]:+.3f} / {d[2]:+.3f}  우연 범위 ±{p['noise']:.3f}  → {tag}")
        else:
            L.append(f"  {LABEL[k]} (값마다 평균 샤프: 전체 / 앞 / 뒤), 가장 큰 차이의 우연 범위 {p['noise']:.3f}")
            for v, x in p['levels'].items():
                key = float(v) if k == 'B4' else v
                L.append(f"    {VAL.get(key, v):10s} {x[0]:+.3f} / {x[1]:+.3f} / {x[2]:+.3f}  ({x[3]}팀)")
    L.append("")
    ranked = sorted(teams, key=lambda t: -t['sharpe'])
    better = sum(1 for t in teams if t['sharpe'] > base['sharpe'])
    pos = sum(1 for t in teams if t['sharpe'] > 0)
    L.append(f"샤프가 0보다 큰 팀 {pos}개, OKX 기본 방식보다 높은 팀 {better}개")
    L.append("")
    L.append("[좋은 팀 상위 10] 샤프 전체 (앞/뒤), 수익률, 최대 낙폭, 평균 인원")
    sr_all = [t['sharpe'] for t in teams]
    top = []
    for i, t in enumerate(ranked[:10], 1):
        L.append(f"  {i:2d}. {t['sharpe']:.3f} ({t['sharpe_front']:.3f}/{t['sharpe_back']:.3f})  {t['ret']*100:+6.2f}%  "
                 f"낙폭 {t['mdd']*100:5.2f}%  {t['avg_n']:4.1f}명  | {team_text(t['team'])}")
    L.append("")
    L.append("[상위 5팀 판정] 0보다 큼·기본보다 높음 / 부트스트랩(기본보다 높은 비율) / 보정한 샤프(우연이 아닐 확률)")
    for i, t in enumerate(ranked[:5], 1):
        pb = block_boot(t['rets'], base['rets'])
        sr0, dsr = deflated(t['rets'], sr_all)
        s1 = t['sharpe'] > 0 and t['sharpe'] > base['sharpe']
        verdict = '운이 아닐 가능성 높음' if s1 and pb >= 0.95 and dsr >= 0.95 else ('판단 보류' if s1 else '탈락')
        top.append({'rank': i, 'id': t['id'], 'team': t['team'], 'sharpe': t['sharpe'], 'boot': pb, 'sr0': sr0, 'dsr': dsr, 'verdict': verdict})
        L.append(f"  {i}. {'예' if s1 else '아니오'} / {pb*100:.1f}% / {dsr*100:.1f}% (우연히 나올 만한 최고 점수 {sr0:.3f}) → {verdict}")
    open(os.path.join(HERE, '결과_분석.txt'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')
    json.dump({'base': {k: base[k] for k in ('ret', 'mdd', 'sharpe', 'sharpe_front', 'sharpe_back')}, 'players': P, 'top5': top,
               'n_positive': pos, 'n_better': better}, open(os.path.join(HERE, '결과_분석.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    print('\n'.join(L))


if __name__ == '__main__':
    main()
