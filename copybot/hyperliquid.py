"""하이퍼리퀴드(Hyperliquid) 거래소 연동.

하이퍼리퀴드는 모든 거래 기록이 공개된 코인 선물 거래소라서,
API 키 없이도 '수익 순위', '각 트레이더의 현재 포지션', '체결 기록', '시세'를 볼 수 있습니다.
여기서는 '읽기'만 합니다. 실제 주문은 넣지 않습니다(모의투자).
"""

from __future__ import annotations

import gzip
import json
import time
import urllib.error
import urllib.request

from .util import fnum

UA = "copybot/1.0 (paper-trading research)"


class RateLimiter:
    """1분당 요청 '무게' 한도를 넘지 않게 천천히 보낸다."""

    def __init__(self, weight_per_min: float):
        self.capacity = max(1.0, float(weight_per_min))
        self.tokens = self.capacity
        self.rate = self.capacity / 60.0
        self.t = time.monotonic()

    def take(self, w: float) -> None:
        while True:
            now = time.monotonic()
            self.tokens = min(self.capacity, self.tokens + (now - self.t) * self.rate)
            self.t = now
            if self.tokens >= w:
                self.tokens -= w
                return
            time.sleep(min(5.0, (w - self.tokens) / self.rate))


class HyperliquidAPI:
    def __init__(self, api_url: str, leaderboard_url: str, weight_per_min: float = 1000,
                 timeout: float = 60.0, retries: int = 4):
        self.api_url = api_url.rstrip("/")
        self.leaderboard_url = leaderboard_url
        self.limiter = RateLimiter(weight_per_min)
        self.timeout = timeout
        self.retries = retries
        self.weight_used = 0.0

    # ── 저수준 통신 ──
    def _request(self, url: str, body: dict | None = None):
        data = json.dumps(body).encode() if body is not None else None
        headers = {"User-Agent": UA, "Accept-Encoding": "gzip"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        last = None
        for attempt in range(self.retries + 1):
            try:
                req = urllib.request.Request(url, data=data, headers=headers,
                                             method="POST" if data is not None else "GET")
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    raw = r.read()
                    if r.headers.get("Content-Encoding") == "gzip":
                        raw = gzip.decompress(raw)
                    return json.loads(raw)
            except urllib.error.HTTPError as e:
                last = e
                if e.code == 429:  # 너무 자주 요청함 → 쉬었다가 다시
                    time.sleep(10 * (attempt + 1))
                    continue
                if 500 <= e.code < 600:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                last = e
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"요청 실패: {url} ({last})")

    def info(self, body: dict, weight: float = 20.0):
        self.limiter.take(weight)
        self.weight_used += weight
        return self._request(self.api_url + "/info", body)

    # ── 공개 데이터 ──
    def leaderboard(self) -> list:
        """전체 트레이더 순위표(약 4~5만 명, 수십 MB)."""
        data = self._request(self.leaderboard_url)
        rows = data.get("leaderboardRows", data) if isinstance(data, dict) else data
        out = []
        for r in rows:
            perf = {}
            for item in r.get("windowPerformances", []):
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    name, p = item
                    perf[name] = {k: fnum(p.get(k)) for k in ("pnl", "roi", "vlm")}
            out.append({
                "address": r.get("ethAddress", "").lower(),
                "account_value": fnum(r.get("accountValue")),
                "display_name": r.get("displayName"),
                "perf": perf,
            })
        return out

    def all_mids(self) -> dict:
        d = self.info({"type": "allMids"}, weight=2)
        return {k: fnum(v) for k, v in d.items()}

    def meta(self) -> list:
        d = self.info({"type": "meta"}, weight=20)
        return [u["name"] for u in d.get("universe", []) if not u.get("isDelisted")]

    def clearinghouse_state(self, user: str) -> dict:
        """트레이더의 현재 계좌 가치와 열린 포지션."""
        d = self.info({"type": "clearinghouseState", "user": user}, weight=2)
        positions = {}
        for ap in d.get("assetPositions", []):
            p = ap.get("position", ap)
            szi = fnum(p.get("szi"))
            if szi != 0:
                positions[p["coin"]] = {
                    "size": szi,
                    "entry": fnum(p.get("entryPx")),
                    "value": fnum(p.get("positionValue")),
                    "upnl": fnum(p.get("unrealizedPnl")),
                    "leverage": fnum((p.get("leverage") or {}).get("value")),
                }
        ms = d.get("marginSummary", {})
        return {"account_value": fnum(ms.get("accountValue")), "positions": positions,
                "time": d.get("time")}

    def portfolio(self, user: str) -> dict:
        """기간별(day/week/month/allTime) 계좌가치·손익 변화 기록."""
        d = self.info({"type": "portfolio", "user": user}, weight=20)
        out = {}
        for item in d:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                name, p = item
                out[name] = {
                    "account_value": [(int(t), fnum(v)) for t, v in p.get("accountValueHistory", [])],
                    "pnl": [(int(t), fnum(v)) for t, v in p.get("pnlHistory", [])],
                    "vlm": fnum(p.get("vlm")),
                }
        return out

    def user_fills_by_time(self, user: str, start_ms: int, end_ms: int | None = None,
                           max_pages: int = 25, aggregate: bool = False) -> list:
        """체결 기록(시간순). 한 번에 최대 2000건 → 여러 번 나눠 받는다.
        하이퍼리퀴드는 최근 10,000건까지만 보여준다."""
        fills, seen, cur = [], set(), int(start_ms)
        for _ in range(max_pages):
            body = {"type": "userFillsByTime", "user": user, "startTime": cur,
                    "aggregateByTime": aggregate}
            if end_ms is not None:
                body["endTime"] = int(end_ms)
            page = self.info(body, weight=20)
            self.limiter.take(len(page) / 20.0)
            if not page:
                break
            page.sort(key=lambda f: f["time"])
            new = 0
            for f in page:
                key = (f.get("tid"), f.get("oid"), f["time"], f.get("coin"), f.get("sz"))
                if key in seen:
                    continue
                seen.add(key)
                fills.append(f)
                new += 1
            last_t = page[-1]["time"]
            if len(page) < 500 or new == 0 or (end_ms is not None and last_t >= end_ms):
                break
            cur = last_t  # 같은 시각 체결이 잘리지 않도록 같은 시각부터 다시(중복은 위에서 제거)
        fills.sort(key=lambda f: f["time"])
        return fills

    def candles(self, coin: str, interval: str, start_ms: int, end_ms: int) -> list:
        """봉 차트(시가·고가·저가·종가). 최근 5000개까지만 제공."""
        out, cur = [], int(start_ms)
        while cur < end_ms:
            page = self.info({"type": "candleSnapshot", "req": {
                "coin": coin, "interval": interval, "startTime": cur, "endTime": int(end_ms)}},
                weight=20)
            self.limiter.take(len(page) / 60.0)
            if not page:
                break
            for c in page:
                out.append((int(c["t"]), fnum(c["o"]), fnum(c["h"]), fnum(c["l"]), fnum(c["c"])))
            nxt = int(page[-1]["t"]) + 1
            if nxt <= cur:
                break
            cur = nxt
        dedup = {c[0]: c for c in out}
        return [dedup[k] for k in sorted(dedup)]
