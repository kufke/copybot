"""따라 하기 계산: 상위 트레이더들의 포지션을 합쳐 '내가 들고 있어야 할 포지션'을 정한다.

예) 트레이더 A가 계좌 10만 달러로 비트코인 20만 달러어치 매수(=2배 레버리지)라면,
    A에게 배정된 내 돈(예: 1만 달러 ÷ 35명 ≈ 286달러)의 2배인 571달러어치 비트코인을 산다.
    35명 모두에 대해 이렇게 계산해 코인별로 더한 것이 '목표 포지션'이다.
    공매도(가격 하락에 거는 것)도 똑같이 마이너스로 더한다.
"""

from __future__ import annotations


def target_notionals(trader_states: dict, weights: dict, mids: dict, equity: float,
                     cfg: dict) -> dict:
    """trader_states: {address: {"account_value": float, "positions": {coin: {"size": float}}}}
    반환: {coin: 목표 금액(+매수 / -공매도, 달러)}"""
    skip = tuple(cfg.get("skip_coin_prefixes", []))
    ratio = float(cfg.get("copy_ratio", 1.0))
    t_cap = float(cfg.get("max_trader_leverage", 0) or 0)
    exposure = {}  # 코인별 '계좌 대비 비중' 합계
    for addr, w in weights.items():
        st = trader_states.get(addr)
        if not st or st.get("account_value", 0) <= 0:
            continue  # 정보를 못 받은 트레이더 몫은 현금으로 둔다
        av = st["account_value"]
        levs = {}
        for coin, p in st.get("positions", {}).items():
            if skip and coin.startswith(skip) or ":" in coin:
                continue
            px = mids.get(coin)
            if not px:
                continue
            levs[coin] = p["size"] * px / av  # 이 트레이더가 이 코인에 건 비중(레버리지)
        g = sum(abs(v) for v in levs.values())
        k = t_cap / g if t_cap and g > t_cap else 1.0  # 한 사람의 과도한 레버리지는 상한까지만 반영
        for coin, lev in levs.items():
            exposure[coin] = exposure.get(coin, 0.0) + w * lev * k * ratio

    # 안전장치 1: 코인 하나 비중 상한
    cap_c = float(cfg.get("max_coin_leverage", 1.0))
    exposure = {c: max(-cap_c, min(cap_c, e)) for c, e in exposure.items()}
    # 안전장치 2: 전체 레버리지 상한(넘으면 전부 같은 비율로 줄임)
    gross = sum(abs(e) for e in exposure.values())
    cap = float(cfg.get("max_total_leverage", 3.0))
    if gross > cap > 0:
        k = cap / gross
        exposure = {c: e * k for c, e in exposure.items()}
    return {c: e * equity for c, e in exposure.items() if abs(e) > 1e-9}


def plan_trades(current: dict, target: dict, mids: dict, equity: float, cfg: dict) -> dict:
    """현재 포지션(코인 수량)과 목표 금액을 비교해 사고팔 수량을 정한다.
    차이가 작으면(계좌의 rebalance_band 미만) 수수료 아끼려고 그냥 둔다.
    목표에서 빠진 코인은 전부 정리한다."""
    band = float(cfg.get("rebalance_band", 0.01)) * equity
    min_usd = float(cfg.get("min_trade_usd", 10.0))
    orders = {}
    for coin in set(current) | set(target):
        px = mids.get(coin)
        if not px:
            continue
        cur_sz = current.get(coin, 0.0)
        cur_val = cur_sz * px
        tgt_val = target.get(coin, 0.0)
        diff = tgt_val - cur_val
        closing = coin not in target and cur_sz != 0
        if closing:
            orders[coin] = -cur_sz
        elif abs(diff) >= max(band, min_usd):
            orders[coin] = diff / px
    return orders
