"""在线入口与教学发布目录的离线回归检查。"""
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from chatbi_demo_agent.config import DemoAgentConfig
from chatbi_demo_agent.server import _rewrite_url
from chatbi_demo_agent.workflow import DemoAgentWorkflow
from .live import Action, Plan, Session, catalog


ROOT = Path(__file__).parents[1] / "examples/data_agent/release"
CFG = DemoAgentConfig(openai_api_key="offline", openai_model="offline", openai_base_url=None,
                      openai_reasoning_effort=None, openai_use_responses_api=None, openai_store=False,
                      superset_mcp_url="http://offline.invalid/mcp", data_agent_release=str(ROOT),
                      data_agent_database="Doris_Imaging_Cloud", read_only=True)


class LiveTests(unittest.IsolatedAsyncioTestCase):
    def test_local_explore(self):
        url = "http://localhost:8888/explore/?form_data_key=abc"
        self.assertEqual(_rewrite_url(url, "http://127.0.0.1:8088"),
                         "http://127.0.0.1:8088/explore/?form_data_key=abc")

    def test_catalog_without_saved_case(self):
        with tempfile.TemporaryDirectory() as temp:
            for name in ("release.json", "review.json", "verification.json", "projections.json", "demo-v1.0.ttl"):
                shutil.copy(ROOT / name, temp)
            meta, _ = catalog(temp)
            self.assertEqual((len(meta["classes"]), len(meta["relations"])), (11, 13))
            self.assertIn("Series.seriesOf_key = Study.key", meta["relations"]["seriesOf"])
            (Path(temp) / "projections.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "摘要"):
                catalog(temp)

    async def test_model_selects_path(self):
        workflow = DemoAgentWorkflow(CFG)
        workflow._invoke_json_model = AsyncMock(side_effect=[
            Plan(route="knowledge", goal="定义", steps=[], relations=["seriesOf"]),
            Action(tool="answer", purpose="解释", answer="序列属于检查"),
        ])
        with patch("data_agent.live.SupersetMcpAdapter.create") as create:
            result = await workflow.run("如何归属？")
            create.assert_not_called()
        self.assertEqual((result.route, result.final_message), ("knowledge", "序列属于检查"))
        self.assertIn("Series.seriesOf_key", workflow._invoke_json_model.call_args_list[0].args[1])

    async def test_read_only_prevents_creation(self):
        session = Session(CFG, None)
        with self.assertRaisesRegex(ValueError, "只读"):
            await session.preview(Action(tool="chart", purpose="预览"))
