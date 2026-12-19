"""투자 지침 넓은 백테스트(3단계): OKX 리드 트레이더의 지난 기록으로 '이 지침대로 따라 했다면?'을 계산.

스펙: research/2026-12-18_투자지침_후보/README.md (사용자 결정 12/19)
- 고르는 기준 3가지: 'day'(전날 하루 수익률, 실시간의 금일 수익률 대신), 'roi30'(30일 수익률), 'sharpe30'(30일 평균÷흔들림)
- 비교 기준 2가지: 'base_now'(전날 손익 금액 상위 35명 전부), 'base_30'(30일 수익률 상위 35명 전부)
- 거르기: A4 레버리지, A5 하루 거래 수(모든 기준), A3 꾸준함(roi30만), A6 최근 7일(roi30, sharpe30)
각 날의 고르기는 그날 시작(S) 전에 끝난 자료만 쓴다.
"""

from __future__ import annotations

import math

from .util import DAY_MS

# 사용자와 정한 숫자 (12/19). cfg로 바꿀 수 있지만 결과를 본 뒤 바꾸지 않는다.
DEFAULTS = {
    "pool": 30,            # 점수 0보다 큰 사람 중 상위 몇 명을 후보로 볼지
    "max_n": 10,           # 최대 몇 명을 따라 할지 (None이면 제한 없음)
    "base_top": 35,        # 비교 기준이 따라 하는 인원
    "min_invest": 1000.0,  # 투자금 하한
    "min_days": 28,        # 30일 기준에 필요한 기록 일수
    "lev_max": 64.0,       # A4
    "tpd_max": 2.97,       # A5
    "min_trades_lev": 5,   # A4를 재려면 필요한 거래 수
    "win_min": 0.47,       # A3 이긴 날 비율
    "pf_min": 1.25,        # A3 번 돈÷잃은 돈
    "share_max": 1.61,     # A3 가장 큰 하루 ÷ 30일 합
    "roi7_min": -0.0014,   # A6
}


def _c(cfg: dict, k: str):
    return cfg.get(k, DEFAULTS[k])


def traits(daily: dict, intervals: list, S: int) -> dict:
    """S 이전 30일의 성향. daily: {하루 시작 ms: (손익, 손익률)}, intervals: [(id, 코인, 크기, 연 시각, 닫은 시각, 레버리지)]."""
    lo = S - 30 * DAY_MS
    days = sorted(t for t in daily if lo <= t < S)
    pn = [daily[t][0] for t in days]
    rt = [daily[t][1] for t in days]
    last = daily.get(S - DAY_MS)
    nz = [p for p in pn if p != 0]
    pos = sum(p for p in pn if p > 0)
    neg = -sum(p for p in pn if p < 0)
    tot = sum(pn)
    if len(rt) >= 2:
        m = sum(rt) / len(rt)
        sd = math.sqrt(sum((x - m) ** 2 for x in rt) / len(rt))
        score3 = m / sd if sd > 0 else None
    else:
        score3 = None
    opened = [iv for iv in intervals if iv[3] is not None and lo <= iv[3] < S]
    levs = [iv[5] for iv in opened if iv[5]]
    return {
        "n_days": len(days),
        "roi1": last[1] if last else None,
        "pnl1": last[0] if last else None,
        "roi30": sum(rt),
        "score3": score3,
        "win": (sum(p > 0 for p in nz) / len(nz)) if nz else None,
        "pf": (pos / neg) if neg > 0 else (math.inf if pos > 0 else None),
        "share": (max(pn) / tot) if tot > 0 else None,
        "roi7": sum(daily[t][1] for t in days if t >= S - 7 * DAY_MS),
        "lev": (sum(levs) / len(levs)) if len(opened) >= DEFAULTS["min_trades_lev"] and levs else None,
        "tpd": len(opened) / 30,
    }


def _a4(tr, cfg):
    return tr["lev"] is not None and tr["lev"] <= _c(cfg, "lev_max")


def _a5(tr, cfg):
    return tr["tpd"] <= _c(cfg, "tpd_max")


def _a3(tr, cfg):
    return (tr["win"] is not None and tr["win"] >= _c(cfg, "win_min")
            and tr["pf"] is not None and tr["pf"] >= _c(cfg, "pf_min")
            and tr["share"] is not None and tr["share"] < _c(cfg, "share_max"))


def _a6(tr, cfg):
    return tr["roi7"] > _c(cfg, "roi7_min")


# 기준마다: (점수 이름, 30일 기록이 필요한가, 거르기 목록)
BASES = {
    "day": ("roi1", False, (_a4, _a5)),
    "roi30": ("roi30", True, (_a4, _a5, _a3, _a6)),
    "sharpe30": ("score3", True, (_a4, _a5, _a6)),
    "base_now": ("pnl1", False, ()),
    "base_30": ("roi30", True, ()),
}


def select_day(traders: dict, S: int, basis: str, cfg: dict, exclude: set) -> list:
    """S 날에 따라 할 사람(순위 순서). 점수 0보다 큰 사람 중 상위 pool명을 후보로 보고, 거르기를 통과한 사람만 남긴다.
    비교 기준(base_*)은 거르기 없이 상위 base_top명."""
    key, need_days, filters = BASES[basis]
    scored = []
    for code, t in traders.items():
        if code in exclude or t.get("invest", 0.0) < _c(cfg, "min_invest"):
            continue
        tr = traits(t["daily"], t["intervals"], S)
        if need_days and tr["n_days"] < _c(cfg, "min_days"):
            continue
        sc = tr[key]
        if sc is None or sc <= 0:
            continue
        scored.append((sc, code, tr))
    scored.sort(key=lambda x: (-x[0], x[1]))
    if basis.startswith("base_"):
        return [c for _, c, _ in scored[: _c(cfg, "base_top")]]
    out = [c for _, c, tr in scored[: _c(cfg, "pool")] if all(f(tr, cfg) for f in filters)]
    n = _c(cfg, "max_n")
    return out[:n] if n else out
