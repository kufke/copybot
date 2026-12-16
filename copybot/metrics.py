"""성과 지표 계산."""

from __future__ import annotations

import math

from .util import DAY_MS


def max_drawdown(curve: list) -> float:
    """최대 낙폭: 가장 높았던 때 대비 가장 많이 떨어진 비율(음수)."""
    peak, mdd = -math.inf, 0.0
    for _, v in curve:
        peak = max(peak, v)
        if peak > 0:
            mdd = min(mdd, v / peak - 1)
    return mdd


def daily_returns(curve: list, day_starts: list) -> list:
    """day_starts 각 시각부터 24시간 동안의 수익률 목록."""
    from .util import step_value
    out = []
    for s in day_starts:
        e = s + DAY_MS
        if not curve or e > curve[-1][0] + 1:
            break
        a, b = step_value(curve, s), step_value(curve, e)
        if a > 0:
            out.append((s, b / a - 1))
    return out


def summarize(curve: list, initial: float, broker=None, day_starts: list | None = None) -> dict:
    if not curve:
        return {}
    final = curve[-1][1]
    days = (curve[-1][0] - curve[0][0]) / DAY_MS
    s = {
        "start": curve[0][0], "end": curve[-1][0], "days": days,
        "initial": initial, "final": final, "return": final / initial - 1,
        "max_drawdown": max_drawdown(curve),
    }
    if day_starts:
        dr = daily_returns(curve, day_starts)
        rs = [r for _, r in dr]
        s["daily"] = dr
        if rs:
            mu = sum(rs) / len(rs)
            sd = (sum((r - mu) ** 2 for r in rs) / max(1, len(rs) - 1)) ** 0.5
            s.update({"win_days": sum(r > 0 for r in rs), "n_days": len(rs),
                      "best_day": max(rs), "worst_day": min(rs), "avg_day": mu,
                      "sharpe": (mu / sd * math.sqrt(365)) if sd > 0 else 0.0})
    if broker is not None:
        s.update({"fees": broker.fees_paid, "volume": broker.volume, "n_trades": broker.n_trades,
                  "liquidated": broker.liquidated,
                  "turnover_per_day": broker.volume / initial / max(days, 1e-9)})
    return s
