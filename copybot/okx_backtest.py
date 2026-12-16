"""OKX 리드 트레이더 따라 하기 — 과거 기록으로 되돌려 보기.

'지난 N일 동안 매일(한국시간 새벽 1시) 전날 수익 상위 K명을 뽑고,
 5분마다 그들의 포지션을 확인해 똑같이 따라 샀다면?'을 계산합니다.
  - 순위: OKX가 공개한 리드 트레이더별 하루 손익
  - 포지션: 지난 거래 기록(언제 열고 언제 닫았는지) + 지금 열려 있는 거래
  - 가격: 5분봉 시가로 체결(+수수료, 슬리피지)
한계: 후보는 '지금' 리드 트레이더 목록(그만둔 사람은 빠짐), 투자금은 현재 값으로 고정, 펀딩비 제외.
"""

from __future__ import annotations

import bisect

from .backtest import Cache, _spearman
from .paper import PaperBroker
from .selection import trader_weights
from .strategy import plan_trades, target_notionals
from .util import DAY_MS, fmt_kst, last_kst_hour_boundary, now_ms

BARS = {1: "1m", 5: "5m", 15: "15m", 30: "30m", 60: "1H"}


class OKXPositionPath:
    """한 트레이더의 코인별 보유 수량(코인 개수, +매수/−공매도) 변화."""

    def __init__(self, intervals: list):
        ev = {}
        for inst, size, t0, t1 in intervals:
            ev.setdefault(inst, []).append((t0, size))
            if t1 is not None:
                ev[inst].append((t1, -size))
        self.times, self.sizes = {}, {}
        for inst, es in ev.items():
            es.sort()
            ts, ss, cur = [], [], 0.0
            for t, d in es:
                cur += d
                if ts and ts[-1] == t:
                    ss[-1] = cur
                else:
                    ts.append(t)
                    ss.append(cur)
            self.times[inst], self.sizes[inst] = ts, ss

    def at(self, t: int) -> dict:
        out = {}
        for inst, ts in self.times.items():
            i = bisect.bisect_right(ts, t) - 1
            if i >= 0 and abs(self.sizes[inst][i]) > 1e-12:
                out[inst] = {"size": self.sizes[inst][i]}
        return out

    def insts_held(self, a: int, b: int) -> set:
        res = set()
        for inst, ts in self.times.items():
            idx = bisect.bisect_right(ts, a) - 1  # a 시점의 상태(−1이면 아직 아무것도 없음)
            i1 = bisect.bisect_right(ts, b)
            vals = self.sizes[inst][max(idx + 1, 0):i1]
            if idx >= 0:
                vals = [self.sizes[inst][idx]] + vals
            if any(abs(s) > 1e-12 for s in vals):
                res.add(inst)
        return res


def build_intervals(history: list, current: list, instruments: dict, crypto_only: bool = True):
    """거래 기록 → (코인, 크기, 연 시각, 닫은 시각) 목록. 닫은 시각이 비어 있는 기록은 세어서 뺀다."""
    out, skipped = [], 0
    for rows, is_open in ((history, False), (current, True)):
        for s in rows:
            ins = instruments.get(s["inst"])
            if not ins or ins["ct_val"] <= 0 or s["open_t"] is None:
                continue
            if crypto_only and ins["category"] not in ("1", ""):
                continue
            if not is_open and s["close_t"] is None:
                skipped += 1
                continue
            size = s["contracts"] * ins["ct_val"] * (1 if s["side"] == "long" else -1)
            out.append((s["inst"], size, s["open_t"], None if is_open else s["close_t"]))
    return out, skipped


class OKXBacktester:
    def __init__(self, cfg: dict, api, cache_dir: str | None = None, log=print):
        self.cfg, self.api, self.log = cfg, api, log
        self.cache = Cache(cache_dir)

    def run(self, days: int = 7, end_ms: int | None = None) -> dict:
        cfg, api, log = self.cfg, self.api, self.log
        it = cfg.get("okx_inst_type", "SWAP")
        days = max(1, min(int(days), 28))
        end_ms = end_ms or now_ms()
        today = last_kst_hour_boundary(end_ms, 1)  # OKX 하루 = 한국시간 새벽 1시 시작
        start, end = today - days * DAY_MS, today
        day_starts = [start + d * DAY_MS for d in range(days)]
        key = end_ms // 3_600_000
        log(f"[OKX 백테스트] 기간 {fmt_kst(start)} ~ {fmt_kst(end)} (KST), {days}일")

        leads = self.cache.get(f"okx:leads:{it}:{key}", lambda: api.lead_traders(it))
        if cfg.get("crypto_only", True):
            leads = [x for x in leads if not x["tradfi"]]
        log(f"[OKX 백테스트] 리드 트레이더 {len(leads)}명 하루 손익 조회…")
        pnl = {}
        for x in leads:
            try:
                rows = self.cache.get(f"okx:pnl2:{x['code']}:{key}", lambda c=x["code"]: api.daily_pnl(c, it, 2))
                pnl[x["code"]] = {int(r[0]): (r[1], r[2]) for r in rows}
            except Exception as e:
                log(f"  손익 실패 {x['name']}: {e}")
        names = {x["code"]: x["name"] for x in leads}
        invest = {}

        def get_invest(code):
            if code not in invest:
                try:
                    st = self.cache.get(f"okx:stats:{code}:{key}", lambda: api.stats(code, it))
                    invest[code] = st.get("invest", 0.0)
                except Exception:
                    invest[code] = 0.0
            return invest[code]

        instruments = self.cache.get(f"okx:ins:{it}:{key}", lambda: api.instruments(it))
        max_pages = int(cfg.get("okx_history_pages", 40))
        hist_since = start - 14 * DAY_MS
        paths, coverage, info = {}, {}, {"skipped_rows": 0, "hidden": 0}

        def get_path(code):
            """그 사람의 포지션 변화(없으면 None: 포지션 비공개 등)."""
            if code in paths:
                return paths[code]
            try:
                hist = self.cache.get(f"okx:hist:{code}:{start}:{key}",
                                      lambda: api.subpositions_history(code, hist_since, it, max_pages))
                cur = self.cache.get(f"okx:cur:{code}:{key}", lambda: api.current_subpositions(code, it))
            except Exception as e:
                info["hidden"] += 1
                log(f"  포지션 비공개/조회 실패 {names.get(code, code)}: {str(e)[:60]}")
                paths[code] = None
                return None
            iv, sk = build_intervals(hist, cur, instruments, cfg.get("crypto_only", True))
            info["skipped_rows"] += sk
            paths[code] = OKXPositionPath(iv)
            opens = [s["open_t"] for s in hist if s["open_t"]]
            coverage[code] = min(opens) if (len(hist) >= max_pages * 100 and opens) else -1
            return paths[code]

        # 매일 명단: 전날 하루 손익 상위(포지션을 볼 수 있는 사람만)
        log("[OKX 백테스트] 날마다 명단 고르기 + 거래 기록 조회…")
        selections = []
        for S in day_starts:
            cands = [(v[S - DAY_MS][0], v[S - DAY_MS][1], c) for c, v in pnl.items() if S - DAY_MS in v]
            cands = sorted([c for c in cands if c[0] > 0], reverse=True)
            if cfg.get("rank_by", "pnl") == "roi":
                cands.sort(key=lambda c: c[1], reverse=True)
            sel = []
            for p, r, code in cands:
                if len(sel) >= int(cfg["top_k"]):
                    break
                inv = get_invest(code)
                if inv < cfg.get("okx_min_invest", 1000.0):
                    continue
                if get_path(code) is None or coverage.get(code, -1) > S:
                    continue
                sel.append({"address": code, "name": names.get(code, ""), "pnl": p, "roi": r,
                            "account_value": inv})
            for i, c in enumerate(sel, 1):
                c["rank"] = i
            selections.append(sel)

        traders = sorted({c["address"] for sel in selections for c in sel})
        usable, dropped = selections, 0
        log(f"[OKX 백테스트] {days}일간 뽑힌 트레이더 {len(traders)}명 (포지션 비공개로 건너뜀 {info['hidden']}명)")

        insts = {"BTC-USDT-SWAP"}
        for S, sel in zip(day_starts, usable):
            for c in sel:
                insts |= paths[c["address"]].insts_held(S, S + DAY_MS)
        iv_min = int(cfg.get("interval_minutes", 5))
        bar = BARS.get(iv_min, "5m")
        iv_min = {v: k for k, v in BARS.items()}[bar]
        log(f"[OKX 백테스트] 코인 {len(insts)}종 {bar}봉 조회…")
        prices = {}
        for inst in sorted(insts):
            try:
                cs = self.cache.get(f"okx:candle:{inst}:{bar}:{start}:{end}",
                                    lambda s=inst: api.candles(s, bar, start, end))
            except Exception as e:
                log(f"  {inst} 시세 실패: {e}")
                continue
            if cs:
                prices[inst] = ([c[0] for c in cs], [c[1] for c in cs], [c[4] for c in cs])
        iv_ms = iv_min * 60_000

        def price(inst, t):
            p = prices.get(inst)
            if not p:
                return None
            i = bisect.bisect_right(p[0], t) - 1
            if i < 0:
                return p[1][0]
            return p[2][i] if t >= p[0][i] + iv_ms else p[1][i]

        broker = PaperBroker(cfg["initial_capital"], cfg["taker_fee"], cfg["slippage_bps"])
        curve, trades, last_mids = [], [], {}
        n_ticks = days * DAY_MS // iv_ms
        for k in range(n_ticks + 1):
            t = start + k * iv_ms
            d = min(days - 1, (t - start) // DAY_MS)
            sel = usable[d]
            weights = trader_weights(sel, cfg)
            states = {c["address"]: {"account_value": invest.get(c["address"], 0.0),
                                     "positions": paths[c["address"]].at(t)} for c in sel}
            need = set(broker.positions) | {i for s in states.values() for i in s["positions"]}
            mids = {i: price(i, t) for i in need}
            mids = {i: v for i, v in mids.items() if v}
            last_mids.update(mids)
            eq = broker.equity(last_mids)
            if k < n_ticks and not broker.liquidated:
                target = target_notionals(states, weights, mids, eq, cfg)
                orders = plan_trades(broker.sizes(), target, mids, eq, cfg)
                trades += broker.execute(orders, mids, t)
                broker.check_liquidation(last_mids)
            curve.append((t, broker.equity(last_mids)))

        def at(series, t):
            i = bisect.bisect_right([c[0] for c in series], t) - 1
            return series[max(0, i)][1]

        b0, b1 = price("BTC-USDT-SWAP", start), price("BTC-USDT-SWAP", end)
        daily = []
        for d, (S, sel) in enumerate(zip(day_starts, usable)):
            nxt = [pnl[c["address"]][S][1] for c in sel if S in pnl.get(c["address"], {})]
            a, b = at(curve, S), at(curve, S + DAY_MS)
            bs, be = price("BTC-USDT-SWAP", S), price("BTC-USDT-SWAP", S + DAY_MS)
            daily.append({"day": fmt_kst(S), "n_followed": len(sel), "n_selected": len(selections[d]),
                          "copy_return": b / a - 1 if a else 0.0,
                          "traders_next_day_avg_roi": sum(nxt) / len(nxt) if nxt else None,
                          "traders_next_day_win_rate": sum(r > 0 for r in nxt) / len(nxt) if nxt else None,
                          "btc_return": (be / bs - 1) if bs and be else None})

        # 어제 순위가 오늘도 이어지는가(리드 트레이더 전체, 최근 약 29일)
        persistence, top_vs_all = [], []
        all_days = sorted({t for v in pnl.values() for t in v})
        for S in all_days[1:]:
            pairs, rows = [], []
            for code, v in pnl.items():
                if S in v and S - DAY_MS in v:
                    pairs.append((v[S - DAY_MS][0], v[S][0]))
                    rows.append((v[S - DAY_MS][0], v[S][1]))
            if len(pairs) > 10:
                persistence.append(_spearman(pairs))
                top = sorted([r for r in rows if r[0] > 0], reverse=True)[: int(cfg["top_k"])]
                med = lambda xs: sorted(xs)[len(xs) // 2]
                if top:
                    top_vs_all.append((fmt_kst(S)[:10], med([r[1] for r in top]), med([r[1] for r in rows])))

        return {"start": start, "end": end, "days": days, "curve": curve, "trades": trades,
                "broker": broker, "daily": daily, "day_starts": day_starts,
                "btc_return": (b1 / b0 - 1) if b0 and b1 else None,
                "selections": selections, "usable": usable, "pool_size": len(pnl),
                "n_traders": len(traders), "dropped_for_coverage": dropped,
                "position_mismatches": info["skipped_rows"], "hidden_traders": info["hidden"], "coins": sorted(prices),
                "persistence": persistence, "top_vs_all": top_vs_all,
                "api_weight": getattr(api, "n_requests", 0), "names": names}
