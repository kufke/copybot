"""넓은 백테스트(투자 지침 3단계) 검사: 고르기, 따라 하기, 안전장치."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from copybot.guide_backtest import select_day, traits  # noqa: E402
from copybot.util import DAY_MS  # noqa: E402

S = 100 * DAY_MS  # 고르는 날의 시작


def daily_from(pnls, invest=1000.0, end=S):
    """끝나는 날(end) 바로 전까지 하루씩 이어지는 손익 기록. 손익률 = 손익 ÷ 투자금."""
    n = len(pnls)
    return {end - (n - i) * DAY_MS: (p, p / invest) for i, p in enumerate(pnls)}


def trades(n, lever=10.0, start=S - 29 * DAY_MS, inst="BTC-USDT-SWAP"):
    """창 안에서 연 거래 n건 (id, 코인, 크기, 연 시각, 닫은 시각, 레버리지)."""
    step = (S - start) // (n + 1)
    return [[f"t{i}", inst, 0.01, start + i * step, start + i * step + 3_600_000, lever] for i in range(n)]


class TestTraits(unittest.TestCase):
    def test_win_rate_skips_zero_days_and_ignores_future(self):
        d = daily_from([1, 0, -1, 1])
        d[S] = (100.0, 0.1)  # 고르는 날 이후 자료는 보면 안 됨
        tr = traits(d, [], S)
        self.assertEqual(tr["n_days"], 4)
        self.assertAlmostEqual(tr["win"], 2 / 3)
        self.assertAlmostEqual(tr["pf"], 2.0)
        self.assertAlmostEqual(tr["share"], 1.0)
        self.assertAlmostEqual(tr["roi30"], 0.001)
        self.assertAlmostEqual(tr["roi7"], 0.001)
        self.assertAlmostEqual(tr["roi1"], 0.001)
        self.assertAlmostEqual(tr["pnl1"], 1.0)

    def test_trades_counted_only_inside_30_day_window(self):
        iv = trades(6, lever=20.0)
        iv.append(["old", "BTC-USDT-SWAP", 0.01, S - 31 * DAY_MS, S - 30 * DAY_MS, 100.0])
        iv.append(["new", "BTC-USDT-SWAP", 0.01, S + 1000, None, 100.0])
        tr = traits(daily_from([1] * 30), iv, S)
        self.assertAlmostEqual(tr["lev"], 20.0)
        self.assertAlmostEqual(tr["tpd"], 6 / 30)

    def test_leverage_unknown_with_fewer_than_five_trades(self):
        tr = traits(daily_from([1] * 30), trades(4), S)
        self.assertIsNone(tr["lev"])


def steady(n_up=30):
    return [10.0] * n_up


class TestSelectDay(unittest.TestCase):
    def setUp(self):
        self.cfg = {"max_n": 10}
        self.T = {
            "good": {"invest": 1000.0, "daily": daily_from([10, 12, -3] * 10), "intervals": trades(10)},
            "highlev": {"invest": 1000.0, "daily": daily_from([10, 12, -3] * 10), "intervals": trades(10, lever=70.0)},
            "scalper": {"invest": 1000.0, "daily": daily_from([10, 12, -3] * 10), "intervals": trades(105)},
            # 하루 대박(최근 7일 안)에 기댄 사람: 이긴 날 1/30, 가장 큰 하루 ÷ 30일 합 > 1.61 → A3에 걸림
            "lumpy": {"invest": 1000.0, "daily": daily_from([-1] * 25 + [60, -1, -1, -1, -1]), "intervals": trades(10)},
            # 30일은 플러스지만 최근 7일 손해, 어제는 이익 → A6에 걸림, 1번 기준(전날 수익률)에는 들어감
            "slump": {"invest": 1000.0, "daily": daily_from([10] * 23 + [-3] * 6 + [1]), "intervals": trades(10)},
            "small": {"invest": 500.0, "daily": daily_from([10, 12, -3] * 10), "intervals": trades(10)},
        }

    def test_roi30_applies_a4_a5_a3_a6(self):
        self.assertEqual(select_day(self.T, S, "roi30", self.cfg, set()), ["good"])

    def test_sharpe30_skips_a3_but_applies_a6(self):
        got = select_day(self.T, S, "sharpe30", self.cfg, set())
        self.assertEqual(set(got), {"good", "lumpy"})

    def test_day_basis_applies_only_a4_a5(self):
        got = select_day(self.T, S, "day", self.cfg, set())
        self.assertIn("slump", got)
        self.assertNotIn("highlev", got)
        self.assertNotIn("scalper", got)
        self.assertNotIn("small", got)

    def test_exclude_removes_trader(self):
        self.assertEqual(select_day(self.T, S, "roi30", self.cfg, {"good"}), [])

    def test_filters_apply_inside_top_30_then_cut_to_max_n(self):
        T = {f"p{i:02d}": {"invest": 1000.0, "daily": daily_from([40 - i] * 30), "intervals": trades(10)}
             for i in range(40)}
        T["p00"]["intervals"] = trades(10, lever=70.0)  # 1등은 A4에 걸림
        got = select_day(T, S, "roi30", {"max_n": 10}, set())
        self.assertEqual(got, [f"p{i:02d}" for i in range(1, 11)])

    def test_only_top_30_are_candidates(self):
        T = {f"p{i:02d}": {"invest": 1000.0, "daily": daily_from([40 - i] * 30), "intervals": trades(10, lever=70.0)}
             for i in range(30)}
        T["p30"] = {"invest": 1000.0, "daily": daily_from([5] * 30), "intervals": trades(10)}  # 31등은 후보가 아님
        self.assertEqual(select_day(T, S, "roi30", {"max_n": 10}, set()), [])

    def test_base_now_ranks_by_yesterday_amount_without_filters(self):
        T = {"rich": {"invest": 100000.0, "daily": daily_from([500.0] * 30, invest=100000.0), "intervals": trades(10, lever=70.0)},
             "lev": {"invest": 1000.0, "daily": daily_from([10.0] * 30), "intervals": trades(105, lever=70.0)},
             "tiny": {"invest": 500.0, "daily": daily_from([20.0] * 30, invest=500.0), "intervals": trades(10)},
             "loss": {"invest": 1000.0, "daily": daily_from([10.0] * 29 + [-1.0]), "intervals": trades(10)}}
        self.assertEqual(select_day(T, S, "base_now", {}, set()), ["rich", "lev"])


if __name__ == "__main__":
    unittest.main()
