"""부품별 검사(단위 테스트). 실행: python -m unittest discover -s tests"""

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from copybot.backtest import Backtester, PositionPath, Series, _spearman  # noqa: E402
from copybot.config import DEFAULTS  # noqa: E402
from copybot.metrics import max_drawdown  # noqa: E402
from copybot.paper import PaperBroker  # noqa: E402
from copybot.selection import select_top, trader_weights  # noqa: E402
from copybot.strategy import plan_trades, target_notionals  # noqa: E402
from copybot.telegram import TelegramBot  # noqa: E402
from copybot.util import DAY_MS, last_kst_hour_boundary, step_value  # noqa: E402


def cfg(**kw):
    c = dict(DEFAULTS)
    c.update(kw)
    return c


class TestPaperBroker(unittest.TestCase):
    def test_long_add_partial_close_flip(self):
        b = PaperBroker(10000, fee=0.001, slippage_bps=0)
        b.trade("BTC", 1, 100)
        self.assertAlmostEqual(b.cash, 10000 - 0.1)
        self.assertAlmostEqual(b.equity({"BTC": 110}), 10000 - 0.1 + 10)
        b.trade("BTC", 1, 120)  # 평균가 110
        self.assertAlmostEqual(b.positions["BTC"]["entry"], 110)
        f = b.trade("BTC", -3, 130)  # 2개 정리(+40) 후 1개 공매도
        self.assertAlmostEqual(f["realized"], 40)
        self.assertAlmostEqual(b.positions["BTC"]["size"], -1)
        self.assertAlmostEqual(b.positions["BTC"]["entry"], 130)
        fees = 0.1 + 0.12 + 0.39
        self.assertAlmostEqual(b.fees_paid, fees)
        self.assertAlmostEqual(b.equity({"BTC": 120}), 10000 + 40 + 10 - fees)

    def test_equity_identity_random(self):
        """평가금액 변화 = 가격변화×수량 합 − 수수료 (어떤 매매 순서든 성립해야 함)"""
        import random
        r = random.Random(1)
        b = PaperBroker(1000, fee=0.0005, slippage_bps=0)
        px, eq_expected, pos = 50.0, 1000.0, 0.0
        for _ in range(500):
            new_px = px * (1 + r.gauss(0, 0.02))
            eq_expected += pos * (new_px - px)
            px = new_px
            q = r.uniform(-3, 3)
            f = b.trade("X", q, px)
            eq_expected -= f["fee"]
            pos += q
        self.assertAlmostEqual(b.equity({"X": px}), eq_expected, places=6)

    def test_slippage_costs_money(self):
        b = PaperBroker(1000, fee=0, slippage_bps=10)
        b.trade("X", 10, 100)
        b.trade("X", -10, 100)
        self.assertAlmostEqual(b.equity({}), 1000 - 10 * 100 * 0.001 * 2)

    def test_liquidation(self):
        b = PaperBroker(100, fee=0, slippage_bps=0)
        b.trade("X", 10, 100)  # 1000달러 포지션(10배)
        self.assertFalse(b.check_liquidation({"X": 95}))
        self.assertTrue(b.check_liquidation({"X": 90.1}))
        self.assertEqual(b.positions, {})

    def test_roundtrip_serialization(self):
        b = PaperBroker(500, 0.0004, 2)
        b.trade("ETH", 0.3, 3000)
        b2 = PaperBroker.from_dict(b.to_dict())
        self.assertAlmostEqual(b2.equity({"ETH": 3100}), b.equity({"ETH": 3100}))


class TestStrategy(unittest.TestCase):
    def test_target_average_of_traders(self):
        states = {"a": {"account_value": 100000, "positions": {"BTC": {"size": 2}}},
                  "b": {"account_value": 50000, "positions": {"BTC": {"size": -0.25}}}}
        t = target_notionals(states, {"a": .5, "b": .5}, {"BTC": 100000}, 10000, cfg())
        self.assertAlmostEqual(t["BTC"], 0.5 * (2 - 0.5) * 10000)

    def test_caps(self):
        states = {"a": {"account_value": 1000, "positions": {"BTC": {"size": 0.1}, "ETH": {"size": -2},
                                                             "SOL": {"size": 20}}}}
        mids = {"BTC": 100000, "ETH": 3000, "SOL": 150}
        t = target_notionals(states, {"a": 1.0}, mids, 1000, cfg(max_coin_leverage=2, max_total_leverage=3))
        gross = sum(abs(v) for v in t.values()) / 1000
        self.assertAlmostEqual(gross, 3.0)
        self.assertLess(t["ETH"], 0)

    def test_per_trader_leverage_cap(self):
        states = {"degen": {"account_value": 1000, "positions": {"BTC": {"size": 0.4}}},  # 40배
                  "calm": {"account_value": 1000, "positions": {"BTC": {"size": 0.02}}}}  # 2배
        t = target_notionals(states, {"degen": .5, "calm": .5}, {"BTC": 100000}, 1000,
                             cfg(max_trader_leverage=5, max_coin_leverage=10, max_total_leverage=10))
        self.assertAlmostEqual(t["BTC"], 0.5 * 5 * 1000 + 0.5 * 2 * 1000)

    def test_skips_spot_and_builder_markets(self):
        states = {"a": {"account_value": 1000, "positions": {"@107": {"size": 5}, "xyz:TSLA": {"size": 1},
                                                             "ETH": {"size": 0.1}}}}
        t = target_notionals(states, {"a": 1.0}, {"@107": 1, "xyz:TSLA": 300, "ETH": 3000}, 1000, cfg())
        self.assertEqual(set(t), {"ETH"})

    def test_missing_trader_means_cash(self):
        t = target_notionals({}, {"a": 1.0}, {"BTC": 1}, 1000, cfg())
        self.assertEqual(t, {})

    def test_plan_trades_band_and_close(self):
        mids = {"BTC": 100, "ETH": 10}
        cur = {"BTC": 1.0, "ETH": 5.0}
        o = plan_trades(cur, {"BTC": 105}, mids, 1000, cfg(rebalance_band=0.01, min_trade_usd=1))
        self.assertNotIn("BTC", o)  # 차이 5달러 < 10달러 → 그대로
        self.assertAlmostEqual(o["ETH"], -5.0)  # 목표에서 빠진 코인 → 전부 정리
        o = plan_trades(cur, {"BTC": 300, "ETH": 50}, mids, 1000, cfg(rebalance_band=0.01))
        self.assertAlmostEqual(o["BTC"], 2.0)
        self.assertNotIn("ETH", o)


class TestSelection(unittest.TestCase):
    def rows(self):
        def r(a, av, pnl, vlm):
            return {"address": a, "account_value": av, "perf": {"day": {"pnl": pnl, "roi": pnl / av, "vlm": vlm}}}
        return [r("small", 5000, 9000, 1e4), r("bot", 1e6, 8e5, 5e8), r("loser", 1e5, -5e3, 1e5),
                r("a", 2e5, 3e4, 1e6), r("b", 5e4, 4e4, 1e6), r("c", 1e6, 1e4, 1e6)]

    def test_filters_and_order(self):
        p = select_top(self.rows(), cfg(top_k=10))
        self.assertEqual([c["address"] for c in p], ["b", "a", "c"])
        self.assertEqual([c["rank"] for c in p], [1, 2, 3])
        p = select_top(self.rows(), cfg(top_k=2, rank_by="roi"))
        self.assertEqual([c["address"] for c in p], ["b", "a"])

    def test_weights(self):
        p = select_top(self.rows(), cfg())
        w = trader_weights(p, cfg())
        self.assertAlmostEqual(sum(w.values()), 1.0)
        w = trader_weights(p, cfg(weighting="pnl"))
        self.assertAlmostEqual(w["b"], 4e4 / 8e4)


class TestReconstruction(unittest.TestCase):
    def test_position_path(self):
        fills = [
            {"coin": "BTC", "time": 1000, "side": "B", "sz": "1", "startPosition": "0.5"},
            {"coin": "BTC", "time": 2000, "side": "A", "sz": "2", "startPosition": "1.5"},
            {"coin": "@107", "time": 2500, "side": "B", "sz": "9", "startPosition": "0"},
            {"coin": "ETH", "time": 3000, "side": "A", "sz": "3", "startPosition": "3"},
        ]
        cur = {"BTC": {"size": -0.5}, "SOL": {"size": 7}}
        p = PositionPath(fills, cur, start=0)
        self.assertEqual(p.at(500), {"BTC": {"size": 0.5}, "ETH": {"size": 3.0}, "SOL": {"size": 7}})
        self.assertEqual(p.at(1500)["BTC"]["size"], 1.5)
        self.assertEqual(p.at(3500), {"BTC": {"size": -0.5}, "SOL": {"size": 7}})
        self.assertEqual(p.mismatch, {})
        self.assertNotIn("@107", p.times)
        p2 = PositionPath(fills, {"BTC": {"size": 1.0}}, 0)
        self.assertIn("BTC", p2.mismatch)

    def test_series_pnl_between(self):
        pf = {"week": {"pnl": [(0, 0), (10, 5), (20, 15)], "account_value": [(0, 100), (20, 115)], "vlm": 1},
              "month": {"pnl": [(-100, 0), (0, 3), (20, 18)], "account_value": [(-100, 97)], "vlm": 2}}
        s = Series(pf)
        self.assertEqual(s.pnl_between(10, 20), 10)
        self.assertEqual(s.pnl_between(-50, 0), 1.5)
        self.assertIsNone(s.pnl_between(-500, 0))
        self.assertAlmostEqual(s.account_value(10), 107.5)

    def test_truncated_history_is_dropped(self):
        """체결 기록이 10,000건 한도로 잘린 트레이더는 잘린 날 명단에서 빠져야 한다."""
        day = DAY_MS
        end = 1_765_929_600_000  # UTC 0시 = KST 9시
        start = end - 2 * day

        class API:
            weight_used = 0

            def leaderboard(self):
                return [{"address": a, "account_value": 1e5, "perf": {"month": {"pnl": 1e4, "roi": .1, "vlm": 1e6}}}
                        for a in ("full", "trunc")]

            def portfolio(self, a):
                pts = [(start - 2 * day + k * 3_600_000, 100.0 * k) for k in range(24 * 4 + 1)]
                return {"week": {"pnl": pts, "account_value": [(p[0], 1e5) for p in pts], "vlm": 1e6},
                        "month": {"pnl": pts, "account_value": [(p[0], 1e5) for p in pts], "vlm": 1e6}}

            def clearinghouse_state(self, a):
                return {"account_value": 1e5, "positions": {"BTC": {"size": 1.0}}}

            def user_fills_by_time(self, a, s, e=None, **kw):
                if a == "full":
                    return [{"coin": "BTC", "time": start + 5, "side": "B", "sz": "1", "startPosition": "0"}]
                t0 = start + day - 3_600_000  # 둘째 날 시작 1시간 전부터만 기록이 남음
                return [{"coin": "BTC", "time": t0 + i, "side": "B" if i % 2 else "A", "sz": "1",
                         "startPosition": "1" if i % 2 == 0 else "0"} for i in range(10000)]

            def candles(self, c, iv, s, e):
                return [(t, 100.0, 100.0, 100.0, 100.0) for t in range(s, e + 1, 15 * 60_000)]

        bt = Backtester(cfg(min_account_value=1000, top_k=5), API(), cache_dir=None, log=lambda *a: None)
        res = bt.run(days=2, pool_size=10, end_ms=end + 1000)
        self.assertEqual([c["address"] for c in res["usable"][0]], ["full"])
        self.assertEqual(sorted(c["address"] for c in res["usable"][1]), ["full", "trunc"])
        self.assertEqual(res["dropped_for_coverage"], 1)


class TestNoSurvivorshipBias(unittest.TestCase):
    def test_bankrupt_traders_stay_in_pool(self):
        """기간 중 파산해 지금 계좌가 거의 0인 사람도 후보군에 남아야 한다(미래 정보 차단)."""
        rows = [{"address": "busted", "account_value": 50.0,
                 "perf": {"month": {"pnl": -200000.0, "roi": -1.0, "vlm": 3e6}}},
                {"address": "alive", "account_value": 200000.0,
                 "perf": {"month": {"pnl": 1000.0, "roi": 0.0, "vlm": 3e6}}},
                {"address": "hft", "account_value": 50000.0,
                 "perf": {"month": {"pnl": 100.0, "roi": 0.0, "vlm": 5e9}}}]
        pool = Backtester(cfg(), None, None, log=lambda *a: None).build_pool(rows, 10)
        self.assertEqual(sorted(r["address"] for r in pool), ["alive", "busted"])


class TestUtil(unittest.TestCase):
    def test_kst_boundary(self):
        t = 1_765_929_600_000 + 3_600_000  # UTC 01:00 = KST 10:00
        self.assertEqual(last_kst_hour_boundary(t, 9), 1_765_929_600_000)
        self.assertEqual(last_kst_hour_boundary(t, 11), 1_765_929_600_000 + 2 * 3_600_000 - DAY_MS)

    def test_step_value(self):
        s = [(0, 0.0), (10, 10.0), (20, 0.0)]
        self.assertEqual(step_value(s, 5), 5)
        self.assertEqual(step_value(s, 15), 5)
        self.assertEqual(step_value(s, -1), 0)
        self.assertEqual(step_value(s, 99), 0)

    def test_mdd_and_spearman(self):
        self.assertAlmostEqual(max_drawdown([(0, 100), (1, 120), (2, 90), (3, 130)]), -0.25)
        self.assertAlmostEqual(_spearman([(1, 1), (2, 2), (3, 3)]), 1.0)
        self.assertAlmostEqual(_spearman([(1, 3), (2, 2), (3, 1)]), -1.0)


class TestTelegram(unittest.TestCase):
    def test_owner_registration_and_commands(self):
        from mock.servers import FakeTelegram
        tg = FakeTelegram()
        try:
            out = os.path.join(tempfile.mkdtemp(), "o.txt")
            bot = TelegramBot(tg.token, "", tg.url, out)
            tg.user_says("/start", chat_id=111)
            tg.user_says("/status", chat_id=111)
            tg.user_says("/status", chat_id=999)  # 남의 명령은 무시
            n = bot.poll_commands(lambda c, a: f"echo {c}")
            self.assertEqual(n, 2)
            self.assertEqual(bot.chat_id, "111")
            texts = [m["text"] for m in tg.sent]
            self.assertIn("/status", texts[0] + texts[1])
            self.assertTrue(all(m["chat_id"] == "111" for m in tg.sent))
            self.assertEqual(bot.poll_commands(lambda c, a: "x"), 0)  # 이미 처리한 건 다시 안 함
            self.assertTrue(bot.send("a" * 9000))
            self.assertEqual(len(tg.sent), 2 + 3)  # 긴 메시지는 나눠 보냄
            again = TelegramBot(tg.token, "", tg.url, out)  # 프로그램을 다시 켠 상황
            self.assertEqual(again.chat_id, "111")
            n_before = len(tg.sent)
            self.assertEqual(again.poll_commands(lambda c, a: "dup"), 0)  # 같은 명령에 두 번 답하지 않음
            self.assertEqual(len(tg.sent), n_before)
            bad = TelegramBot("wrong", "1", tg.url, out)
            self.assertFalse(bad.send("hi"))
        finally:
            tg.stop()

    def test_dry_run_without_token(self):
        out = os.path.join(tempfile.mkdtemp(), "o.txt")
        bot = TelegramBot("", "", "http://invalid", out)
        self.assertFalse(bot.send("연습"))
        with open(out, encoding="utf-8") as f:
            self.assertIn("연습", f.read())


if __name__ == "__main__":
    unittest.main()
