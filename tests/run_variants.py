"""설정별 비교 실험(가상 시장). 실행: python tests/run_variants.py"""
import contextlib, io, json, os, sys, tempfile, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); sys.path.insert(0, os.path.join(ROOT, "tests"))
from copybot.backtest import Backtester
from copybot.config import DEFAULTS
from copybot.hyperliquid import HyperliquidAPI
from copybot.metrics import summarize
from mock.servers import FakeExchange
from mock.synthetic import SyntheticMarket

VARIANTS = {
    "A_basic": {},  # 요청하신 그대로: 당일 상위 35명, 15분마다, 1% 차이면 매매
    "B_lowfee": {"interval_minutes": 60, "rebalance_band": 0.03},
    "C_week_lowfee": {"interval_minutes": 60, "rebalance_band": 0.03, "rank_window": "week"},
    "D_week_lowfee_cap5": {"interval_minutes": 60, "rebalance_band": 0.03, "rank_window": "week",
                           "max_trader_leverage": 5},
}
out = []
t0 = time.time()
for sc in ("luck", "skill"):
    for seed in (1, 2, 3, 4, 5):
        m = SyntheticMarket(sc, days=16, n_traders=400, seed=seed)
        ex = FakeExchange(m)
        try:
            for name, over in VARIANTS.items():
                c = dict(DEFAULTS); c.update(api_url=ex.url, leaderboard_url=ex.url + "/Mainnet/leaderboard",
                                            rate_limit_weight_per_min=10**9, data_dir=tempfile.mkdtemp()); c.update(over)
                api = HyperliquidAPI(c["api_url"], c["leaderboard_url"], 10**9)
                with contextlib.redirect_stdout(io.StringIO()):
                    r = Backtester(c, api, None, log=lambda *a: None).run(days=8, pool_size=400, end_ms=m.end)
                s = summarize(r["curve"], c["initial_capital"], r["broker"], r["day_starts"])
                nd = [d["traders_next_day_avg_roi"] for d in r["daily"] if d["traders_next_day_avg_roi"] is not None]
                kinds = {}
                for sel in r["usable"]:
                    for x in sel:
                        k = m.traders[x["address"]].kind; kinds[k] = kinds.get(k, 0) + 1
                tot = sum(kinds.values()) or 1
                row = {"scenario": sc, "seed": seed, "variant": name, "return": s["return"],
                       "mdd": s["max_drawdown"], "fees_pct": s["fees"] / c["initial_capital"],
                       "turnover_per_day": s["turnover_per_day"], "win_days": s.get("win_days"),
                       "n_days": s.get("n_days"), "followed_next_day_roi": sum(nd) / max(1, len(nd)),
                       "skilled_share": (kinds.get("skilled", 0) + kinds.get("trend", 0)) / tot,
                       "gambler_share": kinds.get("gambler", 0) / tot,
                       "persistence": sum(r["persistence"]) / max(1, len(r["persistence"])),
                       "curve": [(t, v) for t, v in r["curve"][::4]]}
                out.append(row)
                print(f"{sc:5s} s{seed} {name:18s} 수익률 {row['return']*100:+7.2f}%  낙폭 {row['mdd']*100:6.2f}%  "
                      f"수수료 {row['fees_pct']*100:5.2f}%  회전 {row['turnover_per_day']:5.1f}배/일  "
                      f"실력파비중 {row['skilled_share']*100:4.1f}%  도박형 {row['gambler_share']*100:4.1f}%", flush=True)
        finally:
            ex.stop()
os.makedirs(os.path.join(ROOT, "data", "simulation"), exist_ok=True)
json.dump(out, open(os.path.join(ROOT, "data", "simulation", "variants.json"), "w"))
print(f"완료 {time.time()-t0:.0f}초")
