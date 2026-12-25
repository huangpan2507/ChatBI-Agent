"""使用真实 LangGraph 路由，最小发布包仅供验证隔离。"""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from chatbi_demo_agent.config import DemoAgentConfig
from chatbi_demo_agent.workflow import DemoAgentWorkflow


class EvidenceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.case = "R12320411467389527W_2026061061000101"
        self.workflow = DemoAgentWorkflow(DemoAgentConfig(
            openai_api_key="", openai_model="offline", openai_base_url=None, openai_reasoning_effort=None,
            openai_use_responses_api=None, openai_store=False, superset_mcp_url="",
            data_agent_release=folder.name))
        past = dict(valid_at="t1", known_at="t2", context="财务", facts=["F1"], citations=["c1"])
        present = dict(past, known_at="t3", context="财务及检查", facts=["F1", "I1"], citations=["c1", "c2"])
        correction = dict(past, retracted="line", context="", known_at="t4", facts=[], citations=[])
        evidence = dict(present, case=self.case, history=dict(before_ingest=past), events=[correction])
        review = dict(review="demo_only_keep_course_1.1.0", ready=True, validation=dict(conforms=True))
        self.release = dict(case=self.case, source="SQLite", mode="demo", sha256={})
        for name, obj in (("review.json", review), ("evidence.json", evidence)):
            data = json.dumps(obj).encode()
            (self.root/name).write_bytes(data)
            self.release["sha256"][name] = hashlib.sha256(data).hexdigest()
        self.save()

    def save(self):
        (self.root/"release.json").write_text(json.dumps(self.release))

    async def test_isolation(self):
        with patch("chatbi_demo_agent.workflow.SupersetMcpAdapter.create", side_effect=AssertionError):
            past = await self.workflow.run(self.case, evidence_view="before_ingest")
            now = await self.workflow.run(self.case, evidence_view="current")
            later = await self.workflow.run(self.case, evidence_view="correction")
        self.assertEqual(past.route, "reasoning")
        self.assertNotIn("检查", str(past.model_dump()))
        self.assertIn("财务及检查", now.final_message)
        self.assertEqual(later.outcome, "no_data")
        self.assertNotIn("财务及检查", str(later.model_dump()))

    async def test_wrong_case(self):
        for question in [self.case+"9", "x"+self.case, self.case+" R123_1234"]:
            r = await self.workflow.run(question, evidence_view="current")
            self.assertEqual(r.outcome, "needs_clarification")

    async def test_missing_verification_or_tampering(self):
        self.release.update(source="Doris", database="test")
        self.save()
        r = await self.workflow.run(self.case, evidence_view="current")
        self.assertEqual(r.outcome, "error")
        self.release.update(source="SQLite")
        self.save()
        (self.root/"evidence.json").write_text("{}")
        r = await self.workflow.run(self.case, evidence_view="current")
        self.assertEqual(r.outcome, "error")
