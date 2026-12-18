"""거래소별 '데이터 출처'. 실시간 실행기는 거래소가 달라도 아래 세 가지만 씁니다.
  select(now)          → 따라 할 명단
  trader_state(code)   → 그 사람의 계좌 크기와 지금 포지션(+개별 거래 목록)
  mids()               → 지금 시세
"""

from __future__ import annotations

from .selection import rerank_by_perp, select_top
from .util import DAY_MS, now_ms


class HyperliquidSource:
    name = "하이퍼리퀴드"
    btc_symbol = "BTC"

    def closes_4h(self, coin: str, now: int) -> list:
        h4 = 4 * 3_600_000
        cs = self.api.candles(coin, "4h", now - 40 * h4, now)
        return [c[4] for c in cs if c[0] + h4 <= now]  # 끝난 봉만

    def __init__(self, api, cfg: dict, clock=None):
        self.api, self.cfg = api, cfg
        self.clock = clock or now_ms
        # 트레이더별로 '코인+방향' 포지션을 처음 본 시각. 하이퍼리퀴드는 코인마다 포지션이 하나로 합쳐져
        # 언제 열었는지 알려주지 않으므로, 우리가 처음 본 시각을 '연 시각'으로 쓴다.
        # 명단에 처음 들어온 순간 이미 들고 있던 포지션은 0(=예전 거래)으로 기록 → new_only면 따라 하지 않음.
        self.seen = {}

    def restore_seen(self, seen_items: dict) -> None:
        """다시 켰을 때 저장된 기록으로 '처음 본 시각'을 복원(안 하면 재시작 때 따라 한 포지션을 다 팔게 됨)."""
        for code, items in (seen_items or {}).items():
            self.seen.setdefault(code, {k: int(v.get("open_t") or 0) for k, v in items.items()})

    def select(self, now: int) -> list:
        rows = self.api.leaderboard()
        if self.cfg.get("rank_source", "perp") == "perp":
            picked = rerank_by_perp(self.api, rows, self.cfg)
        else:
            picked = select_top(rows, self.cfg)
        keep = {c["address"] for c in picked}
        for a in list(self.seen):  # 명단에서 빠진 사람은 잊음(다시 들어오면 그때부터 새로 따라 함)
            if a not in keep:
                self.seen.pop(a)
        return picked

    def trader_state(self, code: str) -> dict:
        st = self.api.clearinghouse_state(code)
        t = self.clock()
        first = code not in self.seen
        known = self.seen.setdefault(code, {})
        items = {}
        for coin, p in st["positions"].items():
            side = "long" if p["size"] > 0 else "short"
            key = f"{coin}:{side}"
            if key not in known:
                known[key] = 0 if first else t
            items[key] = {"inst": coin, "side": side, "lever": p.get("leverage") or 0.0,
                          "notional": abs(p.get("value") or 0.0), "open_t": known[key], "size": p["size"]}
        for k in list(known):  # 정리된 포지션은 지움(다시 열면 새 거래)
            if k not in items:
                known.pop(k)
        st["items"] = items
        return st

    def mids(self) -> dict:
        return self.api.all_mids()


# ── OKX ──
def okx_score_24h(pnl_rows: list, now: int) -> tuple:
    """하루 단위 손익(한국시간 새벽 1시 시작)으로 '최근 24시간 손익'을 어림한다.
    오늘 손익 + 어제 손익 × (오늘 아직 안 지난 비율). 예) 오전 7시면 오늘 6시간치 + 어제의 75%."""
    if not pnl_rows:
        return 0.0, 0.0
    rows = sorted(pnl_rows)
    today = [r for r in rows if r[0] <= now < r[0] + DAY_MS]
    if not today:  # 오늘 칸이 아직 없으면 가장 최근 하루
        return rows[-1][1], rows[-1][2]
    t0, p0, r0 = today[-1]
    prev = [r for r in rows if r[0] == t0 - DAY_MS]
    frac_left = max(0.0, 1.0 - (now - t0) / DAY_MS)
    p1, r1 = (prev[0][1], prev[0][2]) if prev else (0.0, 0.0)
    return p0 + p1 * frac_left, r0 + r1 * frac_left


def okx_score_today(pnl_rows: list, now: int) -> tuple:
    """오늘(한국시간 새벽 1시부터 지금까지) 손익. 오늘 칸이 아직 없으면 0."""
    for t0, p, r in pnl_rows:
        if t0 <= now < t0 + DAY_MS:
            return p, r
    return 0.0, 0.0


def okx_score_window(pnl_rows: list, now: int, days: int = 30) -> tuple:
    """오늘(아직 안 끝난 날)을 빼고, 어제까지 끝난 최근 days일의 손익 합계와 손익률 합계, 그리고 기록이 있는 날 수.
    예) days=30이면 어제부터 거꾸로 30일. 네 번째 계좌(30일 수익률로 고르기, 12/18)에서 씀."""
    done = sorted(r for r in pnl_rows if r[0] + DAY_MS <= now)
    if not done:
        return 0.0, 0.0, 0
    last = done[-1][0]
    w = [r for r in done if r[0] > last - days * DAY_MS]
    return sum(r[1] for r in w), sum(r[2] for r in w), len(w)


def okx_positions(subpos: list, instruments: dict, crypto_only: bool = True) -> dict:
    """개별 거래(subposition)들을 코인별 보유 수량(+매수/−공매도, 코인 개수)으로 합친다.
    OKX 선물은 '계약' 단위라 계약 1개당 코인 수(ctVal)를 곱해야 한다. 예) BTC 1계약 = 0.01 BTC."""
    pos = {}
    for s in subpos:
        ins = instruments.get(s["inst"])
        if not ins or ins["ct_val"] <= 0:
            continue
        if crypto_only and ins["category"] not in ("1", ""):
            continue  # 주식·원자재를 따라가는 선물은 제외(코인만)
        size = s["contracts"] * ins["ct_val"] * (1 if s["side"] == "long" else -1)
        pos[s["inst"]] = pos.get(s["inst"], 0.0) + size
    return {k: {"size": v} for k, v in pos.items() if abs(v) > 0}


class OKXSource:
    name = "OKX"
    btc_symbol = "BTC-USDT-SWAP"

    def closes_4h(self, coin: str, now: int) -> list:
        return self.api.recent_closes(coin, "4H", 40)

    def __init__(self, api, cfg: dict, clock=None, log=print):
        self.api, self.cfg, self.log = api, cfg, log
        self.invest = {}  # code -> 리드 트레이더 투자금(계좌 크기)
        self._stats_cache = {}
        self.names = {}
        self.clock = clock

    def select(self, now: int) -> list:
        cfg = self.cfg
        leads = self.api.lead_traders(cfg.get("okx_inst_type", "SWAP"))
        if cfg.get("crypto_only", True):
            leads = [x for x in leads if not x["tradfi"]]
        scored = []
        period = cfg.get("okx_rank_period", "today")
        days = int(cfg.get("okx_rank_days", 30))
        key = cfg.get("rank_by", "pnl")
        for x in leads:
            try:  # 기간으로 고를 때는 그 기간을 다 보려고 90일 기록(last_days=3)을 받음
                rows = self.api.daily_pnl(x["code"], cfg.get("okx_inst_type", "SWAP"), 3 if period == "window" else 1)
            except Exception as e:
                self.log(f"[OKX] 손익 조회 실패 {x['name']}: {e}")
                continue
            if period == "window":
                p, r, n = okx_score_window(rows, now, days)
                if n < days - 2:  # 기록이 기간보다 짧은 사람(새로 온 사람)은 뺌
                    continue
            elif period == "today":
                p, r = okx_score_today(rows, now)
            else:
                p, r = okx_score_24h(rows, now)
            if {"pnl": p, "roi": r}[key] > 0:
                scored.append(dict(x, pnl=p, roi=r))
        scored.sort(key=lambda c: c[cfg.get("rank_by", "pnl")], reverse=True)
        picked = []
        for c in scored:
            if len(picked) >= int(cfg["top_k"]):
                break
            cached = self._stats_cache.get(c["code"])
            if cached and now - cached[0] < 6 * 3_600_000:
                inv = cached[1]
            else:
                try:
                    st = self.api.stats(c["code"], cfg.get("okx_inst_type", "SWAP"))
                except Exception:
                    continue
                inv = st.get("invest", 0.0)
                self._stats_cache[c["code"]] = (now, inv)
            if inv < cfg.get("okx_min_invest", 1000.0):
                continue
            try:  # 포지션을 공개하지 않는 리드 트레이더는 따라 할 수 없으므로 건너뜀
                self.api.current_subpositions(c["code"], cfg.get("okx_inst_type", "SWAP"))
            except Exception:
                continue
            self.invest[c["code"]] = inv
            self.names[c["code"]] = c["name"]
            picked.append({"address": c["code"], "name": c["name"], "pnl": c["pnl"], "roi": c["roi"],
                           "account_value": inv, "copiers": c["copiers"]})
        for i, c in enumerate(picked, 1):
            c["rank"] = i
        return picked

    def trader_state(self, code: str) -> dict:
        subs = self.api.current_subpositions(code, self.cfg.get("okx_inst_type", "SWAP"))
        ins = self.api.instruments(self.cfg.get("okx_inst_type", "SWAP"))
        items = {}
        for s in subs:
            i = ins.get(s["inst"])
            if not i or (self.cfg.get("crypto_only", True) and i["category"] not in ("1", "")):
                continue
            notional = s["contracts"] * i["ct_val"] * (s["mark_px"] or s["open_px"])
            size = s["contracts"] * i["ct_val"] * (1 if s["side"] == "long" else -1)
            items[str(s["id"])] = {"inst": s["inst"], "side": s["side"], "lever": s["lever"],
                                   "notional": notional, "open_t": s["open_t"], "size": size}
        return {"account_value": self.invest.get(code, 0.0),
                "positions": okx_positions(subs, ins, self.cfg.get("crypto_only", True)),
                "items": items}

    def mids(self) -> dict:
        return self.api.tickers(self.cfg.get("okx_inst_type", "SWAP"))


def make_source(cfg: dict, api=None, log=print):
    if cfg.get("exchange", "hyperliquid") == "okx":
        from .okx import OKXAPI
        api = api or OKXAPI(cfg.get("okx_api_url", "https://www.okx.com"), cfg.get("okx_req_per_sec", 2.0))
        return OKXSource(api, cfg, log=log)
    from .hyperliquid import HyperliquidAPI
    api = api or HyperliquidAPI(cfg["api_url"], cfg["leaderboard_url"], cfg["rate_limit_weight_per_min"])
    return HyperliquidSource(api, cfg)
