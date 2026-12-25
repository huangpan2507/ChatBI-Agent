"""ChatBI 示例入口。正常清单来自一致的图，冲突检测来自独立的提案沙箱。"""
import asyncio
import json
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing

from pydantic import BaseModel
from chatbi_demo_agent import tool_contract as tools
from chatbi_demo_agent.config import DemoAgentConfig
from chatbi_demo_agent.mcp_adapter import SupersetMcpAdapter
from chatbi_demo_agent.workflow import DemoAgentWorkflow
from .graph import DB, HERE, save


class Answer(BaseModel):
    summary: str
    proposal: str


async def enrich():
    config = DemoAgentConfig.from_env()
    items = json.loads((HERE / "items.json").read_text())
    studies = sorted({s for s, _, _ in items})
    assert all(re.fullmatch("[0-9a-f]{32}", s) for s in studies)
    ids = ",".join(f"'{s}'" for s in studies)
    sql = ("SELECT link_id,organ_name,proj_name,dev_code FROM dwd_dp_study_info "
           f"WHERE link_id IN ({ids}) ORDER BY link_id")
    adapter = await SupersetMcpAdapter.create(config)
    payload = tools.build_execute_sql_input(config.imaging_database_id, sql, limit=200, schema_name="main")
    out, trace = await adapter.invoke_first_available((tools.EXECUTE_SQL,), payload)
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        assert out["success"] and out["rows"] == [dict(r) for r in db.execute(sql)]
    rows = {r["link_id"]: r for r in out["rows"]}
    assert sorted(rows) == studies
    totals = defaultdict(Counter)
    for r in rows.values():
        totals[r["organ_name"]]["检查"] += 1
    for s, item, priority in items:
        c = totals[rows[s]["organ_name"]]
        c[item.split("/")[0]] += 1
        c["优先资料"] += int(priority)
    save("mcp.json", dict(discovery=adapter.discovery, tool=trace.tool_name, input=payload,
                          output=out, hospitals=totals))
    print(totals, flush=True)
    return totals


async def answer():
    totals = await enrich()
    conflict = json.loads((HERE / "conflict.json").read_text())
    counts = json.loads((HERE / "comparison.json").read_text())["runs"]["expanded"]["counts"]
    prompt = ("医保影像云合成教学案例。哪些检查的资料应复核，各医院各多少份？"
              "本次冲退涉及或有二审时间任一即可入选，两者都有则优先。"
              "报告记录和每个 OSS 对象各计一份。按给定的计算结果解释，分清检查数和资料数。"
              "另一个部门提议设备 CZ02DR01 资料免复核。优先和免复核互斥。"
              "请根据沙箱冲突数说明能否直接采用，不能自行裁决优先级或认定违规。"
              + json.dumps(dict(正常清单=counts, 分院=totals, 提案冲突数=len(conflict["messages"])), ensure_ascii=False))
    steps = []
    workflow = DemoAgentWorkflow(DemoAgentConfig.from_env())
    result = await workflow._invoke_json_model(Answer, prompt, steps=steps, label="复核范围和提案冲突")
    save("llm.json", dict(steps=steps, answer=result.model_dump()))
    print(result)


if __name__ == "__main__":
    asyncio.run(answer())
