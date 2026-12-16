"""하이퍼리퀴드 세 번째 계좌: '새 거래만 따라 하기'와 재시작, 보내기 전용 텔레그램 시험."""

import os
import tempfile
import unittest

from copybot.config import load_config
from copybot.live import LiveRunner
from copybot.sources import HyperliquidSource
from copybot.telegram import TelegramBot

A, B = "0xaaa", "0xbbb"


class FakeHL:
    def __init__(self):
        self.pos = {A: {"BTC": 1.0}, B: {}}  # A는 명단에 들기 전부터 BTC를 들고 있음
        self.px = {"BTC": 50000.0, "ETH": 3000.0}

    def leaderboard(self):
        return [{"address": a, "account_value": 100000.0, "display_name": None,
                 "perf": {"day": {"pnl": 5000.0 - i, "roi": 0.05, "vlm": 1e5}}} for i, a in enumerate((A, B))]

    def clearinghouse_state(self, user):
        ps = {c: {"size": s, "entry": self.px[c], "value": abs(s) * self.px[c], "upnl": 0.0, "leverage": 5.0}
              for c, s in self.pos[user].items()}
        return {"account_value": 100000.0, "positions": ps, "time": 0}

    def all_mids(self):
        return dict(self.px)


class Clock:
    def __init__(self):
        self.t = 1_800_000_000_000

    def __call__(self):
        return self.t


def cfg_for(d):
    return load_config(None, {"exchange": "hyperliquid", "rank_source": "leaderboard", "top_k": 2,
                              "min_account_value": 1000, "copy_mode": "new_only", "interval_minutes": 3,
                              "reselect_every_hours": 0.5, "rebalance_band": 0.002, "data_dir": d,
                              "telegram_token": "", "notify_trader_moves": True,
                              "max_coin_leverage": 1.0, "max_total_leverage": 3.0})


class TestHyperliquidNewOnly(unittest.TestCase):
    def test_old_positions_ignored_new_ones_copied_and_kept_after_restart(self):
        with tempfile.TemporaryDirectory() as d:
            api, clk = FakeHL(), Clock()
            r = LiveRunner(cfg_for(d), source=HyperliquidSource(api, cfg_for(d)), clock=clk)
            r.run_once()
            self.assertEqual(r.broker.positions, {}, "명단에 들기 전부터 있던 BTC는 따라 하지 않음")
            clk.t += 180_000
            api.pos[B] = {"ETH": 10.0}  # B가 새로 ETH 매수
            info = r.run_once()
            self.assertIn("ETH", r.broker.positions)
            self.assertNotIn("BTC", r.broker.positions)
            self.assertTrue(any(k == "open" for k, _, _ in info["moves"]))
            eth = r.broker.positions["ETH"]["size"]
            # 재시작(GitHub 교대): 기록에서 '처음 본 시각'을 복원해 ETH를 팔지 않아야 함
            clk.t += 180_000
            r2 = LiveRunner(cfg_for(d), source=HyperliquidSource(api, cfg_for(d)), clock=clk)
            r2.run_once()
            self.assertAlmostEqual(r2.broker.positions["ETH"]["size"], eth, places=6)
            self.assertNotIn("BTC", r2.broker.positions)
            # B가 ETH를 정리하면 우리도 정리
            clk.t += 180_000
            api.pos[B] = {}
            r2.run_once()
            self.assertNotIn("ETH", r2.broker.positions)

    def test_reopen_after_close_is_new_trade(self):
        with tempfile.TemporaryDirectory() as d:
            api, clk = FakeHL(), Clock()
            r = LiveRunner(cfg_for(d), source=HyperliquidSource(api, cfg_for(d)), clock=clk)
            r.run_once()
            clk.t += 180_000
            api.pos[A] = {}  # 예전 BTC 정리
            r.run_once()
            clk.t += 180_000
            api.pos[A] = {"BTC": -0.5}  # 새로 BTC 공매도 → 새 거래
            r.run_once()
            self.assertLess(r.broker.positions["BTC"]["size"], 0)


class TestSendOnlyTelegram(unittest.TestCase):
    def test_prefix_and_no_polling(self):
        with tempfile.TemporaryDirectory() as d:
            calls = []
            bot = TelegramBot("t0k", "123", "http://x", os.path.join(d, "o.txt"), prefix="[HL] ", listen=False)
            bot._call = lambda m, p, timeout=None: calls.append((m, p)) or ([] if m == "getUpdates" else {})
            self.assertEqual(bot.poll_commands(lambda *a: "x"), 0)
            bot.send("hello")
            self.assertEqual([m for m, _ in calls], ["sendMessage"])
            self.assertEqual(calls[0][1]["text"], "[HL] hello")

    def test_chat_id_borrowed_from_other_account(self):
        with tempfile.TemporaryDirectory() as d:
            okx = os.path.join(d, "okx")
            os.makedirs(okx)
            with open(os.path.join(okx, "telegram_state.json"), "w") as f:
                f.write('{"offset": 5, "chat_id": "777"}')
            cfg = cfg_for(os.path.join(d, "hl"))
            cfg.update(telegram_token="t0k", telegram_chat_id="", telegram_commands=False,
                       telegram_chat_from=os.path.join(okx, "telegram_state.json"))
            r = LiveRunner(cfg, source=HyperliquidSource(FakeHL(), cfg), clock=Clock())
            self.assertEqual(r.bot.chat_id, "777")
            self.assertFalse(r.bot.listen)


if __name__ == "__main__":
    unittest.main()
