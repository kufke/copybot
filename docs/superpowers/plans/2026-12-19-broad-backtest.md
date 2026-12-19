# 넓은 백테스트 (투자 지침 3단계) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** OKX 리드 트레이더의 최근 약 90일 기록으로, 사용자가 정한 6가지 조합과 안전장치 7개(모두 13번)를 "실제로 따라 했다면"으로 되돌려 보고 결과를 정리한다.

**Architecture:** 자료 받기(네트워크)와 계산(순수 함수)을 나눈다. `research/2026-12-19_넓은_백테스트/fetch.py`가 OKX 자료를 받아 json.gz로 저장하고, `copybot/guide_backtest.py`가 고르기·따라 하기·안전장치·지표를 계산한다. `run.py`가 15번(비교 기준 2 + 시험 13)을 돌려 `결과.md`를 만든다.

**Tech Stack:** Python 3 표준 라이브러리 + numpy, 기존 `copybot.okx.OKXAPI`, `copybot.paper.PaperBroker`, pytest(unittest 방식).

**Spec:** `research/2026-12-18_투자지침_후보/README.md` ("사용자 결정과 다시 정한 숫자 (12/19)", 후보 표, "3단계: 넓은 백테스트")

## Global Constraints

- 시작 자금 10,000, 수수료 0.05%(`taker_fee` 0.0005), 슬리피지 0.03%(`slippage_bps` 3), 목표와 차이가 계좌의 0.2% 미만이거나 10 미만이면 매매 안 함
- 코인 하나 상한 계좌의 1배, 전체 상한 3배(B4에서만 1·2배)
- 지난 거래를 숨긴 트레이더 제외, 투자금 1,000 미만 제외, 코인 선물(SWAP, tradfi 아님)만
- 새 거래만 따라 함: 명단에 들어온 뒤 연 거래(open_t ≥ 들어온 시각)만
- 각 날의 고르기는 그날 시작 전에 끝난 자료만 씀 (미래를 보지 않음)
- 수익 결과를 본 뒤 숫자를 바꾸지 않는다. 바꾸면 시험 횟수에 더해 보고
- 공개 저장소: 받은 원본 자료(json.gz)는 올리지 않음

## 정한 숫자 (스펙에서 그대로)

| 이름 | 값 |
|---|---|
| 후보 | 점수 0보다 큰 사람 중 상위 30명 |
| 최대 인원, 한 사람 몫 | 10명, 계좌의 0.1 (고정, 덜 차면 현금) |
| A4 | 최근 30일에 연 거래 5건 이상, 레버리지 평균 ≤ 64 |
| A5 | 최근 30일에 연 거래 수 ÷ 30 ≤ 2.97 |
| A3 (2번 기준만) | 손익 0 아닌 날 중 수익 난 날 ≥ 0.47, 번 돈÷잃은 돈 ≥ 1.25, 가장 큰 하루 ÷ 30일 합 < 1.61 (합 > 0) |
| A6 (2·3번 기준) | 최근 7일 하루 손익률 합 > −0.0014 |
| 2·3번 기록 조건 | 최근 30일 중 28일 이상 기록 |
| B1 | 최근 48시간 최고 평가금액의 80% 이하 → 12시간 새로 늘리기 금지 |
| B2 | 24시간 안에 손해로 끝난 포지션 정리 4번 → 4시간 새로 늘리기 금지 |
| B3 | 따라 산 거래가 우리가 산 가격보다 5% 불리 → 그 거래 제외, 트레이더가 닫을 때까지 다시 안 삼 |
| C1 | 비트코인 현재가 vs 지난 20일 종가 평균: 0.5% 넘게 위면 롱 1.5·숏 0.5, 아래면 롱 0.5·숏 1.5, 사이면 1 |
| C2 | 크기 × min(1, 지난 90일 하루 수익률 흔들림 ÷ 지난 7일 흔들림) |
| 통과 조건 | 비교 대상보다 수익률과 최대 낙폭이 둘 다 나음, 또는 최대 낙폭이 줄고 수익률이 1%p 넘게 나빠지지 않음 |

**Claude가 정한 세부 (스펙에 없어 지금 정해 둠):**
- 1번(금일 수익률) 기준은 백테스트에서 **전날 하루 수익률**로 대신하고 하루 한 번 고름. OKX 날짜별 손익은 하루 단위라 30분마다의 금일 수익률을 되살릴 수 없음
- 시간 간격 5분, 5분봉 시가로 체결 (실시간은 3분)
- 안전장치를 얹을 조합은 "수익률 ÷ 최대 낙폭"이 가장 큰 조합 (6가지 결과를 보기 전에 정함)
- 비교 기준 2개: "지금 방식"(전날 손익 금액 상위 35명 전부, 1/N, 바로 정리), "30일 계좌 방식"(30일 수익률 상위 35명 전부, 1/N)
- 끝까지 추적: 빠진 사람이 아직 들고 있는 따라 산 거래가 있으면 자리 하나를 차지, 새 명단은 10 − 그 수만큼만 뽑음. 다시 뽑히면 그냥 계속 따라 함

## Review Focus

- 그날 통과한 사람이 0명: 매매 없이 현금 그대로, 오류 없이 다음 날로
- 시세가 없는 코인(상장 폐지 등): 그 코인은 건너뛰고 나머지는 계속
- 트레이더 투자금이 0이거나 없음: 그 사람 몫은 현금
- 명단에서 빠진 날과 다시 뽑힌 날이 겹침: 같은 거래를 두 번 따라 사지 않음
- 한 트레이더가 같은 코인을 롱과 숏으로 동시에 들고 있음: 크기를 더해서(서로 지움) 계산

---

### Task 1: 트레이더 성향 계산과 고르기

**Files:**
- Create: `copybot/guide_backtest.py`
- Test: `tests/test_guide_backtest.py`

**Interfaces:**
- Produces: `traits(daily: dict[int, tuple[float, float]], intervals: list[tuple], S: int) -> dict | None` — daily는 {하루 시작 ms: (손익, 손익률)}, intervals는 `(id, inst, size, open_t, close_t, lever)`. 반환 키: `n_days, roi1, pnl1, roi30, score3, win, pf, share, roi7, lev, tpd` (거래 5건 미만이면 lev=None)
- Produces: `select_day(traders: dict, S: int, basis: str, cfg: dict, exclude: set) -> list[str]` — basis는 `"day"`, `"roi30"`, `"sharpe30"`, `"base_now"`, `"base_30"`. 순위대로 코드 목록

- [ ] Step 1: 테스트 — 손익 0인 날은 이긴 날 비율 계산에서 빠짐 (`+1, 0, −1, +1` → win 2/3), pf = 2/1, share = 1/1, roi7 = 마지막 7일 손익률 합, S 이후 자료는 무시
- [ ] Step 2: 테스트 — `select_day`: A4(레버리지 70인 사람 빠짐), A5(하루 3.5건 빠짐), A3은 roi30에만 적용, A6은 roi30·sharpe30에 적용, 상위 30명에서 자르고 최대 `cfg["max_n"]`명, 점수 0 이하 제외, exclude는 빠짐
- [ ] Step 3: 실패 확인 → 구현 → 통과 → 커밋

### Task 2: 따라 하기 시뮬레이션 (6가지 조합과 비교 기준)

**Files:**
- Modify: `copybot/guide_backtest.py`
- Test: `tests/test_guide_backtest.py`

**Interfaces:**
- Consumes: Task 1의 `select_day`
- Produces: `simulate(data: dict, prices: dict, cfg: dict) -> dict` — data는 `{"traders": {code: {"invest", "daily", "intervals"}}, "days": [하루 시작 ms...], "btc_daily": [(ms, 종가)]}`, prices는 `{inst: (t0, step_ms, [시가...])}`. cfg 키: `basis, follow ("cut"|"track"), max_n, slot (0.1 또는 None=1/N), max_total_leverage, max_coin_leverage, B1, B2, B3, C1, C2` 등. 반환: `curve, metrics`
- Produces: `metrics(curve, broker, info) -> dict` — `ret, mdd, daily_std, fees, fills, avg_exposure, avg_n, zero_days`

- [ ] Step 1: 테스트 — 한 사람이 자기 돈의 1배로 롱, slot 0.1 → 우리 노출은 평가금액의 0.1배
- [ ] Step 2: 테스트 — 새 거래만: 명단에 들기 전에 연 거래는 따라 하지 않음
- [ ] Step 3: 테스트 — cut: 빠지는 날 그 사람 몫 0 / track: 빠진 뒤에도 열린 거래는 닫힐 때까지 유지, 빠진 뒤 새로 연 거래는 안 따라 함, 자리 하나 차지
- [ ] Step 4: 테스트 — 통과 인원 0명인 날은 매매 없음, 시세 없는 코인 건너뜀
- [ ] Step 5: 구현 → 통과 → 커밋

### Task 3: 안전장치 (B1, B2, B3, B4, C1, C2)

**Files:**
- Modify: `copybot/guide_backtest.py`
- Test: `tests/test_guide_backtest.py`

**Interfaces:**
- Consumes: Task 2의 `simulate` 안의 목표 계산
- Produces: `trend_mult(btc_closes: list[float], price: float) -> int` (+1/−1/0), `vol_scale(btc_closes: list[float]) -> float` (≤ 1), cfg 키 `B1/B2/B3/C1/C2: bool`

- [ ] Step 1: 테스트 — B3: 가격이 5% 불리해지면 그 거래 제외, 회복해도 다시 안 삼
- [ ] Step 2: 테스트 — B1/B2 쉬는 동안 목표는 줄이기만 됨 (같은 방향 늘리기·새 코인 없음)
- [ ] Step 3: 테스트 — `vol_scale`: 최근 7일 흔들림이 평소의 2배면 0.5, 평소보다 작으면 1
- [ ] Step 4: 테스트 — `trend_mult`: 평균보다 0.6% 위 → +1, 0.4% 위 → 0
- [ ] Step 5: 구현 → 통과 → 커밋

### Task 4: 자료 받기와 실행, 결과 정리

**Files:**
- Create: `research/2026-12-19_넓은_백테스트/fetch.py`, `run.py`, `README.md`, `.gitignore`
- 결과: `결과.md`, `결과.txt`

- [ ] Step 1: `fetch.py` — 리드 트레이더(코인, 공개)별 90일 하루 손익, 투자금, 지난 거래(약 95일), 열린 거래, 상품 정보 → `data.json.gz`. 시험 기간에 등장한 코인의 5분봉 시가, 비트코인 1일봉 200일 → `prices.json.gz`
- [ ] Step 2: `run.py` — 비교 기준 2 + 조합 6 → 가장 나은 조합(수익률÷최대 낙폭) 위에 B1, B2, B3, B4 1배, B4 2배, C1, C2. 각 결과에 통과 조건 판정, 시험 횟수 13 표시
- [ ] Step 3: 전체 테스트 실행, 결과 검토(숫자 상식 점검: 수수료·매매 수·노출), 커밋·푸시, 현황.md 갱신
