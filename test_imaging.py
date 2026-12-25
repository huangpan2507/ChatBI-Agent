"""独立运行 python -m unittest test_imaging。测试用库只在内存中。"""
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from chatbi_demo_agent import imaging


class ImagingTest(unittest.TestCase):
    def setUp(self):
        self.model = imaging.ImagingOntology()
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE dim_main_medical_organ_da(organ_code, organ_name);
            INSERT INTO dim_main_medical_organ_da VALUES ('A','甲医院'), ('B','乙医院');
            CREATE TABLE SETL_REFD_INFO(organ_code, system_id, init_setl_hos_id, setl_hos_id);
            INSERT INTO SETL_REFD_INFO VALUES ('A','HIS1','100','101'), ('A','HIS1','100','201');
            CREATE TABLE SETL_INFO(organ_code, system_id, setl_hos_id);
            INSERT INTO SETL_INFO VALUES ('A','HIS1','100'), ('A','HIS1','100'), ('A','HIS1','201'),
                                         ('B','HIS1','101'), ('A','HIS2','101');
            CREATE TABLE ods_dp_settlement_detail_duplicate(organ_code, data_source, setl_hos_id,
                feedetl_sn, init_feedetl_sn, rpt_no, hilist_name, cnt, pric, det_item_fee_sumamt);
            INSERT INTO ods_dp_settlement_detail_duplicate VALUES
                ('A','HIS1','100','1002',NULL,'a1','摄影',2,40,80),
                ('A','HIS1','101','1012','1002','a1','摄影',-2,40,-80),
                ('A','HIS1','102','1022',NULL,'a1','摄影',2,40,80);
            CREATE TABLE dwd_dp_apply_info(organ_code, rpt_no, link_id);
            INSERT INTO dwd_dp_apply_info VALUES ('A','a1','DR1'), ('B','a1','CT2');
            CREATE TABLE dwd_dp_study_info(organ_code, link_id, proj_name);
            INSERT INTO dwd_dp_study_info VALUES ('A','DR1','右髋DR'), ('B','CT2','颅脑CT');
        """)

    def rows(self, sql):
        return list(map(dict, self.db.execute(sql)))

    def test_ontology_role_controls_mapping(self):
        self.assertEqual(self.model.describe("original")["refund_field"], "init_setl_hos_id")
        self.assertEqual(self.model.describe("reversal")["path"], ["Refund", "reversal", "Settlement"])
        with TemporaryDirectory() as tmp:
            broken = Path(tmp) / "broken.ttl"
            broken.write_text(imaging.OWL.read_text().replace("i:reversal a", "i:unknown a"))
            with patch.object(imaging, "OWL", broken), self.assertRaises(ValueError):
                imaging.ImagingOntology()

    def test_deduplicated_and_scoped_to_hospital_and_system(self):
        a, b = self.rows(self.model.rate_sql())
        self.assertEqual((a["refund_count"], a["original_matched"], a["reversal_matched"]), (2, 2, 1))
        self.assertEqual((a["original_pct"], a["reversal_pct"]), (100.0, 50.0))
        self.assertEqual((b["refund_count"], b["reversal_pct"]), (0, None))
        self.assertEqual(self.rows(self.model.rate_sql("甲医院")), [a])
        self.assertFalse(self.rows(self.model.gap_sql("乙医院")))

    def test_proof_and_no_false_attribution(self):
        gap, = self.rows(self.model.gap_sql("甲医院"))
        self.assertEqual(gap["reversal_id"], "101")
        row, = self.rows(self.model.evidence_sql(gap))
        answer = self.model.diagnose(gap, [row])
        self.assertIn("右髋DR", answer["message"])
        self.assertIn("无法认定医院漏传", answer["message"])
        rule, = answer["proof"][0]["rules"]
        self.assertEqual(rule["rule"], "R2")
        self.assertEqual(rule["premises"][1]["rules"][0]["rule"], "R1")
        for invalid in ([], [row, row], [dict(row, organ_code="B")], [dict(row, row_count=2)],
                        [dict(row, link_id=None)], [dict(row, pair_ok=0)]):
            self.assertEqual(self.model.diagnose(gap, invalid)["proof"], [])

    def test_same_price_recharge_is_not_the_original(self):
        gap, = self.rows(self.model.gap_sql("甲医院"))
        self.db.execute("UPDATE ods_dp_settlement_detail_duplicate SET init_feedetl_sn='1022' WHERE feedetl_sn='1012'")
        rows = self.rows(self.model.evidence_sql(gap))
        self.assertEqual(rows[0]["pair_ok"], 0)
        self.assertEqual(self.model.diagnose(gap, rows)["proof"], [])

    def test_no_sql_fragments_in_hospital_or_returned_ids(self):
        gap, = self.rows(self.model.gap_sql("甲医院"))
        for text in ("甲医院' OR 1=1 --", "a\\'", "a;DROP TABLE SETL_INFO"):
            with self.assertRaises(ValueError):
                self.model.rate_sql(text)
            with self.assertRaises(ValueError):
                self.model.evidence_sql(dict(gap, reversal_id=text))
