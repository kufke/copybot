"""투자 지침 넓은 백테스트(3단계): OKX 리드 트레이더의 지난 기록으로 '이 지침대로 따라 했다면?'을 계산.

스펙: research/2026-12-18_투자지침_후보/README.md (사용자 결정 12/19)
- 고르는 기준 3가지: 'day'(전날 하루 수익률, 실시간의 금일 수익률 대신), 'roi30'(30일 수익률), 'sharpe30'(30일 평균÷흔들림)
- 비교 기준 2가지: 'base_now'(전날 손익 금액 상위 35명 전부), 'base_30'(30일 수익률 상위 35명 전부)
- 거르기: A4 레버리지, A5 초단타(보유 시간, 1~4차는 하루 거래 수)(모든 기준), A3 꾸준함(roi30만), A6 최근 7일(roi30, sharpe30)
각 날의 고르기는 그날 시작(S) 전에 끝난 자료만 쓴다.
"""

from __future__ import annotations

import math
from collections import deque

from .paper import PaperBroker
from .strategy import plan_trades
from .util import DAY_MS

# 사용자와 정한 숫자 (12/19). cfg로 바꿀 수 있지만 결과를 본 뒤 바꾸지 않는다.
DEFAULTS = {
    "pool": 30,            # 점수 0보다 큰 사람 중 상위 몇 명을 후보로 볼지
    "max_n": 10,           # 최대 몇 명을 따라 할지 (None이면 제한 없음)
    "base_top": 35,        # 비교 기준이 따라 하는 인원
    "min_invest": 1000.0,  # 투자금 하한
    "min_days": 28,        # 30일 기준에 필요한 기록 일수
    "lev_max": 64.0,       # A4
    "a5_mode": "hold",     # A5를 무엇으로 재나: "hold" 포지션을 들고 있는 시간(사용자 결정 12/19 17:17), "count" 하루 거래 수(1~4차)
    "hold_min_h": 3.0,     # A5(hold): 최근 30일에 연 거래의 보유 시간 중간값이 이보다 짧으면 제외 (분포 낮은 쪽 20%, 사용자 결정 12/19 17:20)
    "tpd_max": 2.97,       # A5(count): 하루 평균 거래 수 상한 (1~4차에서 씀)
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
        "n7": sum(1 for t in days if t >= S - 7 * DAY_MS),
        "lev": (sum(levs) / len(levs)) if len(opened) >= DEFAULTS["min_trades_lev"] and levs else None,
        "tpd": len(opened) / 30,
        "hold": _median_hold(opened, S),
    }


def _a4(tr, cfg):
    return tr["lev"] is not None and tr["lev"] <= _c(cfg, "lev_max")


def _median_hold(opened: list, S: int):
    """고르는 날(S) 전에 닫힌 거래들의 보유 시간(시간) 중간값. 5건 미만이면 잴 수 없음(None)."""
    hs = sorted((iv[4] - iv[3]) / 3_600_000 for iv in opened if iv[4] is not None and iv[4] <= S)
    if len(hs) < DEFAULTS["min_trades_lev"]:
        return None
    m = len(hs) // 2
    return hs[m] if len(hs) % 2 else (hs[m - 1] + hs[m]) / 2


def _a5(tr, cfg):
    if _c(cfg, "a5_mode") == "count":
        return tr["tpd"] <= _c(cfg, "tpd_max")
    return tr["hold"] is not None and tr["hold"] >= _c(cfg, "hold_min_h")


def _a3(tr, cfg):
    return (tr["win"] is not None and tr["win"] >= _c(cfg, "win_min")
            and tr["pf"] is not None and tr["pf"] >= _c(cfg, "pf_min")
            and tr["share"] is not None and tr["share"] < _c(cfg, "share_max"))


def _a6(tr, cfg):
    """a6_min_days가 있으면 최근 7일 기록이 그만큼 쌓인 사람에게만 적용 (기록 시작 직후 기간용, 12/19 20:42)."""
    need = cfg.get("a6_min_days")
    if need and tr["n7"] < need:
        return True
    return tr["roi7"] > _c(cfg, "roi7_min")


FILTERS = {"A3": _a3, "A4": _a4, "A5": _a5, "A6": _a6}


def _filters(cfg: dict, default: tuple) -> tuple:
    """cfg["filters"](예: ("A4", "A6"))가 있으면 그 거르기만 쓴다 (새 틀, 사용자 결정 12/19 19:24). 없으면 기준마다 정한 기본."""
    names = cfg.get("filters")
    return default if names is None else tuple(FILTERS[n] for n in names)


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
    filters = _filters(cfg, filters)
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



def today_pnl(ivs: list, t: int, D: int, prices: dict) -> float:
    """그날 시작(D, 한국시간 새벽 1시)부터 t까지 이 사람 거래의 가격 변화로 계산한 손익 (수수료·펀딩비 없음).
    D 전에 열었으면 D의 가격부터, t 전에 닫았으면 닫은 때의 가격까지 센다."""
    tot = 0.0
    for iv in ivs:
        if iv[3] >= t or (iv[4] is not None and iv[4] <= D):
            continue
        pa = _price(prices, iv[1], max(iv[3], D))
        pb = _price(prices, iv[1], t if iv[4] is None or iv[4] > t else iv[4])
        if pa is not None and pb is not None:
            tot += iv[2] * (pb - pa)
    return tot


def select_intraday(traders: dict, t: int, D: int, basis: str, cfg: dict, prices: dict,
                    day_ivs: dict, day_tr: dict) -> list:
    """금일 기준: 'intraday_amt'(금일 번 금액 상위 base_top명, 실제 OKX 기본 계좌 흉내),
    'intraday_roi'(금일 손익 ÷ 투자금 상위 pool명 → A4·A5 → 최대 max_n명). A4·A5는 그날 시작 전 30일로 잼."""
    scored = []
    for code, tt in traders.items():
        inv = tt.get("invest", 0.0)
        if inv < _c(cfg, "min_invest"):
            continue
        p = today_pnl(day_ivs.get(code, ()), t, D, prices)
        sc = p if basis == "intraday_amt" else p / inv
        if sc > 0:
            scored.append((sc, code))
    scored.sort(key=lambda x: (-x[0], x[1]))
    if basis == "intraday_amt":
        return [c for _, c in scored[: _c(cfg, "base_top")]]
    fs = _filters(cfg, (_a4, _a5))
    out = [c for _, c in scored[: _c(cfg, "pool")] if all(f(day_tr[c], cfg) for f in fs)]
    n = _c(cfg, "max_n")
    return out[:n] if n else out

# ── 안전장치 ──
HOUR_MS = 3_600_000


def trend_mult(closes: list, price: float) -> int:
    """C1: 비트코인 지금 가격이 지난 20일 종가 평균보다 0.5% 넘게 위면 +1, 아래면 −1, 그 사이면 0."""
    if len(closes) < 20 or not price:
        return 0
    ma = sum(closes[-20:]) / 20
    return 1 if price > ma * 1.005 else (-1 if price < ma * 0.995 else 0)


def vol_scale(closes: list) -> float:
    """C2: min(1, 지난 90일 하루 수익률 흔들림 ÷ 지난 7일 흔들림). 자료가 91일치보다 적으면 1."""
    if len(closes) < 91:
        return 1.0
    r = [b / a - 1 for a, b in zip(closes[-91:], closes[-90:])]

    def sd(xs):
        m = sum(xs) / len(xs)
        return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))
    s7 = sd(r[-7:])
    return min(1.0, sd(r) / s7) if s7 > 0 else 1.0


def only_reduce(target: dict, sizes: dict, mids: dict) -> dict:
    """쉬는 동안(B1·B2) 목표: 들고 있는 포지션을 줄이기만 한다. 새 코인, 같은 방향 늘리기, 방향 바꾸기는 안 함."""
    out = {}
    for coin, tv in target.items():
        cur = sizes.get(coin, 0.0) * mids.get(coin, 0.0)
        if cur == 0 or (cur > 0) != (tv > 0):
            continue
        out[coin] = math.copysign(min(abs(tv), abs(cur)), cur)
    return out


class Guards:
    """B1: 최근 48시간 최고 평가금액의 80% 이하 → 12시간 쉼. B2: 24시간 안에 손해로 끝난 정리 4번 → 4시간 쉼."""

    def __init__(self, cfg: dict):
        self.b1, self.b2 = bool(cfg.get("B1")), bool(cfg.get("B2"))
        self.until, self.eq, self.losses = 0, deque(), deque()

    def paused(self, t: int) -> bool:
        return t < self.until

    def on_equity(self, t: int, eq: float) -> None:
        if not self.b1:
            return
        self.eq.append((t, eq))
        while self.eq and self.eq[0][0] < t - 48 * HOUR_MS:
            self.eq.popleft()
        if eq <= 0.8 * max(e for _, e in self.eq) and t >= self.until:
            self.until = t + 12 * HOUR_MS

    def on_close(self, t: int, pnl: float) -> None:
        if not self.b2 or pnl >= 0:
            return
        self.losses.append(t)
        while self.losses and self.losses[0] < t - 24 * HOUR_MS:
            self.losses.popleft()
        if len(self.losses) >= 4:
            self.until = max(self.until, t + 4 * HOUR_MS)


# ── 따라 하기 시뮬레이션 ──
SIM = {
    "initial_capital": 10000.0, "taker_fee": 0.0005, "slippage_bps": 3.0,
    "rebalance_band": 0.002, "min_trade_usd": 10.0,
    "max_total_leverage": 3.0, "max_coin_leverage": 1.0,
    "step_ms": 5 * 60_000, "slot": 0.1, "follow": "cut",
}


def _price(prices: dict, inst: str, t: int):
    p = prices.get(inst)
    if not p:
        return None
    t0, step, xs = p
    i = (t - t0) // step
    if i < 0 or i >= len(xs):
        return None
    return xs[i]


def _is_open(iv, t):
    return iv[3] <= t and (iv[4] is None or iv[4] > t)


def simulate(data: dict, prices: dict, cfg: dict) -> dict:
    """날마다 고르고, step_ms마다 따라 한다. 새 거래만 따라 함(명단에 들어온 뒤 연 거래).
    follow='cut': 명단에서 빠지면 그 사람 몫을 바로 정리.
    follow='track': 빠진 사람이 따라 산 거래는 그 사람이 닫을 때까지 유지하고, 그동안 자리 하나를 차지.
    trader_cap: 한 사람의 포지션 합이 투자금의 몇 배를 넘으면 그 배수로 줄여 따라 함 (None이면 상한 없음).
    reselect_day: 전날 기준('day')도 reselect_ms마다 다시 고름 (새 틀 12/19). 명단은 그날 내내 같고, 끝까지 추적에서 빈 자리가 빨리 참.
    slot=None(똑같이 나누기)이면 끝까지 추적 중인 사람도 자리 하나로 센다."""
    c = dict(SIM)
    c.update(cfg)
    T, days, step = data["traders"], data["days"], int(c["step_ms"])
    basis, follow, slot = c["basis"], c["follow"], c.get("slot")
    limit = None if basis.startswith("base_") else c.get("max_n", DEFAULTS["max_n"])
    by_id = {code: {iv[0]: iv for iv in t["intervals"]} for code, t in T.items()}
    broker = PaperBroker(c["initial_capital"], c["taker_fee"], c["slippage_bps"])
    active, linger = {}, {}  # active: {코드: 따라 하기 시작 시각}, linger: {코드: 계속 따라가는 거래 id}
    curve, expo, n_active, last_mids = [], [], [], {}
    guards, entry, stopped, rt = Guards(c), {}, set(), {}
    btc = sorted((int(a), b) for a, b in data.get("btc_daily", []))
    intraday = basis.startswith("intraday_")
    if basis == "intraday_amt":
        limit = None
    pick_every = int(c.get("reselect_ms", 30 * 60_000))
    often = intraday or (bool(c.get("reselect_day")) and basis == "day")
    picks = []
    st = {"elig": [], "ptr": 0, "live": [], "w": 0.0}
    for S in days:
        closes = [b for a, b in btc if a + DAY_MS <= S]
        vs = vol_scale(closes) if c.get("C2") else 1.0
        end = S + DAY_MS
        day_ivs = {code: [iv for iv in t["intervals"] if iv[3] < end and (iv[4] is None or iv[4] > S)]
                   for code, t in T.items()} if intraday else None
        day_tr = {code: traits(t["daily"], t["intervals"], S) for code, t in T.items()} if intraday else None
        day_sel = None

        def pick(now):
            nonlocal active, linger, day_sel
            if intraday:
                sel = select_intraday(T, now, S, basis, c, prices, day_ivs, day_tr)
            else:
                if day_sel is None:  # 그날 시작 전 자료만 쓰므로 하루 동안 같음
                    day_sel = select_day(T, S, basis, c, set())
                sel = day_sel
            if follow == "track":
                for code, since in active.items():
                    if code not in sel:
                        linger.setdefault(code, set()).update(
                            iv[0] for iv in T[code]["intervals"] if iv[3] >= since and _is_open(iv, now))
                linger = {k: {i for i in v if _is_open(by_id[k][i], now)} for k, v in linger.items()}
                linger = {k: v for k, v in linger.items() if v}
                busy = sum(1 for k in linger if k not in sel)
                n_new = None if limit is None else max(0, limit - busy)
            else:
                n_new = limit
            chosen = sel if n_new is None else sel[:n_new]
            active = {code: active.get(code, now) for code in chosen}
            picks.append((now, list(chosen)))
            # 지금 열려 있거나 오늘 안에 열릴, 따라갈 수 있는 거래(새 거래만 + 끝까지 추적 중인 거래)
            elig = []
            for code in set(active) | set(linger):
                if T[code].get("invest", 0.0) <= 0:
                    continue
                since, lids = active.get(code), linger.get(code, ())
                for iv in T[code]["intervals"]:
                    if iv[3] < end and (iv[4] is None or iv[4] > now) and \
                            ((since is not None and iv[3] >= since) or iv[0] in lids):
                        elig.append((iv[3], code, iv))
            elig.sort(key=lambda x: x[0])
            seats = len(active) + sum(1 for k in linger if k not in active)
            st.update(elig=elig, ptr=0, live=[], w=slot if slot else (1.0 / seats if seats else 0.0))

        counts, next_pick = [], S
        for t in range(S, end, step):
            if t >= next_pick or (intraday and not active):
                pick(t)
                counts.append(len(active))
                next_pick = t + pick_every if often else end
            ex = {}
            tr = trend_mult(closes, _price(prices, "BTC-USDT-SWAP", t)) if c.get("C1") else 0
            elig, w = st["elig"], st["w"]
            while st["ptr"] < len(elig) and elig[st["ptr"]][0] <= t:
                st["live"].append(elig[st["ptr"]][1:])
                st["ptr"] += 1
            live = st["live"] = [x for x in st["live"] if x[1][4] is None or x[1][4] > t]
            per = {}
            for code, iv in live:
                inv = T[code]["invest"]
                p = _price(prices, iv[1], t)
                if p is None:
                    continue
                key = (code, iv[0])
                if key in stopped:
                    continue
                if c.get("B3"):  # 우리가 산 가격보다 5% 불리하면 그 거래는 닫고 다시 사지 않음
                    e = entry.setdefault(key, p)
                    if (1 if iv[2] > 0 else -1) * (p / e - 1) <= -0.05:
                        stopped.add(key)
                        continue
                m = 1.0 if tr == 0 else (1.5 if (iv[2] > 0) == (tr > 0) else 0.5)
                per.setdefault(code, []).append((iv[1], iv[2] * p / inv, m))
            tcap = c.get("trader_cap")
            for code, items in per.items():
                g = sum(abs(v) for _, v, _ in items)  # 이 사람의 포지션 합 ÷ 투자금
                k = tcap / g if tcap and g > tcap else 1.0  # 한 사람 노출 상한
                for inst, v, m in items:
                    ex[inst] = ex.get(inst, 0.0) + w * v * m * k
            cap_c = float(c["max_coin_leverage"])
            ex = {k: max(-cap_c, min(cap_c, v)) for k, v in ex.items()}
            gross, cap = sum(abs(v) for v in ex.values()), float(c["max_total_leverage"])
            if gross > cap > 0:
                ex = {k: v * cap / gross for k, v in ex.items()}
            ex = {k: v * vs for k, v in ex.items()}
            need = set(ex) | set(broker.positions)
            mids = {i: _price(prices, i, t) for i in need}
            mids = {i: v for i, v in mids.items() if v}
            last_mids.update(mids)
            eq = broker.equity(last_mids)
            target = {k: v * eq for k, v in ex.items() if abs(v) > 1e-12 and k in mids}
            if guards.paused(t):
                target = only_reduce(target, broker.sizes(), mids)
            if not broker.liquidated:
                for f in broker.execute(plan_trades(broker.sizes(), target, mids, eq, c), mids, t):
                    rt[f["coin"]] = rt.get(f["coin"], 0.0) + f["realized"] - f["fee"]
                    if f["coin"] not in broker.positions:  # 이 코인 포지션이 끝남 → 손익 판정(B2)
                        guards.on_close(t, rt.pop(f["coin"]))
                broker.check_liquidation(last_mids)
            eq = broker.equity(last_mids)
            guards.on_equity(t, eq)
            curve.append((t, eq))
            expo.append((t, broker.gross_exposure(last_mids) / eq if eq > 0 else 0.0))
        n_active.append(sum(counts) / len(counts) if counts else 0)
    return {"curve": curve, "exposure": expo, "broker": broker, "n_active": n_active, "picks": picks,
            "metrics": metrics(curve, expo, broker, n_active, days, c["initial_capital"])}


def metrics(curve: list, expo: list, broker, n_active: list, days: list, cap0: float) -> dict:
    """수익률, 최대 낙폭, 하루 손익 흔들림, 수수료, 매매 수, 평균 노출, 평균 인원, 아무도 없던 날."""
    if not curve:
        return {}
    peak, mdd = cap0, 0.0
    for _, e in curve:
        peak = max(peak, e)
        mdd = max(mdd, 1 - e / peak if peak > 0 else 0.0)
    rets = daily_returns(curve, days, cap0)
    m = sum(rets) / len(rets) if rets else 0.0
    sd = math.sqrt(sum((r - m) ** 2 for r in rets) / len(rets)) if rets else 0.0
    return {"ret": curve[-1][1] / cap0 - 1, "mdd": mdd, "daily_std": sd, "fees": broker.fees_paid,
            "fills": broker.n_trades, "avg_exposure": sum(x for _, x in expo) / len(expo),
            "avg_n": sum(n_active) / len(n_active), "zero_days": sum(1 for n in n_active if n == 0)}


def daily_returns(curve: list, days: list, cap0: float) -> list:
    """하루마다(그날 시작 → 다음 날 시작) 계좌 수익률. 마지막 날은 기록의 끝까지."""
    at = dict(curve)
    marks = [cap0] + [at[S] for S in days[1:] if S in at] + [curve[-1][1]]
    return [b / a - 1 for a, b in zip(marks, marks[1:]) if a > 0]


def sharpe(rets: list) -> float:
    """샤프 점수 = 하루 평균 수익률 ÷ 하루 수익률의 흔들림(표준편차). 흔들림이 0이면 0 (판정 기준, 사용자 동의 12/19)."""
    if not rets:
        return 0.0
    m = sum(rets) / len(rets)
    sd = math.sqrt(sum((r - m) ** 2 for r in rets) / len(rets))
    return m / sd if sd > 0 else 0.0
