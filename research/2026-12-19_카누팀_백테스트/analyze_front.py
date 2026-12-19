"""앞쪽 30일 확인 결과 정리. 사용: python analyze_front.py (결과_팀.jsonl, 결과_앞쪽.jsonl 필요)

1. 선수 점수를 앞쪽 30일에서 다시 계산하고, 59일 결과(같은 663팀)와 방향이 같은지 본다.
2. 59일 샤프 상위 팀(전날·금일 기준)이 앞쪽 30일에서도 OKX 기본 방식보다 샤프가 높은지 본다 (판정 기준 3단계).
3. 59일에 좋았던 팀이 앞쪽에서도 좋았는지: 두 기간 샤프 순위의 닮은 정도(순위 상관, 1이면 순위가 같고 0이면 관계없음).
"""
import json, os
from statistics import mean

from analyze import LABEL, VAL, noise, team_text

HERE = os.path.dirname(os.path.abspath(__file__))


def rows(name):
    rs = [json.loads(l) for l in open(os.path.join(HERE, name), encoding='utf-8')]
    return next(r for r in rs if r['id'] == -1), {r['id']: r for r in rs if r['id'] != -1}


def scores(teams):
    out = {}
    for k in LABEL:
        vals = sorted({t['team'][k] for t in teams}, key=str)
        if len(vals) < 2:
            continue
        per = {v: mean(t['sharpe'] for t in teams if t['team'][k] == v) for v in vals}
        out[k] = (per, noise(teams, k))
    return out


def rank_corr(a, b):
    def ranks(x):
        order = sorted(range(len(x)), key=lambda i: x[i])
        r = [0.0] * len(x)
        for pos, i in enumerate(order):
            r[i] = pos
        return r
    ra, rb = ranks(a), ranks(b)
    ma, mb = mean(ra), mean(rb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra) ** 0.5
    vb = sum((y - mb) ** 2 for y in rb) ** 0.5
    return cov / (va * vb)


def show(per, k):
    if set(per) == {False, True}:
        return f"켬−끔 {per[True] - per[False]:+.3f}"
    return ', '.join(f"{VAL.get(v, v)} {x:+.3f}" for v, x in per.items())


def main():
    base59, T59 = rows('결과_팀.jsonl')
    baseF, TF = rows('결과_앞쪽.jsonl')
    ids = sorted(TF)
    A = [T59[i] for i in ids]
    F = [TF[i] for i in ids]
    L = [f"앞쪽 30일 (9/21~10/20): 팀 {len(F)}개 (전날·금일 기준)",
         f"OKX 기본 방식: 앞쪽 30일 수익률 {baseF['ret']*100:+.2f}%, 최대 낙폭 {baseF['mdd']*100:.2f}%, 샤프 {baseF['sharpe']:.3f}"
         f"  (59일: {base59['ret']*100:+.2f}%, 샤프 {base59['sharpe']:.3f})",
         f"앞쪽에서 샤프가 0보다 큰 팀 {sum(t['sharpe'] > 0 for t in F)}개, OKX 기본보다 높은 팀 {sum(t['sharpe'] > baseF['sharpe'] for t in F)}개",
         f"팀 수익률 중간값 {sorted(t['ret'] for t in F)[len(F) // 2]*100:+.2f}%",
         f"두 기간 샤프 순위의 닮은 정도: {rank_corr([t['sharpe'] for t in A], [t['sharpe'] for t in F]):+.2f}", "",
         "[선수 점수] 앞쪽 30일 / 59일(같은 팀들), 우연 범위는 앞쪽 기준"]
    SF, SA = scores(F), scores(A)
    for k in SF:
        per, nz = SF[k]
        same = ''
        if set(per) == {False, True}:
            dF, dA = per[True] - per[False], SA[k][0][True] - SA[k][0][False]
            same = ('같은 방향' if dF * dA > 0 else '반대 방향') + (', 우연 범위 안' if abs(dF) <= nz else '')
        L.append(f"  {LABEL[k]:14s} 앞쪽: {show(per, k)} | 59일: {show(SA[k][0], k)}  (우연 범위 {nz:.3f}) {same}")
    L.append("")
    L.append("[판정 기준 3단계] 59일 샤프 상위 5팀(전날·금일 기준)이 앞쪽 30일에서도 OKX 기본보다 높은가")
    top = sorted(A, key=lambda t: -t['sharpe'])[:5]
    res = []
    for t in top:
        f = TF[t['id']]
        ok = f['sharpe'] > baseF['sharpe']
        res.append({'id': t['id'], 'team': t['team'], 'sharpe59': t['sharpe'], 'sharpe_front': f['sharpe'], 'ret_front': f['ret'], 'pass': ok})
        L.append(f"  59일 {t['sharpe']:.3f} → 앞쪽 {f['sharpe']:+.3f} (수익률 {f['ret']*100:+.2f}%, 낙폭 {f['mdd']*100:.2f}%) "
                 f"{'통과' if ok else '탈락'}{'' if f['sharpe'] > 0 else ' (샤프 0 이하: 현금보다 못함)'} | {team_text(t['team'])}")
    open(os.path.join(HERE, '결과_앞쪽_분석.txt'), 'w', encoding='utf-8').write('\n'.join(L) + '\n')
    json.dump({'base_front': {k: baseF[k] for k in ('ret', 'mdd', 'sharpe')}, 'top': res,
               'players_front': {k: {str(v): x for v, x in p.items()} | {'noise': nz} for k, (p, nz) in SF.items()}},
              open(os.path.join(HERE, '결과_앞쪽_분석.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('\n'.join(L))


if __name__ == '__main__':
    main()
