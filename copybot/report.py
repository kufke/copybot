"""백테스트 결과를 파일(CSV·JSON·그래프)과 한글 요약으로 남긴다."""

from __future__ import annotations

import csv
import json
import os

from .metrics import summarize
from .util import fmt_kst, pct, usd


def write_backtest(result: dict, cfg: dict, out_dir: str) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    s = summarize(result["curve"], cfg["initial_capital"], result["broker"], result["day_starts"])
    s.pop("daily", None)
    s["btc_return"] = result["btc_return"]
    tr = [d["traders_next_day_avg_roi"] for d in result["daily"] if d["traders_next_day_avg_roi"] is not None]
    wr = [d["traders_next_day_win_rate"] for d in result["daily"] if d["traders_next_day_win_rate"] is not None]
    s["followed_traders_next_day_avg_roi"] = sum(tr) / len(tr) if tr else None
    s["followed_traders_next_day_win_rate"] = sum(wr) / len(wr) if wr else None
    s["rank_persistence_avg"] = (sum(result["persistence"]) / len(result["persistence"])
                                 if result["persistence"] else None)
    for k in ("pool_size", "n_traders", "dropped_for_coverage", "position_mismatches", "api_weight"):
        s[k] = result[k]
    s["n_coins"] = len(result["coins"])
    s["settings"] = {k: cfg[k] for k in ("initial_capital", "top_k", "rank_by", "weighting",
                                          "copy_ratio", "max_total_leverage", "max_coin_leverage",
                                          "rebalance_band", "interval_minutes", "taker_fee",
                                          "slippage_bps", "min_account_value", "max_daily_turnover")}

    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1, default=str)
    with open(os.path.join(out_dir, "equity.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time_kst", "equity"])
        for t, v in result["curve"]:
            w.writerow([fmt_kst(t), f"{v:.2f}"])
    with open(os.path.join(out_dir, "daily.csv"), "w", newline="", encoding="utf-8") as f:
        keys = list(result["daily"][0].keys()) if result["daily"] else []
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        for d in result["daily"]:
            w.writerow(d)
    with open(os.path.join(out_dir, "trades.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time_kst", "coin", "qty", "price", "fee", "realized"])
        for x in result["trades"]:
            w.writerow([fmt_kst(x["t"]), x["coin"], f"{x['qty']:.6g}", f"{x['px']:.6g}",
                        f"{x['fee']:.4f}", f"{x['realized']:.4f}"])
    with open(os.path.join(out_dir, "selections.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["day_kst", "rank", "address", "prev_day_pnl", "prev_day_roi", "account_value"])
        for S, sel in zip(result["day_starts"], result["selections"]):
            for c in sel:
                w.writerow([fmt_kst(S), c["rank"], c["address"], f"{c['pnl']:.2f}",
                            f"{c['roi']:.4f}", f"{c['account_value']:.2f}"])
    try:
        _chart(result, cfg, os.path.join(out_dir, "equity.png"))
    except Exception as e:  # 그래프 라이브러리가 없어도 나머지는 정상
        print("[그래프 생략]", e)
    text = summary_text(s)
    with open(os.path.join(out_dir, "summary_ko.txt"), "w", encoding="utf-8") as f:
        f.write(text)
    return s


def summary_text(s: dict) -> str:
    lines = [
        f"■ 백테스트 결과 ({fmt_kst(s['start'])} ~ {fmt_kst(s['end'])}, {s['days']:.0f}일)",
        f"  가상 자금 {usd(s['initial'])} → {usd(s['final'])}  (수익률 {pct(s['return'])})",
        f"  최대 낙폭 {pct(s['max_drawdown'])}, 이긴 날 {s.get('win_days', 0)}/{s.get('n_days', 0)}일",
        f"  수수료 {usd(s.get('fees', 0))}, 매매 {s.get('n_trades', 0)}회, "
        f"하루 회전율 {s.get('turnover_per_day', 0):.1f}배",
    ]
    if s.get("btc_return") is not None:
        lines.append(f"  같은 기간 비트코인 그냥 보유: {pct(s['btc_return'])}")
    if s.get("followed_traders_next_day_avg_roi") is not None:
        lines.append(f"  뽑힌 트레이더들의 '다음 날' 평균 수익률: {pct(s['followed_traders_next_day_avg_roi'])}"
                     f" (다음 날도 수익 낸 비율 {pct(s['followed_traders_next_day_win_rate'], False)})")
    if s.get("rank_persistence_avg") is not None:
        lines.append(f"  어제 수익과 오늘 수익의 순위 상관: {s['rank_persistence_avg']:+.3f}"
                     " (0에 가까우면 '어제 잘한 사람이 오늘도 잘한다'는 근거가 없음)")
    return "\n".join(lines) + "\n"


def _chart(result: dict, cfg: dict, path: str) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from datetime import datetime
    from .util import KST

    init = cfg["initial_capital"]
    xs = [datetime.fromtimestamp(t / 1000, tz=KST) for t, _ in result["curve"]]
    ys = [(v / init - 1) * 100 for _, v in result["curve"]]
    fig, ax = plt.subplots(figsize=(9, 4), dpi=120)
    ax.plot(xs, ys, color="#2a6fdb", lw=1.6, label="copy strategy")
    ax.axhline(0, color="#999", lw=0.8)
    ax.set_ylabel("return (%)")
    ax.grid(alpha=0.25)
    ax.legend(loc="upper left", frameon=False)
    fig.autofmt_xdate()
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
