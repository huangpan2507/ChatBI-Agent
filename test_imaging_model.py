"""配置模型后，走真实工作流、本体和 JSON 校验，仅模拟模型与 MCP 的网络边界。"""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from chatbi_demo_agent import workflow
from chatbi_demo_agent.config import DemoAgentConfig
from chatbi_demo_agent.imaging import ImagingOntology
from chatbi_demo_agent.models import ToolTrace


CONFIG = DemoAgentConfig(
    openai_api_key="offline-key", openai_model="offline", openai_base_url="https://offline.invalid/v1",
    openai_reasoning_effort=None, openai_use_responses_api=None, openai_store=False,
    superset_mcp_url="https://offline.invalid/mcp", imaging_database_id=42, imaging_schema="main",
    imaging_dataset_id=7, read_only=False,
)
QUESTION = "常州明澜医院本次冲退关联率是多少？"
RATE = dict(organ_code="A", organ_name="常州明澜医院", refund_count=7, reversal_matched=6, reversal_pct=85.71)
INTENT = dict(route="query", metrics=["reversal"], hospital=RATE["organ_name"])
PLAN = dict(operations=[dict(name="summary", goal="按院核对冲退结算号", relations=["reversal"])],
            visualization="none")
SUMMARY = """WITH observed AS (SELECT DISTINCT organ_code, system_id, setl_hos_id FROM SETL_INFO)
SELECT h.organ_code, h.organ_name, COUNT(r.organ_code) AS refund_count,
       COUNT(o.setl_hos_id) AS reversal_matched,
       ROUND(100.0 * COUNT(o.setl_hos_id) / NULLIF(COUNT(r.organ_code), 0), 2) AS reversal_pct
FROM dim_main_medical_organ_da h LEFT JOIN SETL_REFD_INFO r ON h.organ_code=r.organ_code
LEFT JOIN observed o ON o.organ_code=r.organ_code AND o.system_id=r.system_id AND o.setl_hos_id=r.setl_hos_id
{where} GROUP BY h.organ_code, h.organ_name ORDER BY h.organ_code"""
FILTERED = {"sql": SUMMARY.format(where="WHERE h.organ_name=:hospital")}


class ImagingModelTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false"))
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("禁止解析网络地址")))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("禁止访问网络")))
        self.enterContext(patch.object(workflow, "classify", side_effect=AssertionError("误走旧分类")))
        for method in ("rate_sql", "gap_sql", "evidence_sql"):
            self.enterContext(patch.object(ImagingOntology, method, side_effect=AssertionError("误用模板")))
        self.model = self.enterContext(patch.object(workflow.ChatOpenAI, "ainvoke"))
        self.create = self.enterContext(patch.object(workflow.SupersetMcpAdapter, "create"))

    async def ask(self, question, replies, *calls):
        self.model.side_effect = [SimpleNamespace(content=json.dumps(r, ensure_ascii=False)) for r in replies]
        remaining = list(calls)

        async def invoke(names, payload):
            self.assertTrue(remaining, f"未预期的 MCP 调用 {names}")
            name, response = remaining.pop(0)
            self.assertEqual(names, (name,))
            return response, ToolTrace(tool_name=name, payload=payload, response_excerpt="offline")

        self.create.return_value = SimpleNamespace(discovery={}, invoke_first_available=invoke)
        result = await workflow.DemoAgentWorkflow(CONFIG).run(question)
        self.assertFalse(remaining)
        self.assertEqual(self.model.await_count, len(replies))
        self.prompts = [call.args[0] for call in self.model.await_args_list]
        self.assertNotIn(CONFIG.openai_api_key, result.model_dump_json())
        return result

    async def test_model_query_reaches_mcp_after_validation(self):
        result = await self.ask(QUESTION, [INTENT, PLAN, FILTERED], ("execute_sql", {"rows": [RATE]}))
        self.assertEqual((result.route, result.outcome), ("query", "success"))
        self.assertIn("85.71%", result.final_message)
        for prompt in self.prompts:
            self.assertIn('["Refund","reversal","Settlement"]', prompt)
            self.assertIn("JSON schema:", prompt)
        self.assertIn('["FeeLine","forApplication","Application"]', self.prompts[1])
        self.assertIn('"reversal":"setl_hos_id"', self.prompts[2])
        payload = result.tool_traces[0].payload
        self.assertEqual((payload["database_id"], payload["schema"]), (42, "main"))
        self.assertEqual(payload["sql"], result.sql_plan.sql)
        self.assertIn("observed", payload["sql"])
        self.assertIn("'常州明澜医院'", payload["sql"])
        self.assertNotIn(":hospital", payload["sql"])

    async def test_invalid_sql_cannot_fall_back_to_template(self):
        result = await self.ask(QUESTION, [INTENT, PLAN] + [{"sql": "DELETE FROM SETL_INFO"}] * 3)
        self.assertEqual(result.outcome, "error")
        self.assertFalse(result.tool_traces)
        self.assertIsNone(result.sql_plan)
        self.assertIn("DELETE FROM SETL_INFO", self.prompts[-1])

    async def test_knowledge_uses_definition_without_mcp(self):
        answer = "本次冲退关联率按同机构同系统匹配 SETL_REFD_INFO.setl_hos_id。"
        result = await self.ask("本次冲退关联率怎么算？", [
            dict(route="knowledge", metrics=["reversal"]), {"answer": answer}])
        self.assertEqual((result.route, result.final_message), ("knowledge", answer))
        self.assertIn("SETL_REFD_INFO.setl_hos_id", self.prompts[1])
        self.create.assert_not_awaited()

    async def test_dashboard_search_retries_without_object_type(self):
        result = await self.ask("打开退费看板", [dict(route="report", dashboard="退费看板", metrics=[])],
                                ("list_dashboards", {"dashboards": []}),
                                ("list_dashboards", {"dashboards": [{"id": 1, "dashboard_title": "退费"}]}),
                                ("get_dashboard_info", {"url": "https://offline.invalid/dashboard/1/"}))
        self.assertEqual([t.payload["search"] for t in result.tool_traces[:2]], ["退费看板", "退费"])
        self.assertEqual(result.publish_result.dashboard_id, 1)

    async def test_plan_with_wrong_role_stops_before_discovery(self):
        bad = dict(PLAN, operations=[dict(PLAN["operations"][0], relations=["original"])])
        result = await self.ask(QUESTION, [INTENT, bad, bad])
        self.assertEqual(result.outcome, "error")
        self.assertIn("summary", result.final_message)
        self.create.assert_not_awaited()

    async def test_mismatched_dataset_stops_before_explore_link(self):
        intent = dict(route="report", metrics=["reversal"], chart=True)
        detail = dict(database_id=42, columns=[{"column_name": k} for k in RATE])
        result = await self.ask("按医院画本次冲退关联率柱状图",
                                [intent, dict(PLAN, visualization="bar"), {"sql": SUMMARY.format(where="")}],
                                ("execute_sql", {"rows": [RATE]}), ("get_dataset_info", detail),
                                ("query_dataset", {"data": [dict(RATE, reversal_matched=7, reversal_pct=100)]}))
        self.assertEqual((result.route, result.outcome), ("report", "error"))
        self.assertEqual(result.tool_traces[-1].payload["dataset_id"], 7)
        self.assertIn("停止生成链接", result.final_message)
        self.assertIsNone(result.publish_result)
