# 따라 할 사람을 거르는 기준 시험 (2026-12-17)

질문: "어제 많이 번 사람"보다 "한동안 꾸준히 번 사람"을 따라 하는 것이 나은가?

실행 순서(이 폴더에서, numpy 필요): `python fetch_okx.py`, `python okx_window.py`(기간 비교, 12/18), `python fetch_hl.py`(약 18분), `python okx_check.py`, `python hl_test.py 14`, `python boot.py`
- 받은 원본 자료(okx.json, hl.json)는 저장소에 올리지 않음. 다시 받으면 날짜가 달라져 숫자가 조금 바뀔 수 있음
- 각 날짜의 판단에는 그 전날까지의 기록만 씀(미래를 미리 보지 않음)
- 기준은 agiprolabs/claude-trading-skills의 `copy-trading` 권장값을 참고함(MIT 라이선스). 결과를 보고 숫자를 바꾸지 않음
- 결과: `결과.txt`
