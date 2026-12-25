"""用 ChatBI 组装模型请求、校验回答、执行 SQLite 预览。保留实际请求与回答供离线重放。"""
import asyncio
import json
from types import SimpleNamespace

from pydantic import BaseModel
from chatbi_demo_agent.config import DemoAgentConfig
from chatbi_demo_agent.models import VirtualDatasetPlan
from chatbi_demo_agent.tool_contract import build_execute_sql_input
from chatbi_demo_agent.workflow import DemoAgentWorkflow

from snapshots import CLOUD, HERE, QUESTION, SOURCE, snapshot


def pretty(data):
    return json.dumps(data, ensure_ascii=False, indent=2)


class Exchange:
    """每次独立模型调用只读对应提示词。回答保存为同名 JSON，再次运行即回放。"""
    def __init__(self, name):
        self.name = name

    async def ainvoke(self, prompt):
        request = HERE / f"{self.name}.prompt.txt"
        response = HERE / f"{self.name}.json"
        if not request.exists():
            request.write_text(prompt)
        if request.read_text() != prompt:
            raise ValueError(f"{self.name} 的输入已变化，请重新生成回答")
        if not response.exists():
            raise SystemExit(f"待模型读取 {request} 并返回 {response.name}")
        return SimpleNamespace(content=response.read_text())


async def query(workflow, name, instructions, with_source=False):
    workflow._llm = Exchange(name)
    plan = await workflow._invoke_json_model(VirtualDatasetPlan, instructions)
    payload = build_execute_sql_input(1, plan.sql, schema_name="main")
    (HERE / f"{name}.sql").write_text(plan.sql.strip() + "\n")
    results = {}
    for stage in ("gap", "wrong_line", "restored"):
        with snapshot(stage, with_source) as db:
            rows = [dict(row) for row in db.execute(payload["sql"])]
            status, reason = workflow._classify_sql_result({"rows": rows})
            if status == "error":
                raise ValueError(reason)
            results[stage] = rows
    return results


class Explanation(BaseModel):
    finding: str
    study: str
    attribution: str


def chatbi():
    config = DemoAgentConfig("offline", "recorded", None, None, None, False,
                             "http://localhost", read_only=True)
    return DemoAgentWorkflow(config)


async def run():
    workflow = chatbi()
    cloud = await query(workflow, "cloud", f"""问题：{QUESTION}
当前只能查影像云接收表，写一条 SQLite 只读查询，简洁缩进。
{pretty(CLOUD)}
以医院名筛选全批。每条 SETL_REFD_INFO 计一笔退费。
按同 organ_code、system_id 匹配 SETL_INFO.setl_hos_id。
本次冲退取退费表 setl_hos_id，原缴费取 init_setl_hos_id。任一明细命中即算一次。
先算本次冲退关联率，再定位未命中的退费。沿原单明细的 organ_code + rpt_no
查检查候选，按申请去重。原单可有多项检查，候选不能直接定为被退项目。
输出 organ_code, system_id, refund_count, matched_count, pct (百分数两位),
original_id, reversal_id, rpt_no, link_id, proj_name。全命中时仍保留汇总行。
按冲退流水、申请号升序。不要把问题中的百分数写成查询条件。""")
    workflow._llm = Exchange("cloud_answer")
    intro = f"""{QUESTION}
你只有云端查询结果。用中文按实际证据回答，区分可以确定的事实与待核查部分。
"""
    initial = await workflow._invoke_json_model(Explanation, intro + pretty(cloud["gap"]))

    source = await query(workflow, "source", f"""问题：{QUESTION}
云端的初查结果如下，同一笔退费可能有多个候选。
{pretty(cloud['gap'])}
现在开放同批源端。写一条只读 SQLite 查询核实初查中这笔退费，简洁缩进。
云端表 {pretty(CLOUD)}
源端表 {pretty(SOURCE)}
在源端用机构、data_source（即收费 system_id）、本次冲退流水找到冲退明细。
按同机构、同系统、init_feedetl_sn 匹配原行 feedetl_sn，复核原行属于原单，
申请、项目、单价一致，数量相反。按机构和 rpt_no 查源端申请，再按 link_id 查检查。
对照云端 SETL_INFO，按机构、收费系统、流水、明细号判断该行是否已收到。
输出 reversal_id, original_id, reversal_line, original_line, amount_yuan,
rpt_no, link_id, proj_name, pair_ok (0/1), cloud_received (0/1)。""", with_source=True)
    summary = f"""{QUESTION}
初查为影像云收到的数据，复核为同批源端与接收端的逐行对账。此处没有传输日志。
请按证据用中文回答，并指出还有哪些环节不能确定。
"""
    rows = f"初查：{pretty(cloud['gap'])}\n复核：{pretty(source['gap'])}"
    workflow._llm = Exchange("source_answer")
    raw = await workflow._invoke_json_model(Explanation, summary + rows)
    glossary = "数据字典：rpt_no 表示检查申请单编号。\n"
    workflow._llm = Exchange("corrected_answer")
    final = await workflow._invoke_json_model(Explanation, summary + glossary + rows)
    workflow._llm = Exchange("label_answer")
    labelled = await workflow._invoke_json_model(Explanation, intro + glossary + pretty(cloud["gap"]))
    result = {"cloud": cloud, "initial": initial.model_dump(), "labelled": labelled.model_dump(),
              "source": source, "raw": raw.model_dump(), "final": final.model_dump()}
    (HERE / "direct.json").write_text(pretty(result) + "\n")
    print(pretty(result))


if __name__ == "__main__":
    asyncio.run(run())
