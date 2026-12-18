#!/usr/bin/env python3
"""카피 모의투자 봇 실행 파일.

사용법(터미널에서):
  python run.py check                 # 거래소·텔레그램 연결 확인
  python run.py backtest --days 7     # 지난 7일 실제 기록으로 되돌려 보기
  python run.py live                  # 실시간 모의투자 시작(계속 실행, Ctrl+C로 종료)
  python run.py live --once           # 한 번만 실행(예약 실행용)
  python run.py status                # 현재 모의 계좌 상태 보기
  python run.py snapshot --config config_okx.json   # OKX 리드 트레이더 전체 기록 하루치 저장(매매 없음)
  python run.py reset                 # 모의 계좌 처음부터 다시
  python run.py live --config config_okx.json   # OKX 리드 트레이더 따라 하기(5분 간격)
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from copybot.backtest import Backtester  # noqa: E402
from copybot.okx_backtest import OKXBacktester  # noqa: E402
from copybot.sources import make_source  # noqa: E402
from copybot.config import load_config  # noqa: E402
from copybot.hyperliquid import HyperliquidAPI  # noqa: E402
from copybot.live import LiveRunner  # noqa: E402
from copybot.report import write_backtest  # noqa: E402
from copybot.telegram import TelegramBot  # noqa: E402
from copybot.util import fmt_kst, now_ms  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="당일 수익 상위 트레이더 카피 모의투자")
    ap.add_argument("command", choices=["check", "backtest", "live", "status", "reset", "snapshot"])
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--days", type=int, default=7, help="백테스트 기간(일, 최대 27)")
    ap.add_argument("--pool", type=int, default=300, help="백테스트 후보 인원")
    ap.add_argument("--out", default=None, help="백테스트 결과 폴더")
    ap.add_argument("--once", action="store_true", help="live: 한 번만 실행")
    ap.add_argument("--minutes", type=float, default=None, help="live: 이 시간(분)만 돌고 종료")
    a = ap.parse_args(argv)

    cfg = load_config(a.config)
    os.makedirs(cfg["data_dir"], exist_ok=True)
    okx = cfg.get("exchange") == "okx"
    source = make_source(cfg)
    api = source.api

    if a.command == "check":
        ok = True
        try:
            mids = source.mids()
            btc = mids.get("BTC-USDT-SWAP" if okx else "BTC")
            print(f"✅ {source.name} 연결 OK: 종목 {len(mids)}개, BTC {btc}")
            if okx:
                leads = api.lead_traders(cfg.get("okx_inst_type", "SWAP"))
                print(f"✅ 리드 트레이더 {len(leads)}명 (코인만: {sum(not x['tradfi'] for x in leads)}명)")
        except Exception as e:
            ok = False
            print(f"❌ 거래소 연결 실패: {e}")
        bot = TelegramBot(cfg["telegram_token"], cfg["telegram_chat_id"], cfg["telegram_api_url"],
                          os.path.join(cfg["data_dir"], "telegram_outbox.txt"))
        if not bot.enabled:
            print("ℹ️ 텔레그램 토큰이 없어 연습 모드입니다(README의 '텔레그램 봇 만들기' 참고).")
        else:
            sent = bot.send(f"✅ 연결 테스트 ({fmt_kst(now_ms())})")
            print("✅ 텔레그램 전송 OK" if sent else "❌ 텔레그램 전송 실패(봇에게 /start 를 먼저 보내세요)")
            if bot.chat_id and not cfg["telegram_chat_id"]:
                print(f"   → .env 에 TELEGRAM_CHAT_ID={bot.chat_id} 를 적어 두세요.")
            ok = ok and sent
        return 0 if ok else 1

    if a.command == "backtest":
        out = a.out or os.path.join(cfg["data_dir"], f"backtest_{fmt_kst(now_ms()).replace(' ', '_').replace(':', '')}")
        cache = os.path.join(cfg["data_dir"], "cache")
        if okx:
            res = OKXBacktester(cfg, api, cache_dir=cache).run(days=a.days)
        else:
            res = Backtester(cfg, api, cache_dir=cache).run(days=a.days, pool_size=a.pool)
        s = write_backtest(res, cfg, out)
        from copybot.report import summary_text
        text = summary_text(s)
        print(text)
        print(f"결과 파일: {out}")
        bot = TelegramBot(cfg["telegram_token"], cfg["telegram_chat_id"], cfg["telegram_api_url"],
                          os.path.join(cfg["data_dir"], "telegram_outbox.txt"))
        if bot.enabled:
            bot.send("📈 " + text)
        return 0

    if a.command == "snapshot":
        from copybot.snapshot import okx_snapshot, save_snapshot
        snap = okx_snapshot(api, cfg.get("okx_inst_type", "SWAP"))
        path = save_snapshot(snap, cfg.get("snapshot_dir", "data_snapshots/okx"))
        bad = sum("error" in x for x in snap["leads"])
        print(f"저장: {path} (리드 트레이더 {len(snap['leads'])}명, 실패 {bad}명)")
        return 0 if bad < len(snap["leads"]) else 1

    if a.command == "reset":
        p = os.path.join(cfg["data_dir"], "live_state.json")
        if os.path.exists(p):
            os.replace(p, p + f".bak_{now_ms()}")
        print("모의 계좌를 초기화했습니다(이전 기록은 .bak 파일로 보관).")
        return 0

    runner = LiveRunner(cfg, source=source)
    if a.command == "status":
        print(runner.status_text())
        print(runner.positions_text())
        return 0
    if a.once:
        info = runner.run_once()
        print(f"[{fmt_kst(info['t'])}] 평가금액 ${info['equity']:,.2f}, 매매 {len(info['trades'])}건")
        return 0
    try:
        runner.loop(max_minutes=a.minutes)
    except KeyboardInterrupt:
        runner.save()
        print("\n종료합니다. 기록은 저장되었습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
