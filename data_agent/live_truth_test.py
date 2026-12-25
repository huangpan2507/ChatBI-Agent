"""实时取证只读取当前查询结果。"""
import json
import unittest

from .live_truth import _ROLES, check_projection, reason


def example():
    bill = dict(settlesVisit_key="H_V001", billingSystem="B", storedAt="2026-04-02 10:00")
    line = dict(forApplication_key="A", feeItem="MRI", priceFen=5000, storedAt="2026-04-02 10:00")
    data = {
        "r": dict(key="RH_34", original_key="H_B_33", reversal_key="H_B_34", storedAt="2026-04-02 10:00"),
        "o": dict(key="H_B_33", localNumber="33", reversalFlag=0, totalFen=17000,
                  recordedAt="2026-04-02 09:10", **bill),
        "v": dict(key="H_B_34", localNumber="34", reversalFlag=1, totalFen=-5000, lineCount=1,
                  recordedAt="2026-04-02 09:30", **bill),
        "p": dict(key="L1", billedOn_key="H_B_33", feeSerial="1", quantity=1, lineFen=5000, **line),
        "n": dict(key="L2", billedOn_key="H_B_34", feeSerial="2", quantity="-1.000",
                  lineFen=-5000, reversesLine_key="L1", **line),
        "a": dict(key="A", inVisit_key="H_V001", requestsStudy_key="S", requestNumber="A-1",
                  storedAt="2026-04-02 09:00"),
        "s": dict(key="S", examName="膝关节", performedAt="2026-04-02 11:00", storedAt="2026-04-02 11:12"),
    }
    return {f"{role}_{name}": value for role, fields in data.items() for name, value in fields.items()}


class LiveTruthTests(unittest.TestCase):
    def test_evidence_source(self):
        cols = [f"{r}.`{f}` AS {r}_{f}" for r, (_, _, fields) in _ROLES.items() for f in fields.split()]
        tables = [f"{kind} AS {r}" for r, (kind, _, _) in _ROLES.items()]
        sql = f"SELECT {', '.join(cols)} FROM {', '.join(tables)}"
        check_projection(sql)
        for fake in ["5000", "v.`totalFen`", "o.`reversalFlag`"]:
            with self.assertRaises(ValueError):
                check_projection(sql.replace("o.`totalFen`", fake))

    def test_active_only(self):
        row = example()
        live = reason([row])
        self.assertEqual(live["case"], "RH_34")
        self.assertIn("膝关节", live["context"])
        self.assertEqual({d["rule_id"] for f in live["proof"] for d in f["derivations"]}, {"F1", "I1"})
        self.assertEqual(len(live["citations"]), 3)
        for kwargs in [{"valid_at": "2026-04-02 10:40"}, {"known_at": "2026-04-02 11:11"}]:
            view = reason([row], **kwargs)
            self.assertIn("balanced(R)", view["facts"])
            self.assertNotIn("traced(R)", view["facts"])
            self.assertNotIn("膝关节", json.dumps(view, ensure_ascii=False))
            self.assertEqual(len(view["citations"]), 2)
        self.assertEqual(reason([row], known_at="2026-04-02 09:00")["context"], "")

    def test_fail_closed(self):
        row = example()
        for rows in [[], [row, row], [dict(row, n_quantity=-1.3)], [dict(row, p_lineFen=5200)],
                     [dict(row, n_reversesLine_key="foreign")], [dict(row, n_feeItem=None)]]:
            with self.assertRaises(ValueError):
                reason(rows)
