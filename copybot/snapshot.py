"""매일 기록 저장 (12/18 사용자 결정).

실제로 따라 사지 않고, OKX 리드 트레이더 전체의 최근 7일 날짜별 손익과 계좌 크기만 하루 한 번 저장한다.
OKX 순위표에는 지금 남아 있는 사람만 나오므로, 중간에 크게 잃고 사라진 사람의 기록도 남기려는 것이다.
나중에 이 기록으로 '살아남은 사람만 남는 문제' 없이 고르는 방법을 다시 시험할 수 있다.
"""

from __future__ import annotations

import gzip
import json
import os

from .util import fmt_kst, now_ms


def okx_snapshot(api, inst_type: str = "SWAP", now: int | None = None, log=print) -> dict:
    now = now if now is not None else now_ms()
    leads = api.lead_traders(inst_type)
    out = []
    for x in leads:
        row = dict(x)
        try:
            row["daily"] = [list(r) for r in api.daily_pnl(x["code"], inst_type, 1)]  # 최근 7일
            row["invest"] = api.stats(x["code"], inst_type).get("invest")
        except Exception as e:  # 한 명이 실패해도 나머지는 저장
            row["error"] = str(e)[:200]
            log(f"[기록] {x.get('name')} 실패: {e}")
        out.append(row)
    return {"t": now, "inst_type": inst_type, "leads": out}


def save_snapshot(snap: dict, folder: str) -> str:
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, fmt_kst(snap["t"])[:10] + ".json.gz")
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, separators=(",", ":"))
    return path
