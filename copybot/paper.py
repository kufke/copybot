"""가상 매매 장부(모의 계좌).

실제 돈은 없고, 장부에만 기록합니다.
  - 현금(cash): 처음 넣은 가상 자금 + 확정된 손익 − 수수료
  - 포지션: 코인별 수량(+는 매수, −는 공매도)과 평균 진입가
  - 평가금액(equity): 현금 + 아직 확정 안 된 손익(평가손익)
"""

from __future__ import annotations


class PaperBroker:
    def __init__(self, cash: float, fee: float = 0.00045, slippage_bps: float = 3.0):
        self.cash = float(cash)
        self.fee = float(fee)
        self.slip = float(slippage_bps) / 1e4
        self.positions = {}  # coin -> {"size": float, "entry": float}
        self.fees_paid = 0.0
        self.realized = 0.0
        self.volume = 0.0
        self.n_trades = 0
        self.liquidated = False

    # ── 평가 ──
    def unrealized(self, mids: dict) -> float:
        u = 0.0
        for c, p in self.positions.items():
            px = mids.get(c, p["entry"])
            u += p["size"] * (px - p["entry"])
        return u

    def equity(self, mids: dict) -> float:
        return self.cash + self.unrealized(mids)

    def gross_exposure(self, mids: dict) -> float:
        return sum(abs(p["size"]) * mids.get(c, p["entry"]) for c, p in self.positions.items())

    def sizes(self) -> dict:
        return {c: p["size"] for c, p in self.positions.items()}

    # ── 매매 ──
    def trade(self, coin: str, qty: float, mid: float, t: int | None = None) -> dict | None:
        """qty만큼 사고(+) 판다(−). 시세보다 약간 불리한 가격(슬리피지)에 체결된다고 가정."""
        if qty == 0 or mid <= 0:
            return None
        side = 1 if qty > 0 else -1
        px = mid * (1 + side * self.slip)
        fee = abs(qty) * px * self.fee
        pos = self.positions.get(coin, {"size": 0.0, "entry": 0.0})
        size, entry = pos["size"], pos["entry"]
        realized = 0.0
        if size == 0 or (size > 0) == (qty > 0):
            new = size + qty  # 같은 방향으로 늘리기 → 평균 진입가 갱신
            entry = (size * entry + qty * px) / new
            size = new
        else:
            close = min(abs(qty), abs(size))  # 반대 방향 → 일부/전부 정리
            realized = close * (px - entry) * (1 if size > 0 else -1)
            rest = abs(qty) - close
            size = size + qty
            if abs(size) < 1e-12:
                size, entry = 0.0, 0.0
            elif rest > 1e-12:  # 방향 전환(매수→공매도 등)
                entry = px
        self.cash += realized - fee
        self.realized += realized
        self.fees_paid += fee
        self.volume += abs(qty) * px
        self.n_trades += 1
        if size == 0:
            self.positions.pop(coin, None)
        else:
            self.positions[coin] = {"size": size, "entry": entry}
        return {"t": t, "coin": coin, "qty": qty, "px": px, "fee": fee, "realized": realized}

    def execute(self, orders: dict, mids: dict, t: int | None = None) -> list:
        fills = []
        # 줄이는 주문부터 먼저(증거금 여유 확보)
        for coin, qty in sorted(orders.items(),
                                key=lambda kv: 0 if self._reduces(kv[0], kv[1]) else 1):
            f = self.trade(coin, qty, mids.get(coin, 0.0), t)
            if f:
                fills.append(f)
        return fills

    def _reduces(self, coin: str, qty: float) -> bool:
        s = self.positions.get(coin, {}).get("size", 0.0)
        return s != 0 and (s > 0) != (qty > 0)

    def check_liquidation(self, mids: dict, maintenance: float = 0.02) -> bool:
        """평가금액이 포지션 규모의 2% 아래로 떨어지면 강제 청산(전부 정리)."""
        gross = self.gross_exposure(mids)
        if gross > 0 and self.equity(mids) <= gross * maintenance:
            for c in list(self.positions):
                self.trade(c, -self.positions[c]["size"], mids.get(c, self.positions[c]["entry"]))
            self.liquidated = True
            return True
        return False

    # ── 저장/복원 ──
    def to_dict(self) -> dict:
        return {"cash": self.cash, "fee": self.fee, "slip": self.slip, "positions": self.positions,
                "fees_paid": self.fees_paid, "realized": self.realized, "volume": self.volume,
                "n_trades": self.n_trades, "liquidated": self.liquidated}

    @classmethod
    def from_dict(cls, d: dict) -> "PaperBroker":
        b = cls(d["cash"], d["fee"], 0.0)
        b.slip = d["slip"]
        b.positions = {c: dict(p) for c, p in d.get("positions", {}).items()}
        for k in ("fees_paid", "realized", "volume", "n_trades", "liquidated"):
            setattr(b, k, d.get(k, getattr(b, k)))
        return b
