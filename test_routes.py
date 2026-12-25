"""离线执行真实工作流和 Semantica。MCP 只允许按测试给出的顺序调用。"""
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from chatbi_demo_agent.config import DemoAgentConfig
from chatbi_demo_agent.imaging_model import Intent
from chatbi_demo_agent.mcp_adapter import SupersetMcpAdapter
from chatbi_demo_agent.models import ToolTrace, UserIntent, VirtualDatasetPlan
from chatbi_demo_agent.workflow import DemoAgentWorkflow


CONFIG = DemoAgentConfig(
    openai_api_key="", openai_model="offline", openai_base_url=None, openai_reasoning_effort=None,
    openai_use_responses_api=None, openai_store=None, superset_mcp_url="https://offline.invalid/mcp",
    read_only=True, imaging_database_id=42, imaging_schema="main", imaging_dataset_id=7,
)
RATE = dict(organ_code="A", organ_name="常州明澜医院", refund_count=7,
            original_matched=7, reversal_matched=6, original_pct=100, reversal_pct=85.71)
GAP = dict(organ_code="A", system_id="HIS1", original_id="100", reversal_id="101")
LINE = dict(GAP, reversal_line="1012", original_line="1002", amount_yuan=-80,
            rpt_no="jz102", link_id="DR1", proj_name="DR右髋关节正侧位", row_count=1, pair_ok=1)
WHY = "为什么常州明澜医院的本次冲退关联率只有85.71%？具体是哪一笔？对应哪项检查？是不是医院漏传了数据？"
CHART = "请画各医院本次冲退关联率对比图"


def sql(*rows):
    return "execute_sql", {"rows": list(rows)}


class RouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_gateway_uses_each_discovered_argument_schema(self):
        catalog = {"tools": [
            {"name": "get_chart_type_schema", "inputSchema": {"properties": {"chart_type": {}}}},
            {"name": "execute_sql", "inputSchema": {"properties": {"request": {}}}},
        ]}
        search = SimpleNamespace(name="search_tools", ainvoke=AsyncMock(return_value=catalog))
        call = SimpleNamespace(name="call_tool", ainvoke=AsyncMock(return_value={"ok": True}))
        client = SimpleNamespace(get_tools=AsyncMock(return_value=[search, call]))
        with patch("chatbi_demo_agent.mcp_adapter.MultiServerMCPClient", return_value=client):
            adapter = await SupersetMcpAdapter.create(CONFIG)
        await adapter.invoke_first_available(("get_chart_type_schema",), {"chart_type": "xy"})
        call.ainvoke.assert_awaited_with({"name": "get_chart_type_schema", "arguments": {"chart_type": "xy"}})
        await adapter.invoke_first_available(("execute_sql",), {"sql": "SELECT 1"})
        call.ainvoke.assert_awaited_with({"name": "execute_sql", "arguments": {"request": {"sql": "SELECT 1"}}})

    async def ask(self, question, *calls, **settings):
        config = replace(CONFIG, **settings)
        remaining = list(calls)

        async def invoke(names, payload):
            self.assertTrue(remaining, f"未预期的 MCP 调用 {names}")
            name, response = remaining.pop(0)
            self.assertEqual(names, (name,))
            return response, ToolTrace(tool_name=name, payload=payload, response_excerpt="offline")

        adapter = SimpleNamespace(discovery={}, invoke_first_available=invoke)
        with (patch.dict("os.environ", LANGSMITH_TRACING="false", LANGCHAIN_TRACING_V2="false"),
              patch("socket.getaddrinfo", side_effect=AssertionError("禁止解析网络地址")),
              patch("socket.socket.connect", side_effect=AssertionError("禁止访问网络")),
              patch("chatbi_demo_agent.workflow.ChatOpenAI"),
              patch.object(SupersetMcpAdapter, "create", return_value=adapter) as create):
            result = await DemoAgentWorkflow(config).run(question)
        if calls:
            create.assert_awaited_once_with(config)
        else:
            create.assert_not_awaited()
        self.assertFalse(remaining)
        self.assertEqual([trace.tool_name for trace in result.tool_traces], [name for name, _ in calls])
        return result

    async def test_knowledge_needs_no_mcp_or_database(self):
        result = await self.ask("原缴费和本次冲退关联率怎么算？", imaging_database_id=None, superset_mcp_url="")
        self.assertEqual((result.route, result.outcome), ("knowledge", "success"))
        self.assertIn("SETL_REFD_INFO.init_setl_hos_id", result.final_message)
        self.assertIn("SETL_REFD_INFO.setl_hos_id", result.final_message)
        self.assertIsNone(result.sql_plan)

    async def test_query_only_executes_read_only_sql(self):
        statement = {"statements": [{"data": {"rows": [RATE]}}]}
        result = await self.ask("常州明澜医院有几笔退费？", ("execute_sql", statement),
                                read_only=False, auto_publish=True)
        self.assertEqual((result.route, result.outcome), ("query", "success"))
        self.assertIn("7 笔", result.final_message)
        payload = result.tool_traces[0].payload
        self.assertEqual((payload["database_id"], payload["schema"]), (42, "main"))
        self.assertIn("organ_name = '常州明澜医院'", payload["sql"])
        self.assertNotRegex(payload["sql"], r"(?i)\b(create|update|insert|delete|drop|alter)\b")
        self.assertIsNone(result.chart_plan)
        self.assertIsNone(result.publish_result)

    async def test_unsupported_scope_and_missing_binding_do_not_query(self):
        self.assertEqual((await self.ask("本月各医院退费笔数")).outcome, "needs_clarification")
        self.assertEqual((await self.ask("各医院退费笔数", imaging_database_id=None)).outcome, "error")
        self.assertEqual((await self.ask("各医院退费笔数", sql())).outcome, "no_data")
        self.assertEqual((await self.ask("各医院退费笔数", imaging_database_id=None,
                                         openai_api_key="offline")).outcome, "error")
        result = await self.ask("明澜有几笔退费？", sql(RATE))
        self.assertIn("INSTR(organ_name, '明澜')", result.sql_plan.sql)
        self.assertIn("7 笔", result.final_message)

    async def test_diagnosis_uses_evidence_without_chart(self):
        result = await self.ask(WHY, sql(RATE), sql(GAP), sql(LINE))
        self.assertEqual((result.route, result.outcome), ("reasoning", "success"))
        self.assertIn("organ_name = '常州明澜医院'", result.sql_plan.sql)
        for detail in ("85.71%", "1012", LINE["proj_name"], "无法认定医院漏传"):
            self.assertIn(detail, result.final_message)
        self.assertEqual(result.steps[-1]["output"]["proof"][0]["rules"][0]["rule"], "R2")
        self.assertIsNone(result.chart_plan)

    async def test_diagnosis_with_missing_or_truncated_evidence(self):
        for response in ({"rows": []}, {"rows": [LINE], "truncated": True}, {"error": "拒绝访问"}):
            result = await self.ask(WHY, sql(RATE), sql(GAP), ("execute_sql", response))
            self.assertIn("无法确认对应检查", result.final_message)
            self.assertNotIn(LINE["proj_name"], result.final_message)
            self.assertEqual(result.steps[-1]["output"]["proof"], [])

    async def test_inconsistent_gaps_stop_before_evidence_lookup(self):
        for gaps in (sql(), sql(dict(GAP, organ_code="B"))):
            result = await self.ask(WHY, sql(RATE), gaps)
            self.assertEqual(result.outcome, "error")

    async def test_question_cannot_override_current_rate(self):
        result = await self.ask(WHY, sql(dict(RATE, reversal_matched=7, reversal_pct=100)))
        self.assertIn("100.00%", result.final_message)
        self.assertNotIn("85.71%", result.final_message)
        self.assertIn("未发现", result.final_message)

    async def test_read_only_chart_and_combined_request_reuse_results(self):
        for question, route, extra in ((CHART, "report", ()), (WHY + "再画图", "reasoning", (sql(GAP), sql(LINE)))):
            result = await self.ask(question, sql(RATE), *extra)
            self.assertEqual(result.route, route)
            self.assertEqual([m.name for m in result.chart_plan.metrics], ["reversal_pct"])
            self.assertEqual(result.chart_preview["imaging_rows"], [RATE])
            self.assertIsNone(result.publish_result)

    async def test_filtered_chart_does_not_link_to_all_hospitals(self):
        result = await self.ask("常州明澜医院本次冲退关联率柱状图", sql(RATE), read_only=False)
        self.assertEqual(result.chart_preview["imaging_rows"], [RATE])
        self.assertIsNone(result.publish_result)

    async def test_explore_link_requires_bound_dataset_and_does_not_publish(self):
        columns = [{"column_name": name} for name in ("organ_name", "reversal_pct")]
        url = "https://offline.invalid/explore"
        result = await self.ask(CHART, sql(RATE),
                                ("get_dataset_info", {"dataset": {"database_id": 42, "columns": columns}}),
                                ("get_chart_type_schema", {"chart_type": "xy", "schema": {"type": "object"}}),
                                ("generate_explore_link", {"url": url}),
                                read_only=False, auto_publish=True)
        self.assertEqual(result.publish_result.explore_url, url)
        for database_id, fields in ((99, columns), (42, columns[:1])):
            detail = {"database_id": database_id, "columns": fields}
            result = await self.ask(CHART, sql(RATE), ("get_dataset_info", detail), read_only=False)
            self.assertEqual(result.outcome, "error")
            self.assertIsNone(result.publish_result)
        detail = {"database_id": 42, "columns": columns, "is_virtual": True, "sql": "SELECT 1"}
        result = await self.ask(CHART, sql(RATE), ("get_dataset_info", detail), read_only=False)
        self.assertEqual(result.outcome, "error")
        self.assertIn("SQL 不一致", result.final_message)
        detail.pop("is_virtual")
        detail.pop("sql")
        result = await self.ask(CHART, sql(RATE), ("get_dataset_info", detail),
                                ("get_chart_type_schema", {"content": "validation error"}), read_only=False)
        self.assertEqual(result.outcome, "error")
        self.assertIsNone(result.publish_result)

    async def test_existing_dashboard_needs_no_sql_or_imaging_binding(self):
        question = "打开已有的退费看板"
        item = {"id": 123, "dashboard_title": "退费看板"}
        url = "https://offline.invalid/dashboard/123"
        result = await self.ask(question, ("list_dashboards", {"dashboards": [item]}),
                                ("get_dashboard_info", {"dashboard": dict(item, url=url)}),
                                imaging_database_id=None)
        self.assertEqual(result.route, "report")
        self.assertEqual(result.tool_traces[1].payload, {"identifier": 123})
        self.assertEqual(result.publish_result.dashboard_url, url)
        for hits, status in (([], "no_data"), ([item, dict(item, id=124)], "needs_clarification")):
            result = await self.ask(question, ("list_dashboards", {"dashboards": hits}))
            self.assertEqual(result.outcome, status)

    async def test_generic_read_only_query_never_creates_virtual_dataset(self):
        question = "统计检查单量"
        intent = UserIntent(original_request=question, goal="检查单量", dataset_keyword="检查",
                            mode="custom_sql", source_tables=["study"])
        plan = VirtualDatasetPlan(dataset_name="检查", sql="SELECT COUNT(*) AS n FROM dwd.study")
        with patch.object(DemoAgentWorkflow, "_invoke_json_model",
                          side_effect=[Intent(route="generic", metrics=[]), intent, plan]):
            result = await self.ask(question, ("list_databases", {"databases": [{"id": 42}]}),
                                    sql({"name": "study"}), sql({"Field": "id"}), sql({"n": 7}),
                                    openai_api_key="offline")
        self.assertEqual(result.outcome, "success")
        self.assertEqual(result.sql_plan.sql, plan.sql)
        self.assertIsNone(result.publish_result)
