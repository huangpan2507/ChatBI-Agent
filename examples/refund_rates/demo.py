"""用 ChatBI 的意图解析和 SQL 预览链路，重放两轮独立模型的回答。"""
import asyncio
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

from chatbi_demo_agent.config import DemoAgentConfig
from chatbi_demo_agent.models import ToolTrace, VirtualDatasetPlan
from chatbi_demo_agent.workflow import DemoAgentWorkflow

from cases import TABLES, verify

HERE = Path(__file__).resolve().parent
QUESTION = "各医院的原缴费关联率和本次冲退关联率分别是多少？"


def bind(intent, db):
    catalog = json.loads((HERE / "ontology.json").read_text())
    if not catalog["conforms"] or set(intent.metrics) != set(catalog["metrics"]):
        raise ValueError("需要复核本体版本或指标名称")
    if intent.dimensions != ["医院"] or intent.filters or intent.time_range:
        raise ValueError("本例仅统计整批数据，按医院分组")
    columns = {}
    for table, fields in TABLES.items():
        types = {r["name"]: r["type"] for r in db.execute(f"PRAGMA table_info({table})")}
        columns[table] = {field: types[field] for field in fields.split(", ")}
    bound = intent.model_copy(update={
        "mode": "custom_sql", "schema_name": "main", "source_tables": list(columns),
    })
    paths = {name: catalog["metrics"][name] for name in intent.metrics}
    return bound, columns, paths


def sql_prompt(intent, columns, paths):
    return f"""请生成一条只读 SQLite 查询，可用 WITH。用户意图如下。
{intent.model_dump_json(indent=2)}
可用接口及列
{json.dumps(columns, ensure_ascii=False, indent=2)}
第二讲本体与接口映射
{json.dumps(paths, ensure_ascii=False, indent=2)}
人工约定
- Hospital 取机构维表，以 organ_code 识别，显示 organ_name。列出全部医院。
- Refund 是 SETL_REFD_INFO 的一行。分母为本院收到的全部 Refund，任一侧缺失也保留。
- Settlement 在接口 SETL_INFO 中一条费用明细一行。每个角色独立判断是否存在至少一行。
  要求同 organ_code、同 system_id，且该角色的 refund_field 值等于 SETL_INFO.setl_hos_id。
  同一角色每笔退费最多计一次。
- 一院一行，按机构代码升序。输出 organ_code, organ_name, refund_count, original_count,
  reversal_count, original_pct, reversal_pct。百分数用 0 到 100 的数值，四舍五入到两位。
  无退费时笔数为 0，两率为 NULL。
- dataset_name 给出中文标题，reason 简述如何防止重复计数。"""


class RecordedModel:
    async def ainvoke(self, prompt):
        name = "plan" if '"title": "VirtualDatasetPlan"' in prompt else "intent"
        prompt_file = HERE / f"{name}.prompt.txt"
        if prompt_file.read_text() != prompt:
            raise ValueError(f"{name} 输入与保存的提示词不一致，不能复用旧回答")
        return SimpleNamespace(content=(HERE / f"{name}.json").read_text())


class LessonWorkflow(DemoAgentWorkflow):
    async def _invoke_json_model(self, schema, prompt):
        # 原版 SQL 提示词针对检查模态和日期。只替换本次 SQL 请求。
        if schema is VirtualDatasetPlan:
            prompt = self.lesson_prompt
        return await super()._invoke_json_model(schema, prompt)


class LocalPreview:
    def __init__(self, db):
        self.db = db

    async def invoke_first_available(self, names, payload):
        sql = payload["sql"]
        rows = [dict(row) for row in self.db.execute(sql)]
        checked = verify(self.db, sql)
        if rows != checked["complete"]:
            raise ValueError("源库预览与核验输出不符")
        trace = ToolTrace(tool_name=names[0], payload=payload, response_excerpt=str(rows))
        return {"rows": rows, "checks": checked}, trace


async def run(db):
    config = DemoAgentConfig("offline", "replay", None, None, None, False,
                             "http://localhost", read_only=True, sql_fix_max_attempts=1)
    workflow = LessonWorkflow(config)
    workflow._llm = RecordedModel()
    parsed = await workflow._parse_request({"user_request": QUESTION})
    intent, columns, paths = bind(parsed["intent"], db)
    workflow.lesson_prompt = sql_prompt(intent, columns, paths)
    plan, preview, traces, stop, _ = await workflow._author_sql_with_fixloop(
        LocalPreview(db), 1, "main", intent, columns)
    if stop or not plan:
        raise ValueError(stop)
    control = VirtualDatasetPlan.model_validate_json((HERE / "control.json").read_text())
    same_results = verify(db, control.sql) == preview["checks"]
    (HERE / "query.sql").write_text(plan.sql + "\n")
    result = {"route_before": workflow._route_after_parse(parsed),
              "route_after": workflow._route_after_parse({"intent": intent}),
              "control_matches_all_scenarios": same_results,
              "execute_sql": traces[0].payload, "scenarios": preview["checks"]}
    (HERE / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(preview["rows"], ensure_ascii=False, indent=2))
    print("核验通过", *preview["checks"])
    print("去掉关系和口径的对照组，所有场景结果相同", same_results)


if __name__ == "__main__":
    path = Path(sys.argv[1]).resolve()
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        asyncio.run(run(conn))
