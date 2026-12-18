"""매일 기록 저장(12/18): OKX 리드 트레이더 전체의 최근 손익을 매매 없이 저장."""

import gzip
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from copybot.snapshot import okx_snapshot, save_snapshot  # noqa: E402
from copybot.util import DAY_MS  # noqa: E402
from test_okx import FakeOKX  # noqa: E402


class TestSnapshot(unittest.TestCase):
    def test_keeps_everyone_and_survives_one_failure(self):
        day0 = 1_797_264_000_000

        class Flaky(FakeOKX):
            def stats(self, code, it="SWAP"):
                if code == "B":
                    raise RuntimeError("잠깐 실패")
                return {"invest": 5000.0}

        snap = okx_snapshot(Flaky(day0), now=day0 + 3_600_000)
        self.assertEqual(snap["t"], day0 + 3_600_000)
        by = {x["code"]: x for x in snap["leads"]}
        self.assertEqual(sorted(by), ["A", "B", "C"])  # 주식 따라 하는 사람(C)도 표시만 하고 저장
        self.assertTrue(by["C"]["tradfi"])
        self.assertEqual(len(by["A"]["daily"]), 10)
        self.assertEqual(by["A"]["invest"], 5000.0)
        self.assertIn("error", by["B"])  # 한 명이 실패해도 나머지는 저장

        d = tempfile.mkdtemp()
        path = save_snapshot(snap, d)
        self.assertTrue(path.endswith(".json.gz"))
        with gzip.open(path, "rt", encoding="utf-8") as f:
            self.assertEqual(len(json.load(f)["leads"]), 3)


if __name__ == "__main__":
    unittest.main()
