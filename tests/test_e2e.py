"""전체 흐름 검사: 가짜 거래소·가짜 텔레그램에 실제와 같은 방식으로 접속해 끝까지 돌려 본다."""

import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from copybot.backtest import Backtester  # noqa: E402
from copybot.config import DEFAULTS  # noqa: E402
from copybot.hyperliquid import HyperliquidAPI  # noqa: E402
from copybot.live import LiveRunner  # noqa: E402
from copybot.report import write_backtest  # noqa: E402
from copybot.telegram import TelegramBot  # noqa: E402
from copybot.util import DAY_MS, step_value  # noqa: E402
from mock.servers import FakeExchange, FakeTelegram  # noqa: E402
from mock.synthetic import SyntheticMarket  # noqa: E402

_MARKETS = {}


def market(scenario):
    if scenario not in _MARKETS:
        _MARKETS[scenario] = SyntheticMarket(scenario, days=10, n_traders=400, seed=7)
    return _MARKETS[scenario]


def make_cfg(ex, data_dir, **kw):
    c = dict(DEFAULTS)
    c.update(api_url=ex.url, leaderboard_url=ex.url + "/Mainnet/leaderboard",
             rate_limit_weight_per_min=10 ** 9, data_dir=data_dir)
    c.update(kw)
    return c


def api_for(c):
    return HyperliquidAPI(c["api_url"], c["leaderboard_url"], c["rate_limit_weight_per_min"])


class TestBacktestE2E(unittest.TestCase):
    def test_backtest_against_fake_exchange(self):
        m = market("luck")
        ex = FakeExchange(m)
        try:
            d = tempfile.mkdtemp()
            c = make_cfg(ex, d)
            res = Backtester(c, api_for(c), cache_dir=os.path.join(d, "cache"), log=lambda *a: None) \
                .run(days=5, pool_size=400, end_ms=m.end)
            self.assertEqual(res["position_mismatches"], 0, "체결 기록으로 복원한 포지션이 현재 포지션과 다름")
            self.assertEqual(len(res["usable"]), 5)
            self.assertTrue(all(len(s) == 35 for s in res["usable"]))
            self.assertGreater(len(res["trades"]), 50)
            s = write_backtest(res, c, os.path.join(d, "out"))
            for f in ("summary.json", "equity.csv", "daily.csv", "trades.csv", "selections.csv", "equity.png"):
                self.assertTrue(os.path.exists(os.path.join(d, "out", f)), f)
            self.assertAlmostEqual(s["final"], res["curve"][-1][1])
            # 같은 요청을 다시 하면 저장해 둔 자료(cache)를 써서 거래소에 다시 묻지 않는다
            before = dict(ex.calls)
            Backtester(c, api_for(c), cache_dir=os.path.join(d, "cache"), log=lambda *a: None) \
                .run(days=5, pool_size=400, end_ms=m.end)
            self.assertEqual(before, ex.calls)
        finally:
            ex.stop()


class TestLiveE2E(unittest.TestCase):
    def test_live_matches_backtest(self):
        """두 가지 다른 방법(실시간: 매번 현재 포지션 조회 / 백테스트: 체결 기록으로 복원)이
        같은 결과를 내는지 확인 → 계산이 맞다는 강한 증거."""
        m = market("skill")
        ex = FakeExchange(m)
        try:
            d = tempfile.mkdtemp()
            c = make_cfg(ex, d, max_daily_turnover=1e12, min_account_value=0.0,
                         notify_every_hours=0)
            days = 3
            bt = Backtester(c, api_for(c), None, log=lambda *a: None).run(days=days, pool_size=10 ** 6,
                                                                       end_ms=m.end)
            start = bt["start"]
            clock = {"t": start}
            bot = TelegramBot("", "", "http://x", os.path.join(d, "tg.txt"))
            lr = LiveRunner(c, api_for(c), bot, clock=lambda: clock["t"])
            t = start
            while t < bt["end"]:
                clock["t"] = t
                ex.now = t
                lr.run_once()
                t += c["interval_minutes"] * 60_000
            live_curve = [tuple(x) for x in lr.state["curve"]]
            init = c["initial_capital"]
            diffs = [abs(step_value(live_curve, tt) - v) / init for tt, v in bt["curve"][:-1]]
            self.assertLess(max(diffs), 0.005, f"실시간과 백테스트 차이 최대 {max(diffs):.4f}")
            # 명단도 같아야 함
            sel_live = [set(s["addresses"]) for s in lr.state["selections"]]
            sel_bt = [set(x["address"] for x in s) for s in bt["selections"]]
            self.assertEqual(sel_live, sel_bt)
            self.live_vs_bt = (live_curve[-1][1], step_value(bt["curve"], live_curve[-1][0]))
            print(f"\n  [일치 검사] 실시간 최종 {live_curve[-1][1]:.2f} / 백테스트 "
                  f"{step_value(bt['curve'], live_curve[-1][0]):.2f}, 최대 차이 {max(diffs) * 100:.3f}%p")
        finally:
            ex.stop()

    def test_telegram_flow_and_restart(self):
        m = market("luck")
        ex, tg = FakeExchange(m), FakeTelegram()
        try:
            d = tempfile.mkdtemp()
            c = make_cfg(ex, d, telegram_token=tg.token, telegram_api_url=tg.url, notify_every_hours=1)
            clock = {"t": m.end - 2 * DAY_MS}
            ex.now = clock["t"]
            lr = LiveRunner(c, api_for(c), clock=lambda: clock["t"])
            tg.user_says("/start", chat_id=777)
            info = lr.run_once()
            self.assertTrue(info["reselected"])
            self.assertGreater(len(info["trades"]), 0)
            texts = "\n".join(x["text"] for x in tg.sent)
            self.assertIn("명령어", texts)  # /start 도움말
            self.assertIn("상위 35명 갱신", texts)
            self.assertIn("매매", texts)
            for cmd in ("/status", "/positions", "/traders", "/report", "/pause"):
                tg.user_says(cmd, chat_id=777)
            n0 = len(tg.sent)
            clock["t"] += 15 * 60_000
            ex.now = clock["t"]
            info = lr.run_once()
            replies = "\n".join(x["text"] for x in tg.sent[n0:])
            for kw in ("평가금액", "보유 포지션", "따라 하는 트레이더", "기록이 부족", "멈췄습니다"):
                self.assertIn(kw, replies)
            self.assertEqual(info["trades"], [])  # 일시정지 중엔 매매 안 함
            # 껐다 켜도(재시작) 장부가 이어지는지
            eq_before = lr.equity()
            lr2 = LiveRunner(c, api_for(c), clock=lambda: clock["t"])
            self.assertAlmostEqual(lr2.equity(), eq_before, places=6)
            self.assertEqual(lr2.bot.chat_id, "777")
            self.assertTrue(lr2.state["paused"])
            tg.user_says("/resume", chat_id=777)
            clock["t"] += 15 * 60_000
            ex.now = clock["t"]
            lr2.run_once()
            self.assertFalse(lr2.state["paused"])
        finally:
            ex.stop()
            tg.stop()


if __name__ == "__main__":
    unittest.main()
