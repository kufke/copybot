"""OKX 거래소 연동 (읽기 전용, API 키 불필요).

OKX는 '리드 트레이더'(다른 사람이 따라 해도 된다고 신청한 투자자)의 기록을 공개합니다.
  - 순위 목록(선물 약 150명, 1시간마다 갱신)
  - 날짜별 손익(하루 단위, 한국시간 새벽 1시 기준)
  - 지금 들고 있는 포지션(진입 시각·레버리지·크기)
  - 지난 거래 기록(언제 열고 언제 닫았는지)
실제 주문 기능은 없습니다(모의투자).
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .util import fnum

UA = "copybot/1.1 (paper-trading research)"


def cum_to_daily(cum: list) -> list:
    """누적 손익 [(시각, 누적손익, 누적손익률)] → 하루 손익 [(시각, 그날손익, 그날손익률)]. 첫날은 기준점이라 뺀다."""
    out = []
    for (t0, p0, r0), (t1, p1, r1) in zip(cum, cum[1:]):
        out.append((t1, p1 - p0, r1 - r0))
    return out


class _Pacer:
    """요청 간격을 일정하게 유지(초당 rate회 이하)."""

    def __init__(self, rate: float):
        self.gap = 1.0 / max(rate, 0.1)
        self.last = 0.0

    def wait(self) -> None:
        d = self.last + self.gap - time.monotonic()
        if d > 0:
            time.sleep(d)
        self.last = time.monotonic()


class OKXAPI:
    def __init__(self, base: str = "https://www.okx.com", req_per_sec: float = 2.0,
                 market_req_per_sec: float = 4.0, timeout: float = 20.0, retries: int = 5):
        self.base = base.rstrip("/")
        self.pace = _Pacer(req_per_sec)
        self.mpace = _Pacer(market_req_per_sec)
        self.timeout = timeout
        self.retries = retries
        self.n_requests = 0
        self._ins = None

    def _get(self, path: str, params: dict | None = None, market: bool = False):
        q = "?" + urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v not in (None, "")}) \
            if params else ""
        url = self.base + path + q
        last = None
        for attempt in range(self.retries + 1):
            (self.mpace if market else self.pace).wait()
            self.n_requests += 1
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    d = json.loads(r.read())
            except urllib.error.HTTPError as e:
                last = e
                time.sleep(2 * (attempt + 1) if e.code in (429, 500, 502, 503, 504) else 0)
                if e.code in (429, 500, 502, 503, 504):
                    continue
                raise
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                last = e
                time.sleep(2 * (attempt + 1))
                continue
            code = str(d.get("code", "0"))
            if code == "0":
                return d.get("data", [])
            if code in ("50011", "50061", "50013"):  # 요청이 너무 많음 / 서버 바쁨
                last = d
                time.sleep(2 * (attempt + 1))
                continue
            raise RuntimeError(f"OKX 오류 {code}: {d.get('msg')} ({path})")
        raise RuntimeError(f"OKX 요청 실패: {url} ({last})")

    # ── 리드 트레이더 ──
    def lead_traders(self, inst_type: str = "SWAP", sort: str = "pnl") -> list:
        out, page = [], 1
        while page <= 30:
            d = self._get("/api/v5/copytrading/public-lead-traders",
                          {"instType": inst_type, "sortType": sort, "limit": 20, "page": page})
            if not d:
                break
            ranks = d[0].get("ranks", [])
            for r in ranks:
                out.append({
                    "code": r["uniqueCode"], "name": r.get("nickName", ""),
                    "pnl_total": fnum(r.get("pnl")), "pnl_ratio_total": fnum(r.get("pnlRatio")),
                    "aum": fnum(r.get("aum")), "copiers": int(fnum(r.get("copyTraderNum"))),
                    "lead_days": int(fnum(r.get("leadDays"))), "win_ratio": fnum(r.get("winRatio")),
                    "tradfi": str(r.get("tradFiTrader")).lower() == "true",
                    "insts": r.get("traderInsts") or [], "data_ver": d[0].get("dataVer"),
                })
            if not ranks or page >= int(fnum(d[0].get("totalPage")) or 1):
                break
            page += 1
        return out

    def daily_pnl(self, code: str, inst_type: str = "SWAP", last_days: int = 2) -> list:
        """[(하루 시작 시각 ms, 그날 손익 USDT, 그날 손익률)] 오래된 순. last_days: 1=7일, 2=30일, 3=90일.
        ※ OKX가 주는 값은 '기간 첫날부터의 누적'이라서(첫날=0), 전날과의 차이로 하루 손익을 만든다.
          (실제 확인 2026-12-15: 7일 창과 30일 창의 같은 날 값이 일정한 차이만큼 어긋남)"""
        d = self._get("/api/v5/copytrading/public-pnl",
                      {"instType": inst_type, "uniqueCode": code, "lastDays": last_days})
        cum = sorted((int(x["beginTs"]), fnum(x.get("pnl")), fnum(x.get("pnlRatio"))) for x in d)
        return cum_to_daily(cum)

    def stats(self, code: str, inst_type: str = "SWAP", last_days: int = 1) -> dict:
        d = self._get("/api/v5/copytrading/public-stats",
                      {"instType": inst_type, "uniqueCode": code, "lastDays": last_days})
        if not d:
            return {}
        x = d[0]
        return {"invest": fnum(x.get("investAmt")), "avg_notional": fnum(x.get("avgSubPosNotional")),
                "win_ratio": fnum(x.get("winRatio"))}

    @staticmethod
    def _subpos(x: dict) -> dict:
        return {"id": x.get("subPosId"), "inst": x.get("instId"), "side": x.get("posSide"),
                "contracts": fnum(x.get("subPos")), "lever": fnum(x.get("lever")),
                "open_px": fnum(x.get("openAvgPx")), "close_px": fnum(x.get("closeAvgPx")),
                "margin": fnum(x.get("margin")), "mark_px": fnum(x.get("markPx")),
                "open_t": int(x["openTime"]) if x.get("openTime") else None,
                "close_t": int(x["closeTime"]) if x.get("closeTime") else None,
                "pnl": fnum(x.get("pnl"))}

    def current_subpositions(self, code: str, inst_type: str = "SWAP") -> list:
        out, after = [], None
        for _ in range(20):
            d = self._get("/api/v5/copytrading/public-current-subpositions",
                          {"instType": inst_type, "uniqueCode": code, "limit": 100, "after": after})
            out += [self._subpos(x) for x in d]
            if len(d) < 100:
                break
            after = d[-1].get("subPosId")
        return out

    def subpositions_history(self, code: str, since_ms: int, inst_type: str = "SWAP",
                             max_pages: int = 40) -> list:
        """지난 거래(닫힌 포지션). 최근 것부터 오므로, since_ms보다 충분히 옛날까지 넘긴다."""
        out, after = [], None
        for _ in range(max_pages):
            d = self._get("/api/v5/copytrading/public-subpositions-history",
                          {"instType": inst_type, "uniqueCode": code, "limit": 100, "after": after})
            rows = [self._subpos(x) for x in d]
            out += rows
            if len(d) < 100:
                break
            after = d[-1].get("subPosId")
            opens = [r["open_t"] for r in rows if r["open_t"]]
            if opens and max(opens) < since_ms:  # 이 페이지 전부가 기간 시작 전에 열린 것
                break
        return out

    # ── 시장 데이터 ──
    def instruments(self, inst_type: str = "SWAP") -> dict:
        if self._ins is None:
            d = self._get("/api/v5/public/instruments", {"instType": inst_type}, market=True)
            self._ins = {x["instId"]: {"ct_val": fnum(x.get("ctVal")), "ct_ccy": x.get("ctValCcy"),
                                       "settle": x.get("settleCcy"), "category": str(x.get("instCategory", "")),
                                       "state": x.get("state")} for x in d}
        return self._ins

    def tickers(self, inst_type: str = "SWAP") -> dict:
        d = self._get("/api/v5/market/tickers", {"instType": inst_type}, market=True)
        return {x["instId"]: fnum(x.get("last")) for x in d if fnum(x.get("last")) > 0}

    def recent_closes(self, inst_id: str, bar: str = "4H", limit: int = 40) -> list:
        """최근 '완성된' 봉의 종가(오래된 순)."""
        d = self._get("/api/v5/market/candles", {"instId": inst_id, "bar": bar, "limit": limit}, market=True)
        rows = sorted((int(c[0]), fnum(c[4]), str(c[8]) if len(c) > 8 else "1") for c in d)
        return [c for t, c, ok in rows if ok == "1"]

    def candles(self, inst_id: str, bar: str, start: int, end: int) -> list:
        """[(시각, 시가, 고가, 저가, 종가)] 오래된 순. history-candles는 최신부터 100개씩."""
        out, after = {}, end + 1
        for _ in range(400):
            d = self._get("/api/v5/market/history-candles",
                          {"instId": inst_id, "bar": bar, "limit": 100, "after": after}, market=True)
            if not d:
                break
            for c in d:
                t = int(c[0])
                if start <= t <= end:
                    out[t] = (t, fnum(c[1]), fnum(c[2]), fnum(c[3]), fnum(c[4]))
            oldest = min(int(c[0]) for c in d)
            if oldest <= start or oldest >= after:
                break
            after = oldest
        return [out[k] for k in sorted(out)]
