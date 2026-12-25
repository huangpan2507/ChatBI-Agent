"""把本体组的诊断结果交给 ChatBI 表达，逐项核对两条路径的观测值。"""
import asyncio
import json

from direct import Exchange, Explanation, chatbi, pretty
from snapshots import HERE, QUESTION


async def explain(graph):
    source = graph["source"]
    facts = {"接收端": graph["cloud_only"], "源端冲退行": source["reversal_line"],
             "源端原行": source["original_line"], "接收明细与规则结果": graph["before"]}
    workflow = chatbi()
    workflow._llm = Exchange("ontology_answer")
    return await workflow._invoke_json_model(Explanation, f"""{QUESTION}
按下列已核验的同批事实用中文回答。本体图来自源端，金额单位为分。
gap 表示缺口，request_review 是核查提议。此处没有传输日志。
请区分可以确定的事实与待核查部分。
{pretty(facts)}""")


def compare(direct, graph):
    gap = graph["cloud_only"]
    rows = direct["cloud"]["gap"]
    for row in rows:
        for field in ("organ_code", "system_id", "original_id", "reversal_id", "refund_count", "matched_count", "pct"):
            assert row[field] == gap[field], field
    candidates = [{key: row[key] for key in ("rpt_no", "link_id", "proj_name")} for row in rows]
    assert sorted(candidates, key=lambda r: r["rpt_no"]) == gap["candidates"]
    line = graph["source"]["reversal_line"]
    for stage, state in (("gap", "before"), ("wrong_line", "wrong_line"), ("restored", "after")):
        source, = direct["source"][stage]
        assert source["reversal_id"] == gap["reversal_id"] and source["original_id"] == gap["original_id"]
        assert source["reversal_line"] == line["serial"] and source["original_line"] == line["oldSerial"]
        assert source["rpt_no"] == line["request"] and source["link_id"] == line["study"]
        assert source["proj_name"] == line["exam"] and source["amount_yuan"] * 100 == line["fen"]
        assert source["pair_ok"] == 1
        received = graph[state]["received"]["reversal"]
        assert source["cloud_received"] == any(row[0] == line["serial"] for row in received)
        pct = direct["cloud"][stage][0]["pct"]
        assert pct == graph[state]["pct"]
        print(stage, pct, source["cloud_received"], graph[state]["state"])


if __name__ == "__main__":
    graph = json.loads((HERE / "ontology.json").read_text())
    print(asyncio.run(explain(graph)).model_dump_json(indent=2))
    compare(json.loads((HERE / "direct.json").read_text()), graph)
