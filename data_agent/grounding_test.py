"""从仓库根目录运行 .venv/bin/python -m unittest data_agent.grounding_test。"""
import json
import unittest
from copy import deepcopy
from datetime import datetime

from .grounding import run


class GroundingTests(unittest.TestCase):
    def setUp(self):
        def time(hm):
            return datetime.fromisoformat("2026-06-10 " + hm)

        bill = dict(settlesVisit_key="visit", billingSystem="HIS1")
        line = dict(forApplication_key="A", feeItem="X线摄影成像", priceFen=4000)
        self.tables = {
            "Refund": [dict(key="event", original_key="O", reversal_key="R", storedAt=time("13:31"))],
            "Settlement": [
                dict(key="O", localNumber="1", reversalFlag=0, totalFen=27000, lineCount=3,
                     recordedAt=time("13:24"), storedAt=time("13:25"), **bill),
                dict(key="R", localNumber="2", reversalFlag=1, totalFen=-8000, lineCount=1,
                     recordedAt=time("13:29"), storedAt=time("13:30"), **bill),
            ],
            "FeeLine": [
                dict(key="P", feeSerial="1002", billedOn_key="O", quantity=2, lineFen=8000,
                     storedAt=time("13:25"), **line),
                dict(key="N", feeSerial="1012", billedOn_key="R", quantity=-2, lineFen=-8000,
                     reversesLine_key="P", storedAt=time("13:30"), **line),
            ],
            "Application": [dict(key="A", requestNumber="a1", requestsStudy_key="S",
                                 inVisit_key="visit", storedAt=time("13:21"))],
            "Study": [dict(key="S", examName="DR右髋关节正侧位", performedAt=time("14:50"),
                           storedAt="2026-06-10 15:01:43.000")],
        }

    def test_bitemporal_context(self):
        original = deepcopy(self.tables)
        result = run(self.tables, "event")
        self.assertEqual(self.tables, original)
        json.dumps(result)
        self.assertIn("右髋", result["context"])
        self.assertEqual(result["known_at"], "2026-06-10T15:01:43+08:00")
        self.assertEqual(result["supports"][0]["recorded_at"], "2026-06-10T13:31:00+08:00")
        self.assertEqual({c["artifact_id"] for c in result["citations"]}, {"header", "line", "exam"})
        for stage in ("before_exam", "before_ingest"):
            view = result["history"][stage]
            self.assertIn("配平", view["context"])
            self.assertNotIn("右髋", view["context"])
            self.assertNotIn("traced(R)", view["facts"])
        corrected = result["events"][-1]
        self.assertEqual(corrected["context"], "")
        self.assertEqual(corrected["removed"], ["balanced(R)", "offset(R)", "traced(R)"])
        self.assertEqual(result["history"]["as_known_then"]["context"], result["context"])

    def test_mismatches_do_not_reach_reasoner(self):
        for field, value in (("forApplication_key", "other"), ("lineFen", -7999), ("quantity", -1)):
            with self.subTest(field=field):
                tables = deepcopy(self.tables)
                tables["FeeLine"][1][field] = value
                with self.assertRaisesRegex(ValueError, "冲退行未通过"):
                    run(tables, "event")

    def test_ambiguous_evidence(self):
        self.tables["Study"] *= 2
        with self.assertRaisesRegex(ValueError, "不唯一"):
            run(self.tables, "event")
