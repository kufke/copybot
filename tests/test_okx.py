"""OKX 부분 검사: 실제 OKX 응답과 같은 모양의 가짜 데이터로 확인."""

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from copybot.config import DEFAULTS  # noqa: E402
from copybot.live import LiveRunner  # noqa: E402
from copybot.okx import OKXAPI  # noqa: E402
from copybot.okx_backtest import OKXBacktester, OKXPositionPath, build_intervals  # noqa: E402
from copybot.sources import OKXSource, okx_positions, okx_score_24h, okx_score_today, okx_score_window  # noqa: E402
from copybot.telegram import TelegramBot  # noqa: E402
from copybot.util import DAY_MS  # noqa: E402

INS = {"BTC-USDT-SWAP": {"ct_val": 0.01, "category": "1", "ct_ccy": "BTC", "settle": "USDT", "state": "live"},
       "ETH-USDT-SWAP": {"ct_val": 0.1, "category": "1", "ct_ccy": "ETH", "settle": "USDT", "state": "live"},
       "TSLA-USDT-SWAP": {"ct_val": 1.0, "category": "3", "ct_ccy": "TSLA", "settle": "USDT", "state": "live"}}


def cfg(**kw):
    c = dict(DEFAULTS)
    c.update(exchange="okx", interval_minutes=5, taker_fee=0.0005, reselect_hour_kst=1)
    c.update(kw)
    return c


def sp(i, inst, side, contracts, t0, t1=None, px=100.0):
    return {"id": str(i), "inst": inst, "side": side, "contracts": contracts, "lever": 10.0,
            "open_px": px, "close_px": px, "margin": 0.0, "mark_px": px, "open_t": t0, "close_t": t1, "pnl": 0.0}


class TestOKXParsing(unittest.TestCase):
    def test_subpos_parsing_from_raw(self):
        raw = {"subPosId": "41", "instId": "BTC-USDT-SWAP", "posSide": "short", "subPos": "12.5",
               "lever": "5E+1", "openAvgPx": "45000", "closeAvgPx": "", "margin": "100", "markPx": "45100",
               "openTime": "1797331327412", "closeTime": ""}
        s = OKXAPI._subpos(raw)
        self.assertEqual(s["lever"], 50.0)  # '5E+1' 같은 표기도 숫자로
        self.assertIsNone(s["close_t"])
        self.assertEqual(s["open_t"], 1797331327412)

    def test_positions_use_contract_size_and_skip_stocks(self):
        subs = [sp(1, "BTC-USDT-SWAP", "long", 100, 0), sp(2, "BTC-USDT-SWAP", "short", 30, 0),
                sp(3, "ETH-USDT-SWAP", "short", 20, 0), sp(4, "TSLA-USDT-SWAP", "long", 5, 0)]
        p = okx_positions(subs, INS)
        self.assertAlmostEqual(p["BTC-USDT-SWAP"]["size"], 0.7)  # (100−30)계약 × 0.01 BTC
        self.assertAlmostEqual(p["ETH-USDT-SWAP"]["size"], -2.0)
        self.assertNotIn("TSLA-USDT-SWAP", p)
        self.assertIn("TSLA-USDT-SWAP", okx_positions(subs, INS, crypto_only=False))

    def test_cumulative_to_daily(self):
        from copybot.okx import cum_to_daily
        cum = [(1, 0.0, 0.0), (2, -356.0, -0.3), (3, -68.0, -0.05), (4, 41.0, 0.04)]
        self.assertEqual(cum_to_daily(cum), [(2, -356.0, -0.3), (3, 288.0, 0.25), (4, 109.0, 0.09)])

    def test_score_24h(self):
        day0 = 1_797_264_000_000  # 2026-12-15 01:00 KST
        rows = [(day0 - DAY_MS, 1000.0, 0.10), (day0, 200.0, 0.02)]
        p, r = okx_score_24h(rows, day0 + 6 * 3_600_000)  # 오전 7시: 오늘 + 어제×0.75
        self.assertAlmostEqual(p, 200 + 1000 * 0.75)
        self.assertAlmostEqual(r, 0.02 + 0.10 * 0.75)
        self.assertEqual(okx_score_24h(rows, day0 + 2 * DAY_MS)[0], 200.0)  # 오늘 칸이 없으면 최근 하루


class TestOKXPath(unittest.TestCase):
    def test_intervals_and_path(self):
        hist = [sp(1, "BTC-USDT-SWAP", "long", 100, 1000, 5000), sp(2, "ETH-USDT-SWAP", "short", 10, 2000, None),
                sp(3, "TSLA-USDT-SWAP", "long", 3, 1000, 4000)]
        cur = [sp(4, "BTC-USDT-SWAP", "short", 50, 4000)]
        iv, skipped = build_intervals(hist, cur, INS)
        self.assertEqual(skipped, 1)  # 닫은 시각이 빈 기록
        path = OKXPositionPath(iv)
        self.assertEqual(path.at(500), {})
        self.assertAlmostEqual(path.at(1000)["BTC-USDT-SWAP"]["size"], 1.0)
        self.assertAlmostEqual(path.at(4500)["BTC-USDT-SWAP"]["size"], 0.5)  # 1.0 − 0.5 공매도
        self.assertAlmostEqual(path.at(6000)["BTC-USDT-SWAP"]["size"], -0.5)
        self.assertEqual(path.insts_held(0, 900), set())
        self.assertEqual(path.insts_held(0, 99999), {"BTC-USDT-SWAP"})


class FakeOKX:
    """실제 OKX 응답 모양을 흉내 내는 가짜 API (네트워크 없음)."""

    def __init__(self, day0):
        self.day0 = day0
        self.n_requests = 0
        self.subs = {"A": [sp(1, "BTC-USDT-SWAP", "long", 100, day0 - 10 * DAY_MS)],
                     "B": [sp(2, "ETH-USDT-SWAP", "short", 100, day0 - 10 * DAY_MS)],
                     "C": [sp(3, "BTC-USDT-SWAP", "short", 100, day0 - 10 * DAY_MS)]}
        self.price = {"BTC-USDT-SWAP": 40000.0, "ETH-USDT-SWAP": 2000.0}

    def lead_traders(self, it="SWAP"):
        return [{"code": c, "name": f"trader{c}", "tradfi": c == "C", "copiers": 1, "pnl_total": 0,
                 "pnl_ratio_total": 0, "aum": 0, "lead_days": 10, "win_ratio": 0.5, "insts": [], "data_ver": "x"}
                for c in ("A", "B", "C")]

    def daily_pnl(self, code, it="SWAP", last_days=2):
        return [(self.day0 - k * DAY_MS, {"A": 500.0, "B": 100.0, "C": 900.0}[code], 0.05) for k in range(10)]

    def stats(self, code, it="SWAP"):
        return {"invest": 10000.0}

    def current_subpositions(self, code, it="SWAP"):
        return list(self.subs[code])

    def subpositions_history(self, code, since, it="SWAP", max_pages=40):
        return []

    def instruments(self, it="SWAP"):
        return INS

    def tickers(self, it="SWAP"):
        return dict(self.price)

    def candles(self, inst, bar, start, end):
        px = self.price.get(inst, 100.0)
        return [(t, px, px, px, px) for t in range(start, end + 1, 5 * 60_000)]


class TestOKXFlows(unittest.TestCase):
    def test_backtest_runs_with_fake_api(self):
        day0 = 1_797_264_000_000
        fake = FakeOKX(day0)
        res = OKXBacktester(cfg(top_k=5), fake, None, log=lambda *a: None).run(days=2, end_ms=day0 + 3_600_000)
        self.assertEqual([c["address"] for c in res["usable"][0]], ["A", "B"])  # C는 주식 트레이더라 제외
        self.assertAlmostEqual(res["curve"][-1][1], 10000 * (1 - 2 * 0.0005 - 2 * 0.0003), delta=20)  # 가격 고정 → 비용만
        self.assertTrue(res["trades"])

    def test_live_detects_new_and_closed_trades(self):
        day0 = 1_797_264_000_000
        fake = FakeOKX(day0)
        d = tempfile.mkdtemp()
        c = cfg(top_k=5, data_dir=d, notify_every_hours=0)
        clock = {"t": day0 + 3_600_000}
        bot = TelegramBot("", "", "http://x", os.path.join(d, "tg.txt"))
        lr = LiveRunner(c, bot=bot, clock=lambda: clock["t"], source=OKXSource(fake, c, log=lambda *a: None))
        info = lr.run_once()
        self.assertTrue(info["reselected"])
        self.assertEqual(info["moves"], [])  # 처음 본 포지션은 '새 거래'로 치지 않음
        self.assertIn("BTC-USDT-SWAP", lr.broker.positions)
        self.assertIn("ETH-USDT-SWAP", lr.broker.positions)
        # 5분 뒤: A가 BTC를 정리하고 SOL... 대신 ETH 롱을 새로 엶
        fake.subs["A"] = [sp(9, "ETH-USDT-SWAP", "long", 300, clock["t"] + 60_000)]
        clock["t"] += 5 * 60_000
        info = lr.run_once()
        kinds = sorted((k, v["inst"]) for k, _, v in info["moves"])
        self.assertEqual(kinds, [("close", "BTC-USDT-SWAP"), ("open", "ETH-USDT-SWAP")])
        with open(os.path.join(d, "tg.txt"), encoding="utf-8") as f:
            self.assertIn("거래 감지 2건", f.read())
        self.assertNotIn("BTC-USDT-SWAP", lr.broker.positions)  # 따라서 정리함


class TestOKXRealtimeMode(unittest.TestCase):
    def test_today_score(self):
        day0 = 1_797_264_000_000
        rows = [(day0 - DAY_MS, 1000.0, 0.1), (day0, 200.0, 0.02)]
        self.assertEqual(okx_score_today(rows, day0 + 3_600_000), (200.0, 0.02))
        self.assertEqual(okx_score_today(rows, day0 + 2 * DAY_MS), (0.0, 0.0))

    def test_30min_refresh_and_new_trades_only(self):
        day0 = 1_797_264_000_000
        fake = FakeOKX(day0)
        d = tempfile.mkdtemp()
        c = cfg(top_k=5, data_dir=d, notify_every_hours=0, reselect_every_hours=0.5, copy_mode="new_only",
                interval_minutes=3)
        clock = {"t": day0 + 3_600_000 + 7 * 60_000}  # 02:07
        bot = TelegramBot("", "", "http://x", os.path.join(d, "tg.txt"))
        lr = LiveRunner(c, bot=bot, clock=lambda: clock["t"], source=OKXSource(fake, c, log=lambda *a: None))
        info = lr.run_once()
        self.assertTrue(info["reselected"])
        self.assertEqual(lr.state["next_reselect"], day0 + 3_600_000 + 30 * 60_000)  # 다음 갱신 02:30
        self.assertEqual(lr.broker.positions, {})  # 원래 들고 있던 포지션은 따라 사지 않음
        # 3분 뒤 A가 ETH 롱을 새로 엶 → 따라 삼
        clock["t"] += 3 * 60_000
        fake.subs["A"].append(sp(9, "ETH-USDT-SWAP", "long", 300, clock["t"] - 60_000))
        info = lr.run_once()
        self.assertFalse(info["reselected"])
        self.assertEqual([(k, v["inst"]) for k, _, v in info["moves"]], [("open", "ETH-USDT-SWAP")])
        self.assertGreater(lr.broker.positions["ETH-USDT-SWAP"]["size"], 0)
        # 프로그램을 껐다 켜도(예약 실행 교대) 계속 따라 함
        lr = LiveRunner(c, bot=bot, clock=lambda: clock["t"], source=OKXSource(fake, c, log=lambda *a: None))
        clock["t"] += 3 * 60_000
        fake.subs["B"].append(sp(10, "BTC-USDT-SWAP", "short", 200, clock["t"] - 60_000))
        info = lr.run_once()
        self.assertFalse(info["reselected"])
        self.assertLess(lr.broker.positions["BTC-USDT-SWAP"]["size"], 0)
        # 02:30이 지나면 명단 갱신(바뀐 사람이 없으면 알림은 생략)
        clock["t"] = day0 + 3_600_000 + 31 * 60_000
        info = lr.run_once()
        self.assertTrue(info["reselected"])
        self.assertEqual((info["list_in"], info["list_out"]), (0, 0))


class TestOKXWindowRanking(unittest.TestCase):
    """네 번째 계좌: 최근 30일 수익률로 명단 고르기 (12/18)."""

    def test_window_uses_only_finished_days(self):
        day0 = 1_797_264_000_000  # 오늘 하루의 시작
        rows = [(day0 - k * DAY_MS, 10.0, 0.01) for k in range(1, 41)] + [(day0, 999.0, 0.9)]
        p, r, n = okx_score_window(rows, day0 + 3_600_000, 30)  # 오늘(아직 안 끝남)은 빼고 어제까지 30일
        self.assertEqual(n, 30)
        self.assertAlmostEqual(p, 300.0)
        self.assertAlmostEqual(r, 0.30)
        self.assertEqual(okx_score_window([], day0, 30), (0.0, 0.0, 0))

    def test_select_by_30day_roi_skips_short_records_and_losers(self):
        day0 = 1_797_264_000_000

        class Fake30(FakeOKX):
            def lead_traders(self, it="SWAP"):
                return [dict(super().lead_traders(it)[0], code=c, name=f"t{c}", tradfi=False) for c in "ABCDE"]

            def daily_pnl(self, code, it="SWAP", last_days=2):
                self.asked = last_days
                n = {"E": 10}.get(code, 40)  # E는 기록이 10일뿐
                roi = {"A": 0.001, "B": 0.01, "C": -0.01, "D": 0.005, "E": 0.05}[code]
                pnl = {"A": 900.0, "B": 10.0, "C": 5.0, "D": 50.0, "E": 50.0}[code]  # 어제 하루만 보면 A가 1등
                return [(day0 - k * DAY_MS, pnl, roi) for k in range(1, n + 1)]

            def current_subpositions(self, code, it="SWAP"):
                return []

        fake = Fake30(day0)
        c = cfg(top_k=5, okx_rank_period="window", okx_rank_days=30, rank_by="roi")
        picked = OKXSource(fake, c, log=lambda *a: None).select(day0 + 3_600_000)
        self.assertEqual([x["address"] for x in picked], ["B", "D", "A"])  # C(손해), E(기록 부족) 제외
        self.assertEqual(fake.asked, 3)  # 30일을 다 보려고 90일 기록을 받음
        self.assertAlmostEqual(picked[0]["roi"], 0.30)


if __name__ == "__main__":
    unittest.main()
