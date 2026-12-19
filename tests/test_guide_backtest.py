"""넓은 백테스트(투자 지침 3단계) 검사: 고르기, 따라 하기, 안전장치."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from copybot.guide_backtest import (Guards, daily_returns, only_reduce, select_day, sharpe, simulate,  # noqa: E402
                                    today_pnl, traits, trend_mult, vol_scale)
from copybot.util import DAY_MS  # noqa: E402

S = 100 * DAY_MS  # 고르는 날의 시작


def daily_from(pnls, invest=1000.0, end=S):
    """끝나는 날(end) 바로 전까지 하루씩 이어지는 손익 기록. 손익률 = 손익 ÷ 투자금."""
    n = len(pnls)
    return {end - (n - i) * DAY_MS: (p, p / invest) for i, p in enumerate(pnls)}


def trades(n, lever=10.0, start=S - 29 * DAY_MS, inst="BTC-USDT-SWAP", hold_h=4.0):
    """창 안에서 연 거래 n건 (id, 코인, 크기, 연 시각, 닫은 시각, 레버리지). 기본 보유 4시간(A5 통과)."""
    step = (S - start) // (n + 1)
    return [[f"t{i}", inst, 0.01, start + i * step, start + i * step + int(hold_h * 3_600_000), lever] for i in range(n)]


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
            "scalper": {"invest": 1000.0, "daily": daily_from([10, 12, -3] * 10), "intervals": trades(105, hold_h=0.5)},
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
             "lev": {"invest": 1000.0, "daily": daily_from([10.0] * 30), "intervals": trades(105, lever=70.0, hold_h=0.5)},
             "tiny": {"invest": 500.0, "daily": daily_from([20.0] * 30, invest=500.0), "intervals": trades(10)},
             "loss": {"invest": 1000.0, "daily": daily_from([10.0] * 29 + [-1.0]), "intervals": trades(10)}}
        self.assertEqual(select_day(T, S, "base_now", {}, set()), ["rich", "lev"])


# ── 따라 하기 시뮬레이션 ──
S0 = 200 * DAY_MS
STEP = 5 * 60_000
BTC = "BTC-USDT-SWAP"


def flat_prices(insts=(BTC,), px=100.0, days=4):
    t0 = S0 - DAY_MS
    n = (days + 1) * DAY_MS // STEP
    return {i: (t0, STEP, [px] * n) for i in insts}


def trader(yesterday, invest=1000.0, extra=()):
    """yesterday: {하루 시작 ms: 손익}. 지난 30일에 레버리지 10배 거래 6건(A4·A5 통과) + extra 거래."""
    daily = {t: (p, p / invest) for t, p in yesterday.items()}
    old = [[f"o{i}", BTC, 0.01, S0 - (20 - i) * DAY_MS, S0 - (20 - i) * DAY_MS + 4 * 3_600_000, 10.0] for i in range(6)]
    return {"invest": invest, "daily": daily, "intervals": old + [list(x) for x in extra]}


def run(traders, days, cfg, prices=None):
    data = {"traders": traders, "days": days, "btc_daily": []}
    c = {"basis": "day", "follow": "cut", "slot": 0.1}
    c.update(cfg)
    return simulate(data, prices or flat_prices(), c)


def exposure_at(res, t):
    return dict(res["exposure"])[t]


class TestSimulate(unittest.TestCase):
    def test_one_times_leverage_trader_becomes_one_tenth_of_account(self):
        a = trader({S0 - DAY_MS: 10.0}, extra=[["n1", BTC, 10.0, S0 + 600_000, None, 10.0]])  # 100×10 = 투자금의 1배
        res = run({"a": a}, [S0], {})
        self.assertAlmostEqual(exposure_at(res, S0 + DAY_MS - STEP), 0.1, delta=0.003)

    def test_trade_opened_before_listing_is_not_followed(self):
        a = trader({S0 - DAY_MS: 10.0}, extra=[["n1", BTC, 10.0, S0 - 3_600_000, None, 10.0]])
        res = run({"a": a}, [S0], {})
        self.assertEqual(res["broker"].positions, {})

    def _two_day_case(self):
        S1 = S0 + DAY_MS
        # a: 첫날 뽑히고 둘째 날 빠짐. 첫날 연 거래는 둘째 날 6시간 뒤 닫힘, 둘째 날 새로 연 거래도 있음
        a = trader({S0 - DAY_MS: 10.0, S0: -5.0}, extra=[["a1", BTC, 10.0, S0 + 3_600_000, S1 + 6 * 3_600_000, 10.0],
                                                         ["a2", BTC, 10.0, S1 + 3_600_000, None, 10.0]])
        # b: 둘째 날만 뽑힘, 둘째 날 2시간 뒤 거래를 엶
        b = trader({S0 - DAY_MS: -5.0, S0: 20.0}, extra=[["b1", "ETH-USDT-SWAP", 10.0, S1 + 2 * 3_600_000, None, 10.0]])
        return S1, {"a": a, "b": b}

    def test_cut_sells_dropped_traders_share_immediately(self):
        S1, T = self._two_day_case()
        res = run(T, [S0, S1], {"follow": "cut", "max_n": 1}, flat_prices((BTC, "ETH-USDT-SWAP")))
        self.assertEqual(res["broker"].positions.get(BTC), None)
        self.assertAlmostEqual(exposure_at(res, S1 + 3 * 3_600_000), 0.1, delta=0.003)  # b의 ETH만

    def test_track_keeps_open_trade_until_trader_closes_and_holds_the_slot(self):
        S1, T = self._two_day_case()
        res = run(T, [S0, S1], {"follow": "track", "max_n": 1}, flat_prices((BTC, "ETH-USDT-SWAP")))
        # 둘째 날 3시간: a1(BTC)은 계속 들고 있고, 자리가 1개뿐이라 b는 아직 못 들어옴, a2는 빠진 뒤 연 거래라 안 따라 함
        self.assertAlmostEqual(exposure_at(res, S1 + 3 * 3_600_000), 0.1, delta=0.003)
        self.assertEqual(set(res["broker"].positions), set())  # a1이 닫힌 뒤 남는 것 없음 (b는 다음 날부터)

    def test_day_with_nobody_selected_makes_no_trades(self):
        a = trader({S0 - DAY_MS: -10.0}, extra=[["n1", BTC, 10.0, S0 + 600_000, None, 10.0]])
        res = run({"a": a}, [S0], {})
        self.assertEqual(res["broker"].n_trades, 0)
        self.assertEqual(res["metrics"]["zero_days"], 1)

    def test_coin_without_prices_is_skipped(self):
        a = trader({S0 - DAY_MS: 10.0}, extra=[["x1", "XYZ-USDT-SWAP", 10.0, S0 + 600_000, None, 10.0],
                                                ["n1", BTC, 10.0, S0 + 600_000, None, 10.0]])
        res = run({"a": a}, [S0], {})
        self.assertEqual(set(res["broker"].positions), {BTC})

    def test_long_and_short_of_same_coin_cancel_out(self):
        a = trader({S0 - DAY_MS: 10.0}, extra=[["l", BTC, 10.0, S0 + 600_000, None, 10.0],
                                                ["s", BTC, -10.0, S0 + 600_000, None, 10.0]])
        res = run({"a": a}, [S0], {})
        self.assertEqual(res["broker"].positions, {})

    def test_baseline_splits_equally_among_all(self):
        a = trader({S0 - DAY_MS: 10.0}, extra=[["n1", BTC, 10.0, S0 + 600_000, None, 10.0]])
        b = trader({S0 - DAY_MS: 5.0})
        res = run({"a": a, "b": b}, [S0], {"basis": "base_now", "slot": None})
        self.assertAlmostEqual(exposure_at(res, S0 + DAY_MS - STEP), 0.5, delta=0.003)


# ── 안전장치 ──
H = 3_600_000


class TestSafety(unittest.TestCase):
    def test_b3_closes_trade_after_5pct_adverse_move_and_does_not_rebuy(self):
        t0, n = S0 - DAY_MS, 3 * DAY_MS // STEP
        px = [100.0] * n
        for k in range(n):
            t = t0 + k * STEP
            if S0 + 2 * H <= t < S0 + 4 * H:
                px[k] = 94.0  # 6% 하락
        prices = {BTC: (t0, STEP, px)}
        a = trader({S0 - DAY_MS: 10.0}, extra=[["n1", BTC, 10.0, S0 + 600_000, None, 10.0]])
        on = run({"a": a}, [S0], {"B3": True}, prices)
        off = run({"a": a}, [S0], {}, prices)
        self.assertEqual(exposure_at(on, S0 + 5 * H), 0.0)
        self.assertAlmostEqual(exposure_at(off, S0 + 5 * H), 0.1, delta=0.003)

    def test_pause_only_lets_positions_shrink(self):
        sizes, mids = {BTC: 10.0}, {BTC: 100.0, "ETH-USDT-SWAP": 10.0}
        self.assertEqual(only_reduce({BTC: 2000.0, "ETH-USDT-SWAP": 500.0}, sizes, mids), {BTC: 1000.0})
        self.assertEqual(only_reduce({BTC: 400.0}, sizes, mids), {BTC: 400.0})
        self.assertEqual(only_reduce({BTC: -500.0}, sizes, mids), {})

    def test_b1_pauses_12h_after_20pct_drop_within_48h(self):
        g = Guards({"B1": True})
        g.on_equity(0, 10000.0)
        g.on_equity(H, 7900.0)
        self.assertTrue(g.paused(H + 1))
        self.assertFalse(g.paused(13 * H + 1))

    def test_b1_ignores_peak_older_than_48h(self):
        g = Guards({"B1": True})
        g.on_equity(0, 10000.0)
        g.on_equity(49 * H, 7900.0)
        self.assertFalse(g.paused(49 * H + 1))

    def test_b2_pauses_4h_after_four_losing_closes_in_24h(self):
        g = Guards({"B2": True})
        for k in range(3):
            g.on_close(k * H, -1.0)
        g.on_close(3 * H, 5.0)  # 이익으로 끝난 건 안 셈
        self.assertFalse(g.paused(3 * H + 1))
        g.on_close(4 * H, -1.0)
        self.assertTrue(g.paused(4 * H + 1))
        self.assertFalse(g.paused(8 * H + 1))

    def test_vol_scale_shrinks_when_recent_swings_grow(self):
        closes, c = [], 100.0
        for k in range(120):
            c *= 1.01 if k % 2 else 0.99
            closes.append(c)
        calm = list(closes)
        for k in range(7):
            c *= 1.04 if k % 2 else 0.96
            closes.append(c)
        self.assertAlmostEqual(vol_scale(calm), 1.0)
        self.assertLess(vol_scale(closes), 0.6)
        self.assertGreater(vol_scale(closes), 0.3)
        self.assertEqual(vol_scale(closes[:50]), 1.0)  # 자료가 모자라면 그대로

    def test_trend_mult_needs_more_than_half_percent(self):
        closes = [100.0] * 20
        self.assertEqual(trend_mult(closes, 100.6), 1)
        self.assertEqual(trend_mult(closes, 100.4), 0)
        self.assertEqual(trend_mult(closes, 99.4), -1)
        self.assertEqual(trend_mult(closes[:10], 120.0), 0)

    def test_c1_scales_long_up_in_uptrend(self):
        a = trader({S0 - DAY_MS: 10.0}, extra=[["n1", BTC, 10.0, S0 + 600_000, None, 10.0]])
        data = {"traders": {"a": a}, "days": [S0], "btc_daily": [[S0 - (k + 1) * DAY_MS, 90.0] for k in range(30)]}
        res = simulate(data, flat_prices(), {"basis": "day", "C1": True})
        self.assertAlmostEqual(exposure_at(res, S0 + DAY_MS - STEP), 0.15, delta=0.003)


class TestTraderCap(unittest.TestCase):
    def test_trader_exposure_capped_at_one_times_invest(self):
        # 투자금 1,000에 5,000어치(5배) 롱 → 상한 1배면 우리 노출은 0.1배 (없으면 0.5배)
        a = trader({S0 - DAY_MS: 10.0}, extra=[["n1", BTC, 50.0, S0 + 600_000, None, 10.0]])
        capped = run({"a": a}, [S0], {"trader_cap": 1.0})
        free = run({"a": a}, [S0], {})
        self.assertAlmostEqual(exposure_at(capped, S0 + DAY_MS - STEP), 0.1, delta=0.003)
        self.assertAlmostEqual(exposure_at(free, S0 + DAY_MS - STEP), 0.5, delta=0.005)

    def test_trader_cap_keeps_small_positions_unchanged(self):
        a = trader({S0 - DAY_MS: 10.0}, extra=[["n1", BTC, 5.0, S0 + 600_000, None, 10.0]])  # 0.5배
        res = run({"a": a}, [S0], {"trader_cap": 1.0})
        self.assertAlmostEqual(exposure_at(res, S0 + DAY_MS - STEP), 0.05, delta=0.003)


# ── 금일 기준 (하루 중 30분마다 고르기) ──
M3 = 3 * 60_000


def path_prices(paths, days=2):
    """paths: {코인: 함수(t) → 가격}. 3분 간격 시세."""
    t0 = S0 - DAY_MS
    n = (days + 1) * DAY_MS // M3
    return {i: (t0, M3, [f(t0 + k * M3) for k in range(n)]) for i, f in paths.items()}


class TestTodayPnl(unittest.TestCase):
    def test_counts_only_moves_since_day_start(self):
        prices = path_prices({BTC: lambda t: 100.0 if t < S0 else 110.0 if t < S0 + 2 * H else 120.0})
        ivs = [["held", BTC, 1.0, S0 - H, None, 10.0],                 # 새벽 1시 전부터 들고 있음: 100 → 지금
               ["closed", BTC, 1.0, S0 + H, S0 + 2 * H + M3, 10.0],     # 오늘 열고 닫음: 110 → 120
               ["old", BTC, 1.0, S0 - 3 * H, S0 - H, 10.0],             # 어제 닫음: 안 셈
               ["later", BTC, 1.0, S0 + 5 * H, None, 10.0]]             # 아직 안 열림: 안 셈
        self.assertAlmostEqual(today_pnl(ivs, S0 + 4 * H, S0, prices), 10.0 + 10.0)  # 새벽 1시 가격 110 기준


class TestIntraday(unittest.TestCase):
    def _case(self):
        # a는 X를, b는 Y를 새벽 1시 전부터 들고 있음. X는 새벽에 오르고, Y는 오후에 더 크게 오름
        X, Y = "X-USDT-SWAP", "Y-USDT-SWAP"
        prices = path_prices({X: lambda t: 100.0 + (5.0 if t >= S0 + 6 * 60_000 else 0.0),
                              Y: lambda t: 100.0 + (20.0 if t >= S0 + 10 * H else 0.0),
                              BTC: lambda t: 100.0})
        a = trader({}, extra=[["ax", X, 10.0, S0 - H, None, 10.0]])
        b = trader({}, extra=[["by", Y, 10.0, S0 - H, None, 10.0]])
        return {"a": a, "b": b}, prices

    def test_amount_basis_reselects_every_30_minutes(self):
        T, prices = self._case()
        res = run(T, [S0], {"basis": "intraday_amt", "slot": None, "base_top": 1, "step_ms": M3}, prices)
        picks = dict(res["picks"])
        self.assertEqual(picks[S0], [])                 # 새벽 1시: 모두 0이라 비어 있음
        self.assertEqual(picks[S0 + 6 * 60_000], ["a"])  # 비어 있으면 확인할 때마다 다시 고름
        self.assertNotIn(S0 + 9 * 60_000, picks)        # 찬 뒤에는 30분마다
        self.assertIn(S0 + 36 * 60_000, picks)
        later = [v for t, v in res["picks"] if t >= S0 + 10 * H]
        self.assertEqual(later[0], ["b"])

    def test_roi_basis_ranks_by_pnl_over_invest_and_applies_a4(self):
        T, prices = self._case()
        T["b"]["invest"] = 100.0  # 같은 시각에 b가 더 높은 수익률
        T["c"] = trader({}, extra=[["cx", "X-USDT-SWAP", 10.0, S0 - H, None, 70.0]] +
                        [[f"h{i}", BTC, 0.01, S0 - (30 - i) * DAY_MS + H, S0 - (30 - i) * DAY_MS + 2 * H, 100.0] for i in range(30)],
                        invest=10.0)  # 수익률은 가장 높지만 평균 레버리지가 64배를 넘음 → A4에 걸림
        res = run(T, [S0], {"basis": "intraday_roi", "min_invest": 10.0, "step_ms": M3}, prices)
        late = [v for t, v in res["picks"] if t >= S0 + 11 * H][0]
        self.assertEqual(late, ["b", "a"])


# ── A5: 포지션을 들고 있는 시간 (사용자 결정 12/19 17:17·17:20) ──
class TestA5Holding(unittest.TestCase):
    def _iv(self, hours, n=6):
        start = S - 20 * DAY_MS
        return [[f"h{i}", BTC, 0.01, start + i * DAY_MS, start + i * DAY_MS + int(hours * H), 10.0] for i in range(n)]

    def test_hold_is_median_hours_of_trades_closed_before_day_start(self):
        iv = self._iv(2.0)
        iv.append(["late", BTC, 0.01, S - H, S + 50 * H, 10.0])  # 고르는 날 이후에 닫힘 → 안 셈 (미래 정보)
        self.assertAlmostEqual(traits(daily_from([1] * 30), iv, S)["hold"], 2.0)

    def test_hold_unknown_with_fewer_than_five_closed_trades(self):
        self.assertIsNone(traits(daily_from([1] * 30), self._iv(5.0, n=4), S)["hold"])

    def test_a5_drops_traders_holding_under_three_hours(self):
        T = {"fast": {"invest": 1000.0, "daily": daily_from([10.0] * 30), "intervals": self._iv(2.5)},
             "slow": {"invest": 1000.0, "daily": daily_from([5.0] * 30), "intervals": self._iv(4.0)},
             "unknown": {"invest": 1000.0, "daily": daily_from([8.0] * 30), "intervals": self._iv(4.0, n=4)}}
        self.assertEqual(select_day(T, S, "sharpe30", {}, set()), [])  # 하루 손익이 일정해 흔들림 0 → 점수 없음
        self.assertEqual(select_day(T, S, "day", {}, set()), ["slow"])

    def test_old_count_rule_still_available_for_past_runs(self):
        T = {"fast": {"invest": 1000.0, "daily": daily_from([10.0] * 30), "intervals": self._iv(2.5)}}
        self.assertEqual(select_day(T, S, "day", {"a5_mode": "count"}, set()), ["fast"])


# ── 새 틀 (사용자 결정 12/19 19:24): 거르기를 켜고 끄기, 전날 기준도 30분마다, 살아남은 전부 똑같이 나누기 ──
class TestFiltersSetting(unittest.TestCase):
    setUp = TestSelectDay.setUp

    def test_only_chosen_filters_apply(self):
        got = select_day(self.T, S, "sharpe30", {"max_n": None, "filters": ("A6",)}, set())
        self.assertIn("highlev", got)    # A4 꺼짐
        self.assertIn("scalper", got)    # A5 꺼짐
        self.assertNotIn("slump", got)   # A6 켜짐
        self.assertNotIn("small", got)   # 투자금 1,000 미만은 늘 제외

    def test_no_filters_keeps_everyone_in_top_group(self):
        got = select_day(self.T, S, "sharpe30", {"max_n": None, "filters": ()}, set())
        self.assertEqual(set(got), {"good", "highlev", "scalper", "lumpy", "slump"})


class TestIntradayFiltersSetting(unittest.TestCase):
    _case = TestIntraday._case

    def test_intraday_uses_chosen_filters(self):
        T, prices = self._case()
        T["c"] = trader({}, extra=[["cx", "X-USDT-SWAP", 10.0, S0 - H, None, 70.0]] +
                        [[f"h{i}", BTC, 0.01, S0 - (30 - i) * DAY_MS + H, S0 - (30 - i) * DAY_MS + 5 * H, 100.0] for i in range(30)],
                        invest=10.0)  # 레버리지 100배라 A4를 켜면 빠짐
        cfg = {"basis": "intraday_roi", "min_invest": 10.0, "step_ms": M3}
        off = run(T, [S0], dict(cfg, filters=()), prices)
        on = run(T, [S0], dict(cfg, filters=("A4",)), prices)
        late = lambda res: [v for t, v in res["picks"] if t >= S0 + 11 * H][0]
        self.assertIn("c", late(off))
        self.assertNotIn("c", late(on))


class TestDayReselect(unittest.TestCase):
    def test_day_basis_rechecks_every_30_minutes_when_asked(self):
        a = trader({S0 - DAY_MS: 10.0})
        once = run({"a": a}, [S0], {"step_ms": M3}, path_prices({BTC: lambda t: 100.0}))
        often = run({"a": a}, [S0], {"step_ms": M3, "reselect_day": True}, path_prices({BTC: lambda t: 100.0}))
        self.assertEqual(len(once["picks"]), 1)
        self.assertEqual(len(often["picks"]), 48)

    def test_track_slot_freed_mid_day_is_refilled_at_next_check(self):
        S1 = S0 + DAY_MS
        a = trader({S0 - DAY_MS: 10.0, S0: -5.0}, extra=[["a1", BTC, 10.0, S0 + H, S1 + 6 * H, 10.0]])
        b = trader({S0 - DAY_MS: -5.0, S0: 20.0}, extra=[["b1", "ETH-USDT-SWAP", 10.0, S1 + 8 * H, None, 10.0]])
        prices = path_prices({BTC: lambda t: 100.0, "ETH-USDT-SWAP": lambda t: 100.0}, days=3)
        cfg = {"follow": "track", "max_n": 1, "step_ms": M3}
        daily = run({"a": a, "b": b}, [S0, S1], cfg, prices)
        often = run({"a": a, "b": b}, [S0, S1], dict(cfg, reselect_day=True), prices)
        self.assertAlmostEqual(exposure_at(daily, S1 + 9 * H), 0.0)                 # 자리는 다음 날에야 남
        self.assertAlmostEqual(exposure_at(often, S1 + 9 * H), 0.1, delta=0.003)   # a1이 닫힌 뒤 30분 안에 b가 들어옴


class TestEqualSplit(unittest.TestCase):
    def test_tracked_trader_counts_as_a_seat_when_splitting_equally(self):
        S1 = S0 + DAY_MS
        a = trader({S0 - DAY_MS: 10.0, S0: -5.0}, extra=[["a1", BTC, 10.0, S0 + H, S1 + 6 * H, 10.0]])
        b = trader({S0 - DAY_MS: -5.0, S0: 20.0}, extra=[["b1", "ETH-USDT-SWAP", 10.0, S1 + 2 * H, None, 10.0]])
        prices = flat_prices((BTC, "ETH-USDT-SWAP"))
        res = run({"a": a, "b": b}, [S0, S1], {"follow": "track", "max_n": None, "slot": None}, prices)
        # 둘째 날 3시간: b(명단)와 a(끝까지 추적 중)가 자리를 하나씩 → 한 사람 2분의 1씩, 각자 투자금의 1배 → 합 1배
        self.assertAlmostEqual(exposure_at(res, S1 + 3 * H), 1.0, delta=0.01)


class TestSharpe(unittest.TestCase):
    def test_daily_returns_use_day_starts_and_sharpe_is_mean_over_swing(self):
        days = [0, DAY_MS, 2 * DAY_MS]
        curve = [(0, 10000.0), (DAY_MS // 2, 10500.0), (DAY_MS, 11000.0), (2 * DAY_MS, 9900.0), (3 * DAY_MS - 1, 10890.0)]
        rets = daily_returns(curve, days, 10000.0)
        self.assertEqual([round(r, 4) for r in rets], [0.1, -0.1, 0.1])
        m = (0.1 - 0.1 + 0.1) / 3
        sd = (((0.1 - m) ** 2 * 2 + (-0.1 - m) ** 2) / 3) ** 0.5
        self.assertAlmostEqual(sharpe(rets), m / sd)
        self.assertEqual(sharpe([0.0, 0.0]), 0.0)


if __name__ == "__main__":
    unittest.main()


# ── 앞쪽 30일 확인 (사용자 동의 12/19 20:42): 기록이 9/21부터라 A6은 7일 기록이 쌓인 사람부터 ──
class TestA6MinDays(unittest.TestCase):
    def test_a6_waits_until_seven_days_of_record_when_asked(self):
        T = {"new": {"invest": 1000.0, "daily": daily_from([-5.0, -5.0, 1.0]), "intervals": trades(10)}}
        self.assertEqual(select_day(T, S, "day", {"filters": ("A6",)}, set()), [])            # 3일 합 −0.9% → A6에 걸림
        self.assertEqual(select_day(T, S, "day", {"filters": ("A6",), "a6_min_days": 7}, set()), ["new"])
        T["old"] = {"invest": 1000.0, "daily": daily_from([1.0] * 23 + [-5.0] * 6 + [1.0]), "intervals": trades(10)}
        self.assertNotIn("old", select_day(T, S, "day", {"filters": ("A6",), "a6_min_days": 7}, set()))  # 7일 다 있으면 그대로 적용
