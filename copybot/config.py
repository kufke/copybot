"""설정 불러오기: config.json + 환경변수(.env)."""

from __future__ import annotations

import copy
import json
import os

DEFAULTS = {
    # ── 거래소(데이터 출처) ──
    "exchange": "hyperliquid",
    "api_url": "https://api.hyperliquid.xyz",
    "leaderboard_url": "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard",
    "rate_limit_weight_per_min": 1000,  # 공식 한도 1200보다 여유 있게

    # ── 가상 계좌 ──
    "initial_capital": 10000.0,  # 가상 자금(달러, USDC)
    "taker_fee": 0.00045,  # 기본 등급 테이커 수수료 0.045%
    "slippage_bps": 3.0,  # 체결 미끄러짐 0.03%

    # ── 따라 할 트레이더 고르기 ──
    "top_k": 35,  # 따라 할 인원(30~40명)
    "rank_window": "day",  # 당일(최근 24시간) 수익 기준
    "rank_by": "pnl",  # pnl(수익금) 또는 roi(수익률)
    "rank_source": "perp",  # perp: 선물 매매 수익으로 순위(코인 보유 수익 제외) / leaderboard: 순위표 숫자 그대로
    "rank_candidates": 150,  # perp 방식일 때 순위표 상위 몇 명을 다시 확인할지
    "min_account_value": 10000.0,  # 계좌가 너무 작은 사람 제외
    "max_daily_turnover": 100.0,  # 하루 거래량이 계좌의 100배 넘는 초단타 봇 제외
    "reselect_hour_kst": 9,  # 매일 한국시간 9시에 명단 교체

    # ── 따라 하는 방법 ──
    "weighting": "equal",  # equal: 1/K씩 똑같이 / pnl: 수익 큰 사람에 더 많이
    "copy_ratio": 1.0,  # 트레이더 레버리지를 몇 배로 따라 할지
    "max_trader_leverage": 0,  # 한 사람의 레버리지를 최대 몇 배까지만 반영할지(0=제한 없음)
    "max_total_leverage": 3.0,  # 내 계좌 전체 레버리지 상한(안전장치)
    "max_coin_leverage": 1.0,  # 코인 하나에 걸 수 있는 최대 비중(계좌 대비)
    "rebalance_band": 0.01,  # 목표와 현재 차이가 계좌의 1% 넘을 때만 매매
    "min_trade_usd": 10.0,
    "skip_coin_prefixes": ["@", "#"],  # 현물·기타 시장 제외(무기한 선물만)

    # ── OKX 전용 ──
    "okx_api_url": "https://www.okx.com",
    "okx_inst_type": "SWAP",  # 선물(무기한) 리드 트레이더
    "okx_req_per_sec": 2.0,
    "okx_min_invest": 1000.0,  # 리드 트레이더 투자금이 이보다 작으면 제외
    "okx_history_pages": 40,
    "crypto_only": True,  # 주식·원자재를 따라가는 선물은 빼고 코인만
    "notify_trader_moves": True,  # 따라 하는 사람이 새로 사고팔면 텔레그램 알림
    "okx_rank_period": "today",  # today: 오늘 새벽 1시부터 지금까지 수익 / 24h: 최근 24시간 어림
    "copy_mode": "mirror",  # mirror: 들고 있는 포지션 전부 / new_only: 따라 하기 시작한 뒤의 새 거래만

    # ── 우리만의 안전장치: 추세 필터(별도 가상 계좌로 나란히 비교) ──
    "trend_shadow": False,  # True면 '필터 적용 계좌'를 하나 더 운영
    "trend_ma_len": 20,  # 4시간봉 20개 평균
    "trend_band": 0.005,  # 평균보다 0.5% 넘게 위/아래여야 상승/하락
    "trend_mult_agree": 1.5,  # 추세와 같은 방향 거래는 1.5배
    "trend_mult_neutral": 1.0,
    "trend_mult_against": 0.5,  # 반대 방향 거래는 0.5배
    "trend_refresh_minutes": 30,  # 4시간봉을 다시 받는 간격

    # ── 실행 주기 ──
    "interval_minutes": 15,
    "reselect_every_hours": 24,  # 명단 교체 간격(24=하루 한 번, 1=매시간)

    # ── 텔레그램 ──
    "telegram_token": "",
    "telegram_chat_id": "",
    "telegram_api_url": "https://api.telegram.org",
    "telegram_commands": True,  # False면 알림만 보냄(같은 봇으로 계좌를 여러 개 돌릴 때 하나만 명령어를 받음)
    "telegram_prefix": "",  # 알림 앞에 붙일 계좌 이름. 예) "[하이퍼리퀴드] "
    "telegram_chat_from": "",  # chat_id를 모르면 이 파일(다른 계좌의 telegram_state.json)에서 빌려 씀
    "notify_trades": True,
    "notify_every_hours": 6,

    # ── 저장 위치 ──
    "data_dir": "data",
}


def _load_dotenv(path: str) -> None:
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def load_config(path: str | None = "config.json", overrides: dict | None = None) -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            user = json.load(f)
        cfg.update({k: v for k, v in user.items() if not k.startswith("_")})
    _load_dotenv(os.path.join(os.path.dirname(os.path.abspath(path or ".")), ".env"))
    if os.environ.get("TELEGRAM_TOKEN"):
        cfg["telegram_token"] = os.environ["TELEGRAM_TOKEN"]
    if os.environ.get("TELEGRAM_CHAT_ID"):
        cfg["telegram_chat_id"] = os.environ["TELEGRAM_CHAT_ID"]
    if overrides:
        cfg.update(overrides)
    return cfg
