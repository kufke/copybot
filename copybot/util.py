"""시간·숫자·파일 관련 작은 도구 모음."""

from __future__ import annotations

import json
import os
import tempfile
import time
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
HOUR_MS = 3_600_000
DAY_MS = 24 * HOUR_MS


def now_ms() -> int:
    return int(time.time() * 1000)


def ms_to_kst(ms: int) -> datetime:
    return datetime.fromtimestamp(ms / 1000, tz=KST)


def fmt_kst(ms: int, with_seconds: bool = False) -> str:
    return ms_to_kst(ms).strftime("%Y-%m-%d %H:%M:%S" if with_seconds else "%Y-%m-%d %H:%M")


def last_kst_hour_boundary(ms: int, hour: int) -> int:
    """ms 시점 이전(같거나 이전)의 가장 최근 '한국시간 hour시 정각'을 ms로 돌려준다."""
    dt = ms_to_kst(ms)
    cand = dt.replace(hour=hour, minute=0, second=0, microsecond=0)
    if cand > dt:
        cand -= timedelta(days=1)
    return int(cand.timestamp() * 1000)


def fnum(x) -> float:
    """거래소가 문자열로 주는 숫자를 float로 바꾼다. 실패하면 0."""
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def usd(x: float, sign: bool = False) -> str:
    s = f"{x:+,.2f}" if sign else f"{x:,.2f}"
    return f"${s}" if not s.startswith(("+", "-")) else f"{s[0]}${s[1:]}"


def pct(x: float, sign: bool = True) -> str:
    return f"{x * 100:+.2f}%" if sign else f"{x * 100:.2f}%"


def atomic_write_json(path: str, data) -> None:
    """저장 도중 꺼져도 파일이 깨지지 않도록 임시 파일에 쓴 뒤 바꿔치기한다."""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def read_json(path: str, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def append_csv(path: str, header: list, row: list) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8") as f:
        if new:
            f.write(",".join(header) + "\n")
        f.write(",".join(str(v) for v in row) + "\n")


def step_value(series: list, t: int, default: float = 0.0) -> float:
    """[(시각, 값), ...] 형태(시각 오름차순)에서 t 시점 값을 선형보간으로 구한다.
    범위 밖이면 가장 가까운 끝 값을 쓴다."""
    if not series:
        return default
    if t <= series[0][0]:
        return series[0][1]
    if t >= series[-1][0]:
        return series[-1][1]
    lo, hi = 0, len(series) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if series[mid][0] <= t:
            lo = mid
        else:
            hi = mid
    t0, v0 = series[lo]
    t1, v1 = series[hi]
    if t1 == t0:
        return v1
    return v0 + (v1 - v0) * (t - t0) / (t1 - t0)
