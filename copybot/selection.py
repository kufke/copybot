"""따라 할 트레이더 고르기: 당일 수익 상위 K명."""

from __future__ import annotations


def select_top(rows: list, cfg: dict, exclude: set | None = None) -> list:
    """rows: [{"address", "account_value", "perf": {"day": {"pnl","roi","vlm"}, ...}}]

    거르는 기준
      1) 계좌가 너무 작은 사람(min_account_value 미만) → 운이 크게 작용, 따라 하기 어려움
      2) 하루 거래량이 계좌의 max_daily_turnover 배를 넘는 사람 → 초단타 봇/시장조성자,
         몇 초 단위로 사고팔아 따라 할 수 없음
      3) 당일 수익이 0 이하인 사람
    남은 사람 중 rank_by(pnl 또는 roi) 순으로 top_k명.
    """
    window = cfg.get("rank_window", "day")
    key = cfg.get("rank_by", "pnl")
    exclude = exclude or set()
    cands = []
    for r in rows:
        p = r.get("perf", {}).get(window)
        if not p:
            continue
        av = r.get("account_value", 0.0)
        if r["address"] in exclude or av < cfg["min_account_value"]:
            continue
        days = {"day": 1, "week": 7, "month": 30}.get(window, 1)
        if av > 0 and p.get("vlm", 0) / days / av > cfg["max_daily_turnover"]:
            continue
        if p.get("pnl", 0) <= 0:
            continue
        cands.append({"address": r["address"], "account_value": av,
                      "pnl": p.get("pnl", 0.0), "roi": p.get("roi", 0.0),
                      "vlm": p.get("vlm", 0.0), "name": r.get("display_name")})
    cands.sort(key=lambda c: c[key], reverse=True)
    picked = cands[: int(cfg["top_k"])]
    for i, c in enumerate(picked, 1):
        c["rank"] = i
    return picked


def trader_weights(picked: list, cfg: dict) -> dict:
    """각 트레이더에게 내 돈을 얼마씩 나눠 줄지(합계 1)."""
    if not picked:
        return {}
    if cfg.get("weighting") == "pnl":
        tot = sum(max(c["pnl"], 0) for c in picked) or 1.0
        return {c["address"]: max(c["pnl"], 0) / tot for c in picked}
    w = 1.0 / len(picked)
    return {c["address"]: w for c in picked}


def rerank_by_perp(api, rows: list, cfg: dict, log=print) -> list:
    """순위표 상위 후보를 각자의 '선물 매매 손익'(최근 24시간)으로 다시 줄 세운다.
    순위표 숫자에는 코인을 그냥 들고 있어서 오른 이익(현물)도 섞여 있고, 몇 시간 늦게 갱신되기 때문.
    실제 데이터 확인(2026-12-15): 당일 상위 35명 중 8명은 선물 포지션이 아예 없었음."""
    import copy
    c2 = copy.deepcopy(cfg)
    c2["top_k"] = int(cfg.get("rank_candidates", 150))
    cands = select_top(rows, c2)
    span = {"day": "perpDay", "week": "perpWeek", "month": "perpMonth"}.get(cfg.get("rank_window", "day"), "perpDay")
    out = []
    for c in cands:
        try:
            pf = api.portfolio(c["address"])
        except Exception as e:  # 한 명 실패해도 계속
            log(f"[명단] 손익 기록 실패 {c['address'][:10]}: {e}")
            continue
        w = pf.get(span) or {}
        pnl, av = w.get("pnl", []), w.get("account_value", [])
        if len(pnl) < 2 or not av:
            continue
        p = pnl[-1][1] - pnl[0][1]
        av0, av1 = av[0][1], av[-1][1]
        if p <= 0 or av1 < cfg["min_account_value"]:
            continue
        out.append(dict(c, pnl=p, roi=p / av0 if av0 > 0 else 0.0, account_value=av1, board_pnl=c["pnl"]))
    out.sort(key=lambda c: c[cfg.get("rank_by", "pnl")], reverse=True)
    picked = out[: int(cfg["top_k"])]
    for i, c in enumerate(picked, 1):
        c["rank"] = i
    return picked
