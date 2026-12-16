"""가상 시장 생성기 (테스트 전용).

진짜 하이퍼리퀴드와 '같은 모양'의 데이터를 만들어, 실제 거래소에 접속할 수 없을 때도
시스템 전체(순위 → 포지션 조회 → 따라 하기 → 장부 → 텔레그램)를 검증할 수 있게 한다.

두 가지 세계를 만들 수 있다.
  - "luck"  : 가격이 완전히 무작위. 누구도 실력이 없고, 수익 상위는 전부 '운'.
  - "skill" : 가격에 몇 시간씩 이어지는 추세가 숨어 있고, 일부 트레이더는 그걸 읽는 '실력'이 있음.
결과 수치는 이 가정에서 나온 것일 뿐 실제 시장 성과가 아니다.
"""

from __future__ import annotations

import bisect
import math
import random

import numpy as np

STEP_MS = 5 * 60_000
COINS = ["BTC", "ETH", "SOL", "HYPE", "XRP", "DOGE", "SUI", "AVAX", "LINK", "BNB",
         "ADA", "PEPE", "WIF", "ENA", "TAO", "FARTCOIN"]
START_PX = [100000, 3500, 180, 30, 2.5, 0.3, 3.5, 35, 20, 650, 0.8, 0.00001, 2.0, 0.6, 400, 1.2]


class Trader:
    __slots__ = ("addr", "kind", "coins", "eq0", "eq", "size", "entry", "fills_t", "fills",
                 "eq_path", "vlm_path", "bust", "lev", "hold", "next_dec", "skill", "spot", "vlm_cum")

    def __init__(self, addr, kind, coins, eq0):
        self.addr, self.kind, self.coins = addr, kind, coins
        self.eq0 = self.eq = eq0
        self.size = {c: 0.0 for c in coins}
        self.entry = {c: 0.0 for c in coins}
        self.fills_t, self.fills = [], []
        self.eq_path, self.vlm_path = [], []
        self.bust = False
        self.next_dec = {c: 0 for c in coins}
        self.spot = False


class SyntheticMarket:
    def __init__(self, scenario: str = "luck", days: int = 10, n_traders: int = 400,
                 seed: int = 7, end_ms: int | None = None):
        self.scenario = scenario
        self.rng = random.Random(seed)
        npr = np.random.default_rng(seed)
        self.n = days * 288 + 1
        hour = 3_600_000
        # 끝 시각을 한국시간 9시(=UTC 0시) 정각에 맞춘다
        self.end = end_ms or (1_765_756_800_000 + 2 * 86_400_000)  # 2025-12-17 00:00 UTC
        self.end -= self.end % hour
        self.start = self.end - (self.n - 1) * STEP_MS
        self.times = [self.start + i * STEP_MS for i in range(self.n)]
        self.coins = COINS
        nc = len(COINS)
        # 가격 경로
        btc = npr.normal(0, 0.0015, self.n)
        beta = np.array([1.0] + [1.0 + 0.4 * npr.random() for _ in range(nc - 1)])
        idio = npr.normal(0, 1, (nc, self.n)) * np.array([0.0] + [0.0025] * (nc - 1))[:, None]
        rets = beta[:, None] * btc[None, :] + idio
        self.drift = np.zeros((nc, self.n))
        if scenario == "skill":  # 몇 시간씩 이어지는 숨은 추세
            for ci in range(nc):
                i = 0
                while i < self.n:
                    L = int(npr.exponential(72)) + 12  # 평균 6시간
                    self.drift[ci, i:i + L] = npr.normal(0, 0.00017)
                    i += L
            rets = rets + self.drift
        rets[:, 0] = 0
        self.px = np.array(START_PX)[:, None] * np.exp(np.cumsum(rets, axis=1))
        self.cidx = {c: i for i, c in enumerate(COINS)}
        self._oid = 10_000_000
        self.traders = {}
        self._make_traders(n_traders, npr)
        self._simulate()

    # ── 트레이더 만들기 ──
    def _make_traders(self, n, npr):
        rng = self.rng
        mix = {"luck": [("gambler", .70), ("trend", 0.0), ("meanrev", .12), ("skilled", 0.0),
                        ("noise", .14), ("mm", .04)],
               "skill": [("gambler", .58), ("trend", .12), ("meanrev", .08), ("skilled", .06),
                         ("noise", .12), ("mm", .04)]}[self.scenario]
        kinds = []
        for k, p in mix:
            kinds += [k] * int(round(p * n))
        while len(kinds) < n:
            kinds.append("gambler")
        rng.shuffle(kinds)
        for i, kind in enumerate(kinds[:n]):
            addr = "0x" + "%040x" % rng.getrandbits(160)
            ncoin = 1 if kind in ("gambler", "mm") else rng.choice([1, 2, 3])
            coins = rng.sample(COINS[:10] if kind != "gambler" else COINS, ncoin)
            eq0 = float(np.exp(npr.normal(math.log(60_000), 1.3)))
            eq0 = min(max(eq0, 3_000), 5_000_000)
            t = Trader(addr, kind, coins, eq0)
            t.lev = {"gambler": rng.uniform(3, 20), "trend": rng.uniform(2, 6),
                     "meanrev": rng.uniform(2, 5), "skilled": rng.uniform(2, 5),
                     "noise": rng.uniform(1, 4), "mm": 0.3}[kind]
            t.hold = {"gambler": 72, "trend": 36, "meanrev": 24, "skilled": 18, "noise": 36, "mm": 1}[kind]
            t.skill = rng.uniform(0.6, 1.2) if kind == "skilled" else 0.0
            t.spot = rng.random() < 0.05
            self.traders[addr] = t

    def _target_lev(self, t: Trader, c: str, i: int) -> float:
        ci = self.cidx[c]
        rng = self.rng
        p = self.px[ci]
        if t.kind == "gambler":
            return rng.choice([-1, 1, 0]) * t.lev
        if t.kind == "noise":
            return rng.choice([-1, 1]) * t.lev * rng.random()
        if t.kind == "trend":
            a = p[max(0, i - 36):i + 1]
            return t.lev * (1 if p[i] > a.mean() else -1)
        if t.kind == "meanrev":
            a = p[max(0, i - 12):i + 1]
            return -t.lev * (1 if p[i] > a.mean() else -1)
        if t.kind == "skilled":
            fut = self.drift[ci, i:i + 24].sum()
            sig = fut / 0.004 * t.skill + rng.gauss(0, 1)
            return t.lev * max(-1, min(1, sig))
        return 0.0

    def _fill(self, t: Trader, c: str, i: int, dq: float, px_mid: float, k: int = 0,
              maker: bool = False):
        side = 1 if dq > 0 else -1
        px = px_mid if maker else px_mid * (1 + side * 0.0002)
        start = t.size[c]
        closed = 0.0
        if start != 0 and (start > 0) != (dq > 0):
            close = min(abs(dq), abs(start))
            closed = close * (px - t.entry[c]) * (1 if start > 0 else -1)
        new = start + dq
        if start == 0 or (start > 0) == (dq > 0):
            t.entry[c] = (start * t.entry[c] + dq * px) / new if new else 0.0
        elif abs(new) > 1e-12 and (new > 0) != (start > 0):
            t.entry[c] = px
        if abs(new) < 1e-12:
            new, t.entry[c] = 0.0, 0.0
        fee = 0.0 if maker else abs(dq) * px * 0.00045
        # 평가손익은 매 스텝 시세로 이미 반영되므로, 체결 시엔 수수료와 호가 차이만 빠진다
        t.eq -= fee + abs(dq) * abs(px - px_mid)
        t.size[c] = new
        self._oid += 1
        tm = self.times[i] + 1000 * (k + 1)
        t.fills_t.append(tm)
        t.fills.append((tm, c, "B" if dq > 0 else "A", px, abs(dq), start, closed, fee, self._oid))
        return abs(dq) * px

    def _simulate(self):
        for t in self.traders.values():
            last_px = {c: self.px[self.cidx[c], 0] for c in t.coins}
            for i in range(self.n):
                vlm = 0.0
                # 평가손익 반영
                for c in t.coins:
                    p = self.px[self.cidx[c], i]
                    t.eq += t.size[c] * (p - last_px[c])
                    last_px[c] = p
                if not t.bust and t.eq < 0.05 * t.eq0:  # 파산 → 전부 정리 후 은퇴
                    for c in t.coins:
                        if t.size[c]:
                            vlm += self._fill(t, c, i, -t.size[c], last_px[c])
                    t.bust = True
                if not t.bust:
                    for c in t.coins:
                        p = last_px[c]
                        if t.kind == "mm":  # 초단타: 매 5분 여러 번 사고팔기
                            for k in range(2):
                                q = (self.rng.random() - 0.5) * 1.0 * t.eq / p
                                q = q - t.size[c] * 0.5
                                vlm += self._fill(t, c, i, q, p, k, maker=True)
                            continue
                        if i >= t.next_dec[c]:
                            lev = self._target_lev(t, c, i) / len(t.coins)
                            tgt = lev * max(t.eq, 0) / p
                            dq = tgt - t.size[c]
                            if abs(dq * p) > 0.02 * t.eq:
                                vlm += self._fill(t, c, i, dq, p)
                            t.next_dec[c] = i + max(1, int(self.rng.expovariate(1 / t.hold)))
                    if t.spot and i % 50 == 0:  # 현물 거래(따라 하기 대상 아님) 조금
                        self._oid += 1
                        tm = self.times[i] + 5000  # 체결 시각 순서 유지
                        t.fills_t.append(tm)
                        t.fills.append((tm, "@107", "B", 1.0, 10.0, 0.0, 0.0, 0.0, self._oid))
                t.eq_path.append(t.eq)
                t.vlm_path.append(vlm)
            t.vlm_cum = np.cumsum(t.vlm_path)

    # ── 시점별 조회 ──
    def idx(self, now: int) -> int:
        return max(0, min(self.n - 1, (now - self.start) // STEP_MS))

    def mids(self, now: int) -> dict:
        i = self.idx(now)
        d = {c: f"{self.px[ci, i]:.6g}" for c, ci in self.cidx.items()}
        d["@107"] = "1.0"
        d["PURR/USDC"] = "0.2"
        return d

    def positions_at(self, t: Trader, now: int) -> dict:
        j = bisect.bisect_right(t.fills_t, now)
        size = {}
        for f in t.fills[:j]:
            c = f[1]
            if c.startswith("@"):
                continue
            size[c] = f[5] + (f[4] if f[2] == "B" else -f[4])
        return {c: s for c, s in size.items() if abs(s) > 1e-12}

    def clearinghouse(self, addr: str, now: int) -> dict:
        t = self.traders.get(addr)
        if t is None:
            return {"marginSummary": {"accountValue": "0.0"}, "assetPositions": [], "time": now}
        i = self.idx(now)
        av = t.eq_path[i]
        aps, ntl = [], 0.0
        for c, s in self.positions_at(t, now).items():
            p = self.px[self.cidx[c], i]
            ntl += abs(s) * p
            aps.append({"type": "oneWay", "position": {
                "coin": c, "szi": f"{s:.8g}", "entryPx": f"{p:.6g}", "positionValue": f"{abs(s) * p:.2f}",
                "unrealizedPnl": "0.0", "returnOnEquity": "0.0",
                "leverage": {"type": "cross", "value": 20}, "liquidationPx": None,
                "marginUsed": f"{abs(s) * p / 20:.2f}", "maxLeverage": 50,
                "cumFunding": {"allTime": "0.0", "sinceOpen": "0.0", "sinceChange": "0.0"}}})
        ms = {"accountValue": f"{av:.2f}", "totalNtlPos": f"{ntl:.2f}", "totalRawUsd": f"{av:.2f}",
              "totalMarginUsed": f"{ntl / 20:.2f}"}
        return {"marginSummary": ms, "crossMarginSummary": ms, "crossMaintenanceMarginUsed": "0.0",
                "withdrawable": f"{av:.2f}", "assetPositions": aps, "time": now}

    def _fill_json(self, f, addr):
        tm, c, side, px, sz, start, closed, fee, oid = f
        if start == 0:
            d = "Open Long" if side == "B" else "Open Short"
        elif (start > 0) == (side == "B"):
            d = "Open Long" if start > 0 else "Open Short"
        else:
            d = "Close Long" if start > 0 else "Close Short"
            if sz > abs(start) + 1e-12:
                d = "Long > Short" if start > 0 else "Short > Long"
        return {"coin": c, "px": f"{px:.6g}", "sz": f"{sz:.8g}", "side": side, "time": tm,
                "startPosition": f"{start:.8g}", "dir": d, "closedPnl": f"{closed:.4f}",
                "hash": "0x" + "%064x" % (oid * 7919), "oid": oid, "crossed": True,
                "fee": f"{fee:.6f}", "tid": oid * 3, "feeToken": "USDC"}

    def fills_by_time(self, addr: str, start: int, end: int | None, now: int, limit: int = 2000) -> list:
        t = self.traders.get(addr)
        if t is None:
            return []
        j_now = bisect.bisect_right(t.fills_t, now)
        lo_avail = max(0, j_now - 10000)  # 최근 10,000건만 제공(실제와 같음)
        end = min(end if end is not None else now, now)
        a = max(lo_avail, bisect.bisect_left(t.fills_t, start))
        b = bisect.bisect_right(t.fills_t, end)
        return [self._fill_json(f, addr) for f in t.fills[a:min(b, a + limit)]]

    def portfolio(self, addr: str, now: int) -> list:
        t = self.traders.get(addr)
        if t is None:
            return []
        i = self.idx(now)
        out = []
        for name, span, every in (("day", 288, 3), ("week", 2016, 12), ("month", 8640, 48),
                                  ("allTime", 10 ** 9, 288)):
            i0 = max(0, i - span)
            idxs = list(range(i, i0 - 1, -every))[::-1]
            if idxs[0] != i0:
                idxs = [i0] + idxs
            base = t.eq_path[i0]
            out.append([name, {
                "accountValueHistory": [[self.times[k], f"{t.eq_path[k]:.2f}"] for k in idxs],
                "pnlHistory": [[self.times[k], f"{t.eq_path[k] - base:.2f}"] for k in idxs],
                "vlm": f"{t.vlm_cum[i] - (t.vlm_cum[i0] if i0 > 0 else 0):.2f}"}])
        out += [["perp" + n[0].upper() + n[1:], d] for n, d in out]
        return out

    def leaderboard(self, now: int) -> dict:
        i = self.idx(now)
        rows = []
        for t in self.traders.values():
            perf = []
            for name, span in (("day", 288), ("week", 2016), ("month", 8640), ("allTime", 10 ** 9)):
                i0 = max(0, i - span)
                pnl = t.eq_path[i] - t.eq_path[i0]
                base = t.eq_path[i0]
                vlm = t.vlm_cum[i] - (t.vlm_cum[i0] if i0 > 0 else 0)
                perf.append([name, {"pnl": f"{pnl:.2f}", "roi": f"{pnl / base if base else 0:.6f}",
                                    "vlm": f"{vlm:.2f}"}])
            rows.append({"ethAddress": t.addr, "accountValue": f"{t.eq_path[i]:.2f}",
                         "windowPerformances": perf, "prize": 0, "displayName": None})
        return {"leaderboardRows": rows}

    def candles(self, coin: str, interval: str, start: int, end: int, now: int) -> list:
        if coin not in self.cidx:
            return []
        mins = {"5m": 5, "15m": 15, "30m": 30, "1h": 60}[interval]
        k = mins // 5
        ci = self.cidx[coin]
        out = []
        ms = mins * 60_000
        t = start - start % ms
        if t < start:
            t += ms
        while t <= min(end, now):
            i = (t - self.start) // STEP_MS
            if 0 <= i < self.n:
                seg = self.px[ci, i:min(self.n, i + k + 1)]
                out.append({"t": t, "T": t + ms - 1, "s": coin, "i": interval,
                            "o": f"{seg[0]:.6g}", "c": f"{seg[-1]:.6g}", "h": f"{seg.max():.6g}",
                            "l": f"{seg.min():.6g}", "v": "1000.0", "n": 10})
            t += ms
        return out[-5000:]
