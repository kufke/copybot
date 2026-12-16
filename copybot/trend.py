"""우리만의 안전장치: 시장 추세 필터.

판정 방법(사용자와 정한 첫 조합: '비트코인 기준 + 4시간봉 이동평균')
  1) 코인마다: 지금 가격이 최근 4시간봉 20개(약 3.3일) 종가 평균보다
     0.5% 넘게 높으면 상승(+1), 0.5% 넘게 낮으면 하락(−1), 그 사이면 애매(0).
  2) 비트코인도 같은 방법으로 판정.
  3) 두 판정을 더해서: 합이 +1 이상이면 상승, −1 이하면 하락, 0이면 애매.
     예) 비트코인 하락(−1) + 그 코인 애매(0) → 하락 / 비트코인 상승(+1) + 코인 하락(−1) → 애매

따라 사는 금액 조절
  트레이더 거래 방향이 추세와 같으면 ×1.5, 애매하면 ×1, 반대면 ×0.5.
  기존 안전장치(전체 3배, 코인당 1배)는 그대로 적용.
"""

from __future__ import annotations


def ma_trend(closes: list, price: float, n: int = 20, band: float = 0.005) -> int:
    """이동평균 판정: +1 상승 / −1 하락 / 0 애매(또는 자료 부족)."""
    if not closes or len(closes) < n or not price:
        return 0
    ma = sum(closes[-n:]) / n
    if price > ma * (1 + band):
        return 1
    if price < ma * (1 - band):
        return -1
    return 0


def combine(btc: int, coin: int) -> int:
    s = btc + coin
    return 1 if s >= 1 else (-1 if s <= -1 else 0)


def multiplier(size: float, trend: int, cfg: dict) -> float:
    if trend == 0 or size == 0:
        return float(cfg.get("trend_mult_neutral", 1.0))
    agree = (size > 0) == (trend > 0)
    return float(cfg.get("trend_mult_agree", 1.5) if agree else cfg.get("trend_mult_against", 0.5))


def apply_trend(states: dict, trends: dict, cfg: dict) -> dict:
    """트레이더별 포지션 크기에 추세 배수를 곱한 사본을 만든다(원본은 그대로)."""
    out = {}
    for a, st in states.items():
        pos = {c: {"size": p["size"] * multiplier(p["size"], trends.get(c, 0), cfg)}
               for c, p in st.get("positions", {}).items()}
        out[a] = dict(st, positions=pos)
    return out


class TrendFilter:
    """거래소에서 4시간봉을 받아 추세를 판정. 봉은 trend_refresh_minutes 동안 재사용."""

    def __init__(self, source, cfg: dict):
        self.source, self.cfg = source, cfg
        self.cache = {}  # coin -> (받은 시각, 종가 목록)
        self.last = {}  # coin -> 마지막 판정(알림·기록용)

    def _closes(self, coin: str, now: int) -> list:
        hit = self.cache.get(coin)
        if hit and now - hit[0] < float(self.cfg.get("trend_refresh_minutes", 30)) * 60_000:
            return hit[1]
        try:
            closes = self.source.closes_4h(coin, now)
        except Exception:
            closes = hit[1] if hit else []
        self.cache[coin] = (now, closes)
        return closes

    def trends(self, coins: set, mids: dict, now: int) -> dict:
        n = int(self.cfg.get("trend_ma_len", 20))
        band = float(self.cfg.get("trend_band", 0.005))
        btc = self.source.btc_symbol
        tb = ma_trend(self._closes(btc, now), mids.get(btc), n, band)
        out = {}
        for c in coins:
            tc = tb if c == btc else ma_trend(self._closes(c, now), mids.get(c), n, band)
            out[c] = combine(tb, tc) if c != btc else tb
        out[btc] = tb
        self.last = dict(out)
        return out
