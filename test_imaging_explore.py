"""离线测试只模拟两个网络边界，使用真实的 OWL 和 SQL 校验。"""
import json
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from chatbi_demo_agent.config import DemoAgentConfig
from chatbi_demo_agent.imaging_explore import Decision, catalog, explore, ontology, validate
from chatbi_demo_agent.models import ToolTrace
from chatbi_demo_agent.workflow import DemoAgentWorkflow


CONFIG = DemoAgentConfig("test", "offline", None, None, None, False, "http://offline.invalid",
                         imaging_database_id=1, imaging_explore_database_id=9, preview_limit=2)
READ = dict(action="execute_sql", purpose="查看项目名称", entities=["Study"],
            sql="SELECT DISTINCT proj_name FROM dwd_dp_study_info")
STOP = dict(action="finish", purpose="数据齐全", entities=None, relations=None, sql=None, answer="查询完成")
LINK = """WITH a AS (SELECT DISTINCT organ_code, link_id FROM dwd_dp_apply_info)
SELECT s.proj_name FROM dwd_dp_study_info s JOIN a
ON a.link_id=s.link_id AND a.organ_code=s.organ_code"""


class ExplorationTests(unittest.IsolatedAsyncioTestCase):
    async def test_plain_directory_uses_same_loop_without_owl(self):
        table = "dwd_dp_study_info"
        data = {"entities": {table: {"table": table, "fields": {"proj_name": "项目名称"}}},
                "relations": {}}
        invoke = AsyncMock(side_effect=[Decision(**{**READ, "entities": [table]}), Decision(**STOP)])
        trace = ToolTrace(tool_name="execute_sql", payload={}, response_excerpt="")
        call = AsyncMock(return_value=({"rows": [{"proj_name": "检查甲"}]}, trace))
        adapter = SimpleNamespace(discovery={"available": ["execute_sql"]}, invoke_first_available=call)
        with patch("chatbi_demo_agent.imaging_explore.ontology", side_effect=AssertionError("意外读取 OWL")), \
                patch("chatbi_demo_agent.workflow.SupersetMcpAdapter.create", return_value=adapter):
            result = await explore("查看项目", CONFIG, invoke, directory=data)
        self.assertEqual(result["outcome"], "success")
        self.assertIn("检查甲", invoke.await_args.args[1])
        call.assert_awaited_once()

    def test_ontology_and_actual_join_keys(self):
        schema = ontology().schema
        model = catalog(schema)
        plan = Decision(**{**READ, "sql": LINK, "entities": ["Study", "Application"],
                           "relations": ["requestsStudy"]})
        self.assertIn("dwd_dp_apply_info", validate(plan, model, []))
        reduced = replace(schema, predicates={k: v for k, v in schema.predicates.items() if k != "requestsStudy"})
        with self.assertRaisesRegex(ValueError, "没有可用关系"):
            validate(plan, catalog(reduced), [])
        with self.assertRaisesRegex(ValueError, "连通"):
            validate(plan.model_copy(update={"relations": None}), model, [])
        for bad in (LINK.split(" AND ")[0], LINK.replace("a.link_id", "a.organ_code"),
                    LINK.replace(" AND ", " OR "), LINK.replace("s.proj_name", "s.name")):
            with self.subTest(bad), self.assertRaises(ValueError):
                validate(plan.model_copy(update={"sql": bad}), model, [])

    def test_correlated_query_must_match_both_keys(self):
        model = catalog(ontology().schema)
        sql = """SELECT s.proj_name FROM dwd_dp_study_info s WHERE EXISTS
                 (SELECT 1 FROM dwd_dp_report_info r WHERE r.link_id=s.link_id AND r.organ_code=s.organ_code)"""
        plan = Decision(**{**READ, "sql": sql, "entities": ["Study", "Report"], "relations": ["reportsStudy"]})
        self.assertIn("EXISTS", validate(plan, model, []))
        with self.assertRaises(ValueError):
            validate(plan.model_copy(update={"sql": sql.replace(" AND r.organ_code=s.organ_code", "")}), model, [])

    async def ask(self, decisions, results=(), config=CONFIG):
        model = AsyncMock(side_effect=[SimpleNamespace(content=json.dumps(d)) for d in decisions])
        self.mcp = AsyncMock(side_effect=[(r, ToolTrace(tool_name="execute_sql", payload={}, response_excerpt=""))
                                         for r in results])
        adapter = SimpleNamespace(discovery={"available": ["execute_sql"]}, invoke_first_available=self.mcp)
        with patch("chatbi_demo_agent.workflow.ChatOpenAI") as llm, \
                patch("chatbi_demo_agent.workflow.SupersetMcpAdapter.create", return_value=adapter), \
                patch("chatbi_demo_agent.workflow.classify", side_effect=AssertionError("旧分支")):
            llm.return_value.ainvoke = model
            self.result = await DemoAgentWorkflow(config).run("新问题", explore=True)
        return [c.args[0] for c in model.await_args_list]

    async def test_observed_value_only_and_variable_rounds(self):
        query = {**READ, "sql": READ["sql"] + " WHERE proj_name='未见项目甲'"}
        prompts = await self.ask([STOP, query, READ, query, STOP],
                                 [{"rows": [{"proj_name": "未见项目甲"}]}, {"rows": []}])
        self.assertEqual((self.result.route, self.result.outcome), ("explore", "success"))
        self.assertNotIn("未见项目甲", prompts[0])
        self.assertIn("需要成功的查询", prompts[1])
        self.assertIn("只允许已观察", prompts[2])
        self.assertIn('"proj_name": "未见项目甲"', prompts[3])
        self.assertEqual(self.mcp.await_count, 2)
        self.assertEqual(self.mcp.await_args.args[1]["database_id"], 9)

    async def test_no_query_needed_for_clarification(self):
        await self.ask([{**STOP, "action": "clarify"}])
        self.assertEqual(self.result.outcome, "needs_clarification")
        self.mcp.assert_not_awaited()

    async def test_never_fallback_or_answer_on_partial_data(self):
        for config in (replace(CONFIG, imaging_explore_database_id=None), replace(CONFIG, openai_api_key="")):
            self.assertFalse(await self.ask([], config=config))
            self.assertEqual(self.result.outcome, "error")
        for result in ({"rows": [], "truncated": True}, {"rows": [{}] * 3}, {"success": False}):
            await self.ask([READ], [result])
            self.assertEqual(self.result.outcome, "error")

    async def test_bounded_rejections(self):
        prompts = await self.ask([{**READ, "sql": "DELETE FROM dwd_dp_study_info"}] * 8)
        self.assertEqual(len(prompts), 8)
        self.assertEqual(self.result.outcome, "error")
        self.mcp.assert_not_awaited()
