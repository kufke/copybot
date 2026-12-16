"""추세 필터(우리만의 안전장치) 검사."""
import os, sys, tempfile, unittest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, "tests"))
from copybot.trend import ma_trend, combine, multiplier, apply_trend  # noqa: E402
from copybot.live import LiveRunner  # noqa: E402
from copybot.sources import OKXSource  # noqa: E402
from copybot.telegram import TelegramBot  # noqa: E402
from test_okx import FakeOKX, cfg, sp  # noqa: E402

class TestTrendRules(unittest.TestCase):
    def test_ma_trend(self):
        closes = [100.0] * 20
        self.assertEqual(ma_trend(closes, 101.0), 1)
        self.assertEqual(ma_trend(closes, 99.0), -1)
        self.assertEqual(ma_trend(closes, 100.3), 0)  # 0.5% 안쪽은 애매
        self.assertEqual(ma_trend(closes[:5], 120.0), 0)  # 자료 부족

    def test_combine_and_multiplier(self):
        self.assertEqual(combine(-1, 0), -1)
        self.assertEqual(combine(1, -1), 0)
        self.assertEqual(combine(1, 1), 1)
        c = cfg()
        self.assertEqual(multiplier(2.0, 1, c), 1.5)   # 매수 + 상승
        self.assertEqual(multiplier(-2.0, 1, c), 0.5)  # 공매도 + 상승
        self.assertEqual(multiplier(-2.0, -1, c), 1.5)
        self.assertEqual(multiplier(2.0, 0, c), 1.0)

    def test_apply_trend_keeps_original(self):
        st = {"A": {"account_value": 1.0, "positions": {"X": {"size": 2.0}, "Y": {"size": -1.0}}}}
        out = apply_trend(st, {"X": 1, "Y": 1}, cfg())
        self.assertEqual(out["A"]["positions"]["X"]["size"], 3.0)
        self.assertEqual(out["A"]["positions"]["Y"]["size"], -0.5)
        self.assertEqual(st["A"]["positions"]["X"]["size"], 2.0)

class FakeOKXTrend(FakeOKX):
    def __init__(self, day0, closes):
        super().__init__(day0)
        self.closes = closes
    def recent_closes(self, inst, bar="4H", limit=40):
        return list(self.closes.get(inst, []))

class TestShadowAccount(unittest.TestCase):
    def test_filter_account_scales_and_base_unchanged(self):
        day0 = 1_797_264_000_000
        # BTC 하락 추세(가격 40000 < 평균 42000), ETH도 하락(2000 < 2100)
        fake = FakeOKXTrend(day0, {"BTC-USDT-SWAP": [42000.0] * 25, "ETH-USDT-SWAP": [2100.0] * 25})
        d = tempfile.mkdtemp()
        c = cfg(top_k=5, data_dir=d, notify_every_hours=0, trend_shadow=True, rebalance_band=0.0001,
                max_coin_leverage=10, max_total_leverage=10)
        clock = {"t": day0 + 3_600_000}
        bot = TelegramBot("", "", "http://x", os.path.join(d, "tg.txt"))
        lr = LiveRunner(c, bot=bot, clock=lambda: clock["t"], source=OKXSource(fake, c, log=lambda *a: None))
        info = lr.run_once()
        self.assertEqual(info["trends"]["BTC-USDT-SWAP"], -1)
        base = lr.broker.positions; filt = lr.broker_f.positions
        # A의 BTC 매수는 하락 추세와 반대 → 0.5배, B의 ETH 공매도는 하락과 같은 방향 → 1.5배
        self.assertAlmostEqual(filt["BTC-USDT-SWAP"]["size"] / base["BTC-USDT-SWAP"]["size"], 0.5, places=2)
        self.assertAlmostEqual(filt["ETH-USDT-SWAP"]["size"] / base["ETH-USDT-SWAP"]["size"], 1.5, places=2)
        self.assertTrue(os.path.exists(os.path.join(d, "equity_filter.csv")))
        # 다시 켜도 필터 계좌가 이어짐
        lr2 = LiveRunner(c, bot=bot, clock=lambda: clock["t"], source=OKXSource(fake, c, log=lambda *a: None))
        self.assertAlmostEqual(lr2.broker_f.positions["ETH-USDT-SWAP"]["size"], filt["ETH-USDT-SWAP"]["size"])
        self.assertIn("추세 필터 계좌", lr2.status_text())

    def test_filter_off_by_default(self):
        d = tempfile.mkdtemp()
        lr = LiveRunner(cfg(data_dir=d), bot=TelegramBot("", "", "http://x", os.path.join(d, "t.txt")),
                        source=OKXSource(FakeOKX(1_797_264_000_000), cfg(), log=lambda *a: None))
        self.assertIsNone(lr.broker_f)

if __name__ == "__main__":
    unittest.main()
