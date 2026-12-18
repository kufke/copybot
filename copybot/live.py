"""실시간 모의투자 실행기.

한 번 실행(run_once)할 때마다:
  1) 텔레그램 명령어 확인
  2) (하루 한 번) 당일 수익 상위 트레이더 명단 새로 뽑기
  3) 그 트레이더들의 현재 포지션 조회
  4) 합쳐서 목표 포지션 계산 → 가상 계좌에서 매매
  5) 결과 저장 + 텔레그램 알림
"""

from __future__ import annotations

import os
import time
import traceback

from .hyperliquid import HyperliquidAPI
from .paper import PaperBroker
from .selection import trader_weights
from .sources import HyperliquidSource, make_source
from .strategy import plan_trades, target_notionals
from .telegram import TelegramBot
from .util import (DAY_MS, HOUR_MS, append_csv, atomic_write_json, fmt_kst,
                   last_kst_hour_boundary, now_ms, pct, read_json, usd)


def _chat_from(path: str | None) -> str:
    """다른 봇 기록(예: OKX 계좌의 data/telegram_state.json)에 저장된 chat_id를 빌려 쓴다."""
    if not path:
        return ""
    return str((read_json(path) or {}).get("chat_id", ""))


class LiveRunner:
    def __init__(self, cfg: dict, api: HyperliquidAPI | None = None, bot: TelegramBot | None = None,
                 clock=None, source=None):
        self.cfg = cfg
        self.dir = cfg["data_dir"]
        if source is not None:
            self.source = source
        elif api is not None:  # 하이퍼리퀴드 API를 직접 넘긴 경우(테스트 등)
            self.source = HyperliquidSource(api, cfg)
        else:
            self.source = make_source(cfg)
        self.api = getattr(self.source, "api", None)
        self.state_path = os.path.join(self.dir, "live_state.json")
        st = read_json(self.state_path)
        self.state = st or self._new_state()
        if hasattr(self.source, "restore_seen"):
            self.source.restore_seen(self.state.get("seen_items", {}))
        self.bot = bot or TelegramBot(cfg["telegram_token"],
                                      cfg["telegram_chat_id"] or self.state.get("chat_id", "")
                                      or _chat_from(cfg.get("telegram_chat_from")),
                                      cfg["telegram_api_url"],
                                      os.path.join(self.dir, "telegram_outbox.txt"),
                                      prefix=cfg.get("telegram_prefix", ""),
                                      listen=cfg.get("telegram_commands", True))
        self.bot.offset = max(self.bot.offset, self.state.get("tg_offset", 0))
        self.clock = clock or now_ms
        if clock is not None and hasattr(self.source, "clock"):
            self.source.clock = clock
        self.broker = PaperBroker.from_dict(self.state["broker"])
        self.trend = None
        self.broker_f = None  # 추세 필터 적용 계좌(비교용)
        if cfg.get("trend_shadow"):
            from .trend import TrendFilter
            self.trend = TrendFilter(self.source, cfg)
            bf = self.state.get("broker_filter")
            self.broker_f = PaperBroker.from_dict(bf) if bf else PaperBroker(
                cfg["initial_capital"], cfg["taker_fee"], cfg["slippage_bps"])
            self.state.setdefault("curve_filter", [])
            self.state.setdefault("filter_started", None)
        self.last_mids = self.state.get("last_mids", {})

    def _new_state(self) -> dict:
        b = PaperBroker(self.cfg["initial_capital"], self.cfg["taker_fee"], self.cfg["slippage_bps"])
        return {"broker": b.to_dict(), "started": None, "picked": [], "picked_at": None,
                "next_reselect": 0, "paused": False, "last_run": None, "last_notify": 0,
                "curve": [], "selections": [], "chat_id": "", "tg_offset": 0, "errors": 0}

    # ── 저장 ──
    def save(self) -> None:
        self.state["broker"] = self.broker.to_dict()
        if self.broker_f is not None:
            self.state["broker_filter"] = self.broker_f.to_dict()
        self.state["chat_id"] = self.bot.chat_id
        self.state["tg_offset"] = self.bot.offset
        self.state["last_mids"] = self.last_mids
        atomic_write_json(self.state_path, self.state)

    # ── 텔레그램 명령어 ──
    def handle(self, cmd: str, args: list) -> str:
        if cmd == "/status":
            return self.status_text()
        if cmd == "/positions":
            return self.positions_text()
        if cmd == "/traders":
            return self.traders_text()
        if cmd == "/report":
            return self.report_text()
        if cmd == "/pause":
            self.state["paused"] = True
            return "⏸ 매매를 멈췄습니다(평가는 계속). /resume 으로 재개"
        if cmd == "/resume":
            self.state["paused"] = False
            return "▶️ 매매를 다시 시작합니다."
        return "모르는 명령어예요. /help 를 보내보세요."

    def equity(self) -> float:
        return self.broker.equity(self.last_mids)

    def status_text(self) -> str:
        eq = self.equity()
        init = self.cfg["initial_capital"]
        gross = self.broker.gross_exposure(self.last_mids)
        started = self.state.get("started")
        return (f"📊 모의투자 현황 ({fmt_kst(self.clock())})\n"
                f"평가금액: {usd(eq)} (시작 {usd(init)})\n"
                f"수익률: {pct(eq / init - 1)}\n"
                f"레버리지: {gross / eq if eq > 0 else 0:.2f}배, 포지션 {len(self.broker.positions)}개\n"
                f"누적 수수료: {usd(self.broker.fees_paid)} / 매매 {self.broker.n_trades}회\n"
                f"시작: {fmt_kst(started) if started else '-'}"
                + (f"\n🛡 추세 필터 계좌: {usd(self.broker_f.equity(self.last_mids))} "
                   f"({pct(self.broker_f.equity(self.last_mids) / init - 1)})" if self.broker_f is not None else "")
                + ("\n⏸ 일시정지 중" if self.state.get("paused") else ""))

    def positions_text(self) -> str:
        if not self.broker.positions:
            return "들고 있는 포지션이 없습니다."
        eq = self.equity() or 1
        lines = ["📌 보유 포지션 (금액 큰 순)"]
        rows = []
        for c, p in self.broker.positions.items():
            px = self.last_mids.get(c, p["entry"])
            rows.append((abs(p["size"] * px), c, p, px))
        for val, c, p, px in sorted(rows, reverse=True)[:20]:
            side = "매수" if p["size"] > 0 else "공매도"
            upnl = p["size"] * (px - p["entry"])
            lines.append(f"{c} {side} {usd(val)} ({val / eq * 100:.0f}%) 평가손익 {usd(upnl, True)}")
        return "\n".join(lines)

    def traders_text(self) -> str:
        pk = self.state.get("picked") or []
        if not pk:
            return "아직 명단이 없습니다."
        lines = [f"👥 따라 하는 트레이더 {len(pk)}명 (선정 {fmt_kst(self.state['picked_at'])})"]
        for c in pk[:40]:
            lines.append(f"{c['rank']:>2}. {self._label(c)} 당일수익 {usd(c['pnl'])} "
                         f"(수익률 {pct(c['roi'])}, 계좌 {usd(c['account_value'])})")
        return "\n".join(lines)

    @staticmethod
    def _label(c: dict) -> str:
        if c.get("name"):
            return c["name"][:16]
        a = c["address"]
        return f"{a[:6]}…{a[-4:]}"

    def _detect_moves(self, picked: list, states: dict) -> list:
        """따라 하는 사람들의 '새 거래'(새로 연 포지션)와 '정리'(닫은 포지션)를 찾는다.
        OKX처럼 거래 하나하나가 보이는 거래소에서만 동작. 처음 보는 사람은 기록만 한다."""
        seen = self.state.setdefault("seen_items", {})
        names = {c["address"]: self._label(c) for c in picked}
        events = []
        for code, st in states.items():
            items = st.get("items")
            if items is None:
                continue
            prev = seen.get(code)
            if prev is not None:
                for k, v in items.items():
                    if k not in prev:
                        events.append(("open", names.get(code, code), v))
                for k, v in prev.items():
                    if k not in items:
                        events.append(("close", names.get(code, code), v))
            seen[code] = items
        for code in list(seen):
            if code not in names:
                seen.pop(code)
        return events

    @staticmethod
    def moves_text(moves: list, top: int = 10) -> str:
        """감지한 거래를 사람·코인·방향별로 묶어 금액 큰 순으로 보여 준다(작은 거래가 많아도 한눈에)."""
        groups = {}
        for kind, who, v in moves:
            k = (who, v["inst"].replace("-USDT-SWAP", ""), v["side"], kind)
            g = groups.setdefault(k, {"n": 0, "notional": 0.0, "lev": 0.0})
            g["n"] += 1
            g["notional"] += v["notional"]
            g["lev"] = max(g["lev"], v["lever"])
        rows = sorted(groups.items(), key=lambda kv: -kv[1]["notional"])
        lines = []
        for (who, coin, side, kind), g in rows[:top]:
            sd = "롱(상승)" if side == "long" else "숏(하락)"
            verb = "진입" if kind == "open" else "정리"
            cnt = f" {g['n']}건" if g["n"] > 1 else ""
            lines.append(f"• {who}: {coin} {sd} 최대 {g['lev']:g}배 {usd(g['notional'])} {verb}{cnt}")
        more = f"\n외 {len(rows) - top}묶음" if len(rows) > top else ""
        return f"👀 상위 투자자 거래 감지 {len(moves)}건\n" + "\n".join(lines) + more

    def report_text(self) -> str:
        from .metrics import summarize
        curve = [tuple(x) for x in self.state.get("curve", [])]
        if len(curve) < 2:
            return "아직 기록이 부족합니다."
        s = summarize(curve, self.cfg["initial_capital"], self.broker)
        return (f"📝 모의투자 결과 ({s['days']:.1f}일)\n"
                f"수익률 {pct(s['return'])} / 최대낙폭 {pct(s['max_drawdown'])}\n"
                f"수수료 {usd(s['fees'])}, 매매 {s['n_trades']}회, "
                f"하루 회전율 {s['turnover_per_day']:.1f}배\n"
                f"명단 교체 {len(self.state.get('selections', []))}회")

    # ── 핵심 1회 실행 ──
    def run_once(self) -> dict:
        t = self.clock()
        cfg = self.cfg
        if self.state.get("started") is None:
            self.state["started"] = t
        self.bot.poll_commands(self.handle)
        info = {"t": t, "trades": [], "reselected": False}

        # 1) 명단 교체(하루 한 번 또는 N분마다)
        if not self.state.get("picked") or t >= self.state.get("next_reselect", 0):
            old = {c["address"]: c for c in self.state.get("picked") or []}
            picked = self.source.select(t)
            since = self.state.setdefault("follow_since", {})
            for c in picked:  # 새로 들어온 사람은 지금부터 '따라 하기' 시작
                since.setdefault(c["address"], t)
            for a in list(since):
                if a not in {c["address"] for c in picked}:
                    since.pop(a)
            prev_eq = self.equity() if self.last_mids else cfg["initial_capital"]
            self.state["selections"].append({"t": t, "n": len(picked), "equity": prev_eq,
                                             "addresses": [c["address"] for c in picked]})
            self.state["selections"] = self.state["selections"][-60:]
            self.state["picked"] = picked
            self.state["picked_at"] = t
            every = float(cfg.get("reselect_every_hours", 24))
            if every >= 24:
                self.state["next_reselect"] = last_kst_hour_boundary(t, cfg["reselect_hour_kst"]) + DAY_MS
            else:  # 다음 정각 단위(예: 30분마다 → :00, :30)
                step = max(60_000, int(every * HOUR_MS))
                self.state["next_reselect"] = (t // step + 1) * step
            info["reselected"] = True
            new = [c for c in picked if c["address"] not in old]
            gone = [c for a, c in old.items() if a not in {x["address"] for x in picked}]
            info["list_in"], info["list_out"] = len(new), len(gone)
            top3 = ", ".join(f"{self._label(c)}({usd(c['pnl'], True)})" for c in picked[:3])
            msg = f"🔄 {self.source.name} {cfg.get('rank_label', '금일 수익 상위')} {len(picked)}명 갱신\n상위 3: {top3}"
            if old:
                msg += (f"\n새로 들어옴 {len(new)}명" + (": " + ", ".join(self._label(c) for c in new[:5]) if new else "")
                        + f" / 빠짐 {len(gone)}명" + (": " + ", ".join(self._label(c) for c in gone[:5]) if gone else ""))
            msg += f"\n평가금액 {usd(prev_eq)} · 다음 갱신 {fmt_kst(self.state['next_reselect'])}"
            if not old or new or gone or every >= 24:
                self.bot.send(msg)

        # 2) 트레이더 포지션 조회
        picked = self.state["picked"]
        if hasattr(self.source, "invest"):  # 다시 켰을 때도 각 트레이더 계좌 크기를 기억(저장된 명단에서 복원)
            for c in picked:
                self.source.invest.setdefault(c["address"], c.get("account_value", 0.0))
        weights = trader_weights(picked, cfg)
        states, failed = {}, 0
        for c in picked:
            try:
                states[c["address"]] = self.source.trader_state(c["address"])
            except Exception:  # 한 명 실패해도 나머지는 진행
                failed += 1
        mids = self.source.mids()
        if cfg.get("copy_mode", "mirror") == "new_only":
            since = self.state.get("follow_since", {})
            for a, st in states.items():
                if st.get("items") is None:
                    continue
                pos = {}
                for it in st["items"].values():
                    if (it.get("open_t") or 0) >= since.get(a, 0):
                        pos[it["inst"]] = pos.get(it["inst"], 0.0) + it.get("size", 0.0)
                st["positions"] = {k: {"size": v} for k, v in pos.items() if abs(v) > 0}
        moves = self._detect_moves(picked, states)
        info["moves"] = moves
        if moves and cfg.get("notify_trader_moves", True):
            self.bot.send(self.moves_text(moves))

        # 3) 목표 포지션 → 가상 매매
        eq = self.broker.equity(mids)
        if not self.state.get("paused") and not self.broker.liquidated:
            target = target_notionals(states, weights, mids, eq, cfg)
            orders = plan_trades(self.broker.sizes(), target, mids, eq, cfg)
            fills = self.broker.execute(orders, mids, t)
            info["trades"] = fills
            for f in fills:
                append_csv(os.path.join(self.dir, "trades.csv"),
                           ["time_kst", "coin", "qty", "price", "fee", "realized"],
                           [fmt_kst(t, True), f["coin"], f"{f['qty']:.6g}", f"{f['px']:.6g}",
                            f"{f['fee']:.4f}", f"{f['realized']:.4f}"])
            if self.broker.check_liquidation(mids):
                self.bot.send("🚨 가상 계좌가 강제 청산되었습니다.")

        # 3-2) 우리만의 안전장치: 추세 필터 적용 계좌(기존 계좌와 별개로 운영)
        if self.broker_f is not None:
            try:
                self._run_filter(t, states, weights, mids, info)
            except Exception as e:  # 필터 문제로 기본 계좌가 멈추면 안 됨
                print("[추세 필터 오류]", e)

        # 4) 기록
        eq = self.broker.equity(mids)
        self.state["curve"].append([t, eq])
        if len(self.state["curve"]) > 20000:
            self.state["curve"] = self.state["curve"][::2]
        append_csv(os.path.join(self.dir, "equity.csv"),
                   ["time_kst", "equity", "positions", "gross_exposure", "fees_paid"],
                   [fmt_kst(t, True), f"{eq:.2f}", len(self.broker.positions),
                    f"{self.broker.gross_exposure(mids):.2f}", f"{self.broker.fees_paid:.2f}"])
        info.update({"equity": eq, "failed": failed, "n_states": len(states)})

        if cfg.get("notify_trades") and info["trades"]:
            parts = [f"{f['coin']} {'매수' if f['qty'] > 0 else '매도'} {usd(abs(f['qty'] * f['px']))}"
                     for f in sorted(info["trades"], key=lambda f: -abs(f['qty'] * f['px']))[:8]]
            more = f" 외 {len(info['trades']) - 8}건" if len(info["trades"]) > 8 else ""
            self.bot.send(f"🔁 매매 {len(info['trades'])}건: " + ", ".join(parts) + more
                          + f"\n평가금액 {usd(eq)} ({pct(eq / cfg['initial_capital'] - 1)})")
        every = cfg.get("notify_every_hours", 6) * HOUR_MS
        if every and t - self.state.get("last_notify", 0) >= every:
            self.bot.send(self.status_text())
            self.state["last_notify"] = t
        self.state["last_run"] = t
        self.save()
        return info

    def _run_filter(self, t: int, states: dict, weights: dict, mids: dict, info: dict) -> None:
        from .trend import apply_trend
        cfg, bf = self.cfg, self.broker_f
        if self.state.get("filter_started") is None:
            self.state["filter_started"] = t
        coins = {c for st in states.values() for c in st.get("positions", {})} | set(bf.positions)
        trends = self.trend.trends(coins, mids, t)
        info["trends"] = trends
        eq = bf.equity(mids)
        if not self.state.get("paused") and not bf.liquidated:
            target = target_notionals(apply_trend(states, trends, cfg), weights, mids, eq, cfg)
            orders = plan_trades(bf.sizes(), target, mids, eq, cfg)
            fills = bf.execute(orders, mids, t)
            info["trades_filter"] = fills
            for f in fills:
                append_csv(os.path.join(self.dir, "trades_filter.csv"),
                           ["time_kst", "coin", "qty", "price", "fee", "realized", "trend"],
                           [fmt_kst(t, True), f["coin"], f"{f['qty']:.6g}", f"{f['px']:.6g}",
                            f"{f['fee']:.4f}", f"{f['realized']:.4f}", trends.get(f["coin"], 0)])
            bf.check_liquidation(mids)
        eqf = bf.equity(mids)
        self.state["curve_filter"].append([t, eqf])
        if len(self.state["curve_filter"]) > 20000:
            self.state["curve_filter"] = self.state["curve_filter"][::2]
        up = sum(1 for v in trends.values() if v > 0)
        down = sum(1 for v in trends.values() if v < 0)
        append_csv(os.path.join(self.dir, "equity_filter.csv"),
                   ["time_kst", "equity", "positions", "gross_exposure", "fees_paid", "btc_trend", "coins_up", "coins_down"],
                   [fmt_kst(t, True), f"{eqf:.2f}", len(bf.positions), f"{bf.gross_exposure(mids):.2f}",
                    f"{bf.fees_paid:.2f}", trends.get(self.source.btc_symbol, 0), up, down])
        info["equity_filter"] = eqf

    def loop(self, max_minutes: float | None = None) -> None:
        interval = self.cfg["interval_minutes"] * 60
        t_end = time.time() + max_minutes * 60 if max_minutes else None
        self.bot.send("🚀 카피 모의투자 봇을 시작합니다.\n" + self.status_text())
        while True:
            start = time.time()
            if t_end and start >= t_end:
                self.save()
                print("정해진 실행 시간이 끝나 종료합니다(기록 저장 완료).")
                return
            try:
                info = self.run_once()
                print(f"[{fmt_kst(info['t'])}] 평가금액 {usd(info['equity'])} "
                      f"매매 {len(info['trades'])}건 (조회 {info['n_states']}명, 실패 {info['failed']})")
            except KeyboardInterrupt:
                raise
            except Exception as e:
                self.state["errors"] = self.state.get("errors", 0) + 1
                print("[오류]", e)
                traceback.print_exc()
                self.save()
            # 다음 실행까지 기다리는 동안 텔레그램 명령어에 답한다
            while time.time() - start < interval:
                remain = interval - (time.time() - start)
                if self.bot.enabled and self.bot.listen:
                    self.bot.poll_commands(self.handle, wait_seconds=int(max(1, min(50, remain))))
                    self.save()
                else:
                    time.sleep(max(0.0, min(30, remain)))
