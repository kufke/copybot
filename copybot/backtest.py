"""과거 데이터로 되돌려 보기(백테스트).

'만약 지난 N일 동안 매일 아침 전날 수익 상위 K명을 뽑아 따라 했다면?'을 실제 기록으로 계산합니다.
  - 순위: 각 트레이더의 손익 기록(portfolio)으로 매일의 '직전 24시간 수익'을 다시 계산
  - 포지션: 체결 기록(fills)으로 그 시점에 무엇을 얼마나 들고 있었는지 복원
  - 가격: 15분봉 시가로 체결했다고 가정(+수수료, 슬리피지)
  - 미래 정보는 쓰지 않음: 그날 명단은 '그 전날까지'의 수익으로만 뽑음

알려진 한계(보고서에 적음)
  - 후보군(pool)은 '지금' 순위표에서 고르므로 약간의 생존 편향이 있음
  - 하이퍼리퀴드는 트레이더별 최근 체결 10,000건만 주므로, 매매가 아주 잦은 사람은 기간 앞부분이 빠질 수 있음
  - 펀딩비(선물 보유 비용)는 계산하지 않음
"""

from __future__ import annotations

import bisect
import hashlib
import json
import os

from .paper import PaperBroker
from .selection import trader_weights
from .strategy import plan_trades, target_notionals
from .util import DAY_MS, fmt_kst, last_kst_hour_boundary, now_ms, step_value

INTERVALS = {1: "1m", 3: "3m", 5: "5m", 15: "15m", 30: "30m", 60: "1h"}


def _perp_coin(c: str) -> bool:
    return bool(c) and not c.startswith(("@", "#")) and ":" not in c and "/" not in c


class Cache:
    def __init__(self, d: str | None):
        self.d = d
        if d:
            os.makedirs(d, exist_ok=True)

    def get(self, key: str, fn):
        if not self.d:
            return fn()
        p = os.path.join(self.d, hashlib.sha1(key.encode()).hexdigest()[:20] + ".json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        v = fn()
        with open(p, "w", encoding="utf-8") as f:
            json.dump(v, f)
        return v


class Series:
    """트레이더 한 명의 손익/계좌가치 기록(week·month 두 해상도)."""

    WINDOWS = ("day", "week", "month")  # 촘촘한 기록부터 사용
    PERP = {"day": "perpDay", "week": "perpWeek", "month": "perpMonth"}

    def __init__(self, pf: dict, perp: bool = True):
        # perp=True: 선물 매매 손익·선물 계좌가치 기록 사용(없으면 전체 기록)
        def win(w):
            if perp and pf.get(self.PERP[w], {}).get("pnl"):
                return pf[self.PERP[w]]
            return pf.get(w, {})
        self.pnl = {w: [tuple(x) for x in win(w).get("pnl", [])] for w in self.WINDOWS}
        av = {}
        for w in reversed(self.WINDOWS):  # 같은 시각이면 촘촘한 기록 값이 우선
            for t, v in win(w).get("account_value", []):
                av[int(t)] = v
        self.av = sorted(av.items())
        self.av_t = [t for t, _ in self.av]
        self.vlm_month = pf.get("month", {}).get("vlm", 0.0)

    def pnl_between(self, a: int, b: int):
        for w in self.WINDOWS:
            s = self.pnl[w]
            if len(s) >= 2 and s[0][0] <= a and b <= s[-1][0] + 60_000:
                return step_value(s, b) - step_value(s, a)
        return None

    def account_value(self, t: int) -> float:
        return step_value(self.av, t, 0.0)

    def account_value_mtm(self, t: int, path, price, step_ms: int) -> float:
        """기록 사이 시점의 계좌가치: 직전 기록값 + (그 뒤 들고 있던 포지션 × 가격 변화).
        단순 직선 보간보다 훨씬 정확하다(수수료·펀딩비는 무시)."""
        i = bisect.bisect_right(self.av_t, t) - 1
        if i < 0 or path is None:
            return self.account_value(t)
        tk, v = self.av[i]
        if tk == t:
            return v
        grid = list(range(tk, t, step_ms)) + [t]
        for g0, g1 in zip(grid, grid[1:]):
            for coin, p in path.at(g0).items():
                a, b = price(coin, g0), price(coin, g1)
                if a and b:
                    v += p["size"] * (b - a)
        return v


class PositionPath:
    """체결 기록으로 복원한 코인별 보유 수량 변화."""

    def __init__(self, fills: list, current_positions: dict, start: int):
        self.times, self.sizes = {}, {}
        by_coin = {}
        for f in fills:
            if _perp_coin(f.get("coin", "")):
                by_coin.setdefault(f["coin"], []).append(f)
        self.mismatch = {}
        for coin, fs in by_coin.items():
            fs.sort(key=lambda f: f["time"])
            ts, ss = [start], [float(fs[0]["startPosition"])]
            for f in fs:
                sz = float(f["sz"]) * (1 if f["side"] == "B" else -1)
                after = float(f["startPosition"]) + sz
                ts.append(int(f["time"]))
                ss.append(after)
            self.times[coin], self.sizes[coin] = ts, ss
            cur = current_positions.get(coin, {}).get("size", 0.0)
            scale = max([1.0, abs(cur)] + [abs(float(f["sz"])) for f in fs])  # 반올림 오차 허용폭
            if abs(ss[-1] - cur) > 1e-6 * scale:
                self.mismatch[coin] = (ss[-1], cur)
        for coin, p in current_positions.items():  # 기간 내 체결 없이 계속 들고 있던 코인
            if coin not in by_coin and _perp_coin(coin):
                self.times[coin], self.sizes[coin] = [start], [p["size"]]

    def at(self, t: int) -> dict:
        out = {}
        for coin, ts in self.times.items():
            i = bisect.bisect_right(ts, t) - 1
            if i >= 0 and self.sizes[coin][i] != 0:
                out[coin] = {"size": self.sizes[coin][i]}
        return out

    def coins_held(self, a: int, b: int) -> set:
        res = set()
        for coin, ts in self.times.items():
            i0 = max(0, bisect.bisect_right(ts, a) - 1)
            i1 = bisect.bisect_right(ts, b)
            if any(s != 0 for s in self.sizes[coin][i0:max(i1, i0 + 1)]):
                res.add(coin)
        return res


class Backtester:
    def __init__(self, cfg: dict, api, cache_dir: str | None = None, log=print):
        self.cfg, self.api, self.log = cfg, api, log
        self.cache = Cache(cache_dir)

    # ── 1. 후보군 ──
    def build_pool(self, rows: list, pool_size: int) -> list:
        """후보군은 '결과(수익·생존)'와 무관한 기준으로만 고른다.
        ※ '지금 계좌가 남아 있는 사람'만 고르면, 기간 중 파산한 사람이 빠져서
          '나중에 잘 된 사람'을 미리 아는 셈이 된다(생존 편향). 실험에서 이 편향이
          아무 실력 없는 세계에서도 +16%의 가짜 수익을 만들어 내는 것을 확인하고 제거함."""
        cfg = self.cfg
        ok = []
        for r in rows:
            m = r["perf"].get("month")
            if not m or m["vlm"] <= 0:
                continue
            capital = max(r["account_value"], r["account_value"] - m["pnl"])  # 이번 달 시작 무렵 규모 추정
            if capital < cfg["min_account_value"] * 0.5:
                continue
            if m["vlm"] / 30 / capital > cfg["max_daily_turnover"]:  # 초단타 봇
                continue
            r = dict(r)
            r["_capital"] = capital
            ok.append(r)
        by_vlm = sorted(ok, key=lambda r: r["perf"]["month"]["vlm"], reverse=True)
        by_cap = sorted(ok, key=lambda r: r["_capital"], reverse=True)
        pool, seen = [], set()
        for a, b in zip(by_vlm, by_cap):
            for r in (a, b):
                if r["address"] not in seen and len(pool) < pool_size:
                    seen.add(r["address"])
                    pool.append(r)
        return pool

    # ── 2. 매일 명단 ──
    def select_for_day(self, series: dict, S: int) -> list:
        cfg = self.cfg
        span = {"day": 1, "week": 7, "month": 30}.get(cfg.get("rank_window", "day"), 1) * DAY_MS
        cands = []
        for addr, s in series.items():
            pnl = s.pnl_between(S - span, S)
            av0 = s.account_value(S - span)
            av = s.account_value(S)
            if pnl is None or pnl <= 0 or av < cfg["min_account_value"]:
                continue
            roi = pnl / av0 if av0 > 0 else 0.0
            cands.append({"address": addr, "pnl": pnl, "roi": roi, "account_value": av})
        cands.sort(key=lambda c: c[cfg.get("rank_by", "pnl")], reverse=True)
        picked = cands[: int(cfg["top_k"])]
        for i, c in enumerate(picked, 1):
            c["rank"] = i
        return picked

    # ── 실행 ──
    def run(self, days: int = 7, pool_size: int = 300, end_ms: int | None = None) -> dict:
        cfg, api, log = self.cfg, self.api, self.log
        span_days = {"day": 1, "week": 7, "month": 30}.get(cfg.get("rank_window", "day"), 1)
        days = max(1, min(int(days), 29 - span_days))  # 손익 기록은 최근 30일치만 있음
        end_ms = end_ms or now_ms()
        # 마지막 '명단 교체 시각'까지 꽉 찬 하루 단위로 자른다
        start = last_kst_hour_boundary(end_ms, cfg["reselect_hour_kst"]) - days * DAY_MS
        end = start + days * DAY_MS
        day_starts = [start + d * DAY_MS for d in range(days)]
        log(f"[백테스트] 기간 {fmt_kst(start)} ~ {fmt_kst(end)} (KST), {days}일")

        rows = self.cache.get(f"lb:{end_ms // DAY_MS}", api.leaderboard)
        pool = self.build_pool(rows, pool_size)
        log(f"[백테스트] 순위표 {len(rows):,}명 중 후보 {len(pool)}명 손익 기록 조회…")
        series = {}
        for i, r in enumerate(pool, 1):
            a = r["address"]
            try:
                pf = self.cache.get(f"pf:{a}:{end_ms // DAY_MS}", lambda a=a: api.portfolio(a))
                series[a] = Series(pf, perp=cfg.get("rank_source", "perp") == "perp")
            except Exception as e:
                log(f"  손익 기록 실패 {a[:10]}: {e}")
            if i % 50 == 0:
                log(f"  {i}/{len(pool)}")

        selections = [self.select_for_day(series, S) for S in day_starts]
        first_day = {}
        for S, sel in zip(day_starts, selections):
            for c in sel:
                first_day.setdefault(c["address"], S)
        traders = sorted(first_day)
        if not traders:
            log("⚠️ 조건에 맞는 트레이더가 한 명도 없습니다. 기간·설정(min_account_value 등)이나 데이터를 확인하세요.")
        log(f"[백테스트] {days}일간 뽑힌 트레이더 {len(traders)}명 체결 기록 조회…")
        paths, coverage = {}, {}
        for i, a in enumerate(traders, 1):
            f0 = first_day[a]  # 처음 뽑힌 날부터만 받으면 충분
            try:
                cs = self.cache.get(f"cs:{a}:{end_ms // 3_600_000}",
                                    lambda a=a: api.clearinghouse_state(a))
                fills = self.cache.get(f"fills:{a}:{f0}:{end_ms // 3_600_000}",
                                       lambda a=a, f0=f0: api.user_fills_by_time(a, f0 - 1, None))
            except Exception as e:
                log(f"  체결 기록 실패 {a[:10]}: {e}")
                continue
            paths[a] = PositionPath(fills, cs["positions"], f0)
            truncated = len(fills) >= 9990 and fills and fills[0]["time"] > f0
            coverage[a] = fills[0]["time"] if truncated else f0
            if i % 25 == 0:
                log(f"  {i}/{len(traders)}")

        # 기록이 잘린 날의 트레이더는 그날 명단에서 제외
        usable, dropped = [], 0
        for S, sel in zip(day_starts, selections):
            keep = [c for c in sel if c["address"] in paths and coverage[c["address"]] <= S]
            dropped += len(sel) - len(keep)
            usable.append(keep)

        coins = {"BTC"}
        for S, sel in zip(day_starts, usable):
            for c in sel:
                coins |= paths[c["address"]].coins_held(S, S + DAY_MS)
        iv = int(cfg["interval_minutes"])
        iv_name = INTERVALS.get(iv, "15m")
        iv = {v: k for k, v in INTERVALS.items()}[iv_name]
        log(f"[백테스트] 코인 {len(coins)}종 {iv_name}봉 조회…")
        prices = {}
        for coin in sorted(coins):
            try:
                cs = self.cache.get(f"candle:{coin}:{iv_name}:{start}:{end}",
                                    lambda coin=coin: api.candles(coin, iv_name, start, end))
            except Exception as e:
                log(f"  {coin} 시세 실패: {e}")
                continue
            if cs:
                prices[coin] = ([c[0] for c in cs], [c[1] for c in cs], [c[4] for c in cs])

        iv_ms = iv * 60_000

        def price(coin: str, t: int):
            """t 시점에 알 수 있는 가격: 그 봉의 시가(봉이 끝났으면 종가). 미래 가격은 쓰지 않음."""
            p = prices.get(coin)
            if not p:
                return None
            i = bisect.bisect_right(p[0], t) - 1
            if i < 0:
                return p[1][0]
            return p[2][i] if t >= p[0][i] + iv_ms else p[1][i]

        # ── 3. 모의 매매 ──
        broker = PaperBroker(cfg["initial_capital"], cfg["taker_fee"], cfg["slippage_bps"])
        curve, trades = [], []
        n_ticks = days * DAY_MS // (iv * 60_000)
        last_mids = {}
        for k in range(n_ticks + 1):
            t = start + k * iv * 60_000
            d = min(days - 1, (t - start) // DAY_MS)
            sel = usable[d]
            weights = trader_weights(sel, cfg)
            states = {}
            for c in sel:
                a = c["address"]
                states[a] = {"account_value": series[a].account_value_mtm(t, paths[a], price, iv_ms),
                             "positions": paths[a].at(t)}
            need = set(broker.positions) | {coin for s in states.values() for coin in s["positions"]}
            mids = {}
            for coin in need:
                px = price(coin, t)
                if px:
                    mids[coin] = px
            last_mids.update(mids)
            eq = broker.equity(last_mids)
            if k < n_ticks and not broker.liquidated:
                target = target_notionals(states, weights, mids, eq, cfg)
                orders = plan_trades(broker.sizes(), target, mids, eq, cfg)
                for f in broker.execute(orders, mids, t):
                    trades.append(f)
                broker.check_liquidation(last_mids)
            curve.append((t, broker.equity(last_mids)))

        # ── 4. 비교 기준 ──
        btc = [(t, price("BTC", t)) for t, _ in curve]
        btc_ret = (btc[-1][1] / btc[0][1] - 1) if btc and btc[0][1] and btc[-1][1] else None
        daily = []
        for d, (S, sel) in enumerate(zip(day_starts, usable)):
            nxt = []
            for c in sel:
                p = series[c["address"]].pnl_between(S, S + DAY_MS)
                av = series[c["address"]].account_value(S)
                if p is not None and av > 0:
                    nxt.append(p / av)
            a = step_value(curve, S)
            b = step_value(curve, S + DAY_MS)
            daily.append({
                "day": fmt_kst(S), "n_followed": len(sel), "n_selected": len(selections[d]),
                "copy_return": b / a - 1 if a else 0.0,
                "traders_next_day_avg_roi": sum(nxt) / len(nxt) if nxt else None,
                "traders_next_day_win_rate": (sum(r > 0 for r in nxt) / len(nxt)) if nxt else None,
                "btc_return": ((price("BTC", S + DAY_MS) or 0) / (price("BTC", S) or 1) - 1)
                if price("BTC", S) else None,
            })

        # 순위가 다음 날에도 이어지는가(후보 전체 대상, 순위 상관)
        persistence = []
        for S in day_starts:
            pairs = []
            for s in series.values():
                p0, p1 = s.pnl_between(S - DAY_MS, S), s.pnl_between(S, S + DAY_MS)
                if p0 is not None and p1 is not None:
                    pairs.append((p0, p1))
            if len(pairs) > 10:
                persistence.append(_spearman(pairs))

        mism = sum(len(p.mismatch) for p in paths.values())
        result = {
            "start": start, "end": end, "days": days, "curve": curve, "trades": trades,
            "broker": broker, "daily": daily, "day_starts": day_starts, "btc_return": btc_ret,
            "selections": selections, "usable": usable, "pool_size": len(series),
            "n_traders": len(traders), "dropped_for_coverage": dropped,
            "coins": sorted(prices), "persistence": persistence, "position_mismatches": mism,
            "api_weight": getattr(api, "weight_used", 0),
        }
        return result


def _rank(xs: list) -> list:
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2.0
        i = j + 1
    return r


def _spearman(pairs: list) -> float:
    a = _rank([p[0] for p in pairs])
    b = _rank([p[1] for p in pairs])
    n = len(a)
    ma, mb = sum(a) / n, sum(b) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    va = sum((x - ma) ** 2 for x in a) ** 0.5
    vb = sum((y - mb) ** 2 for y in b) ** 0.5
    return cov / (va * vb) if va and vb else 0.0
