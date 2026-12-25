"""可选的 ChatBI 解读。只发送教学数据的汇总和证明变化。"""
import asyncio
import json
from pydantic import BaseModel
from chatbi_demo_agent.config import DemoAgentConfig
from chatbi_demo_agent.workflow import DemoAgentWorkflow
from .source import HERE, save


class Answer(BaseModel):
    charges: str
    evidence_changes: str
    limits: str


async def main():
    trace = json.loads((HERE / "trace.json").read_text())
    rows = json.loads((HERE / "snapshot.json").read_text())["rows"]
    case = trace["evidence"]["bindings"]
    study, = [r for r in rows["Study"] if r["key"] == case["S"]]
    lines = sorted([r for r in rows["FeeLine"] if r["forApplication_key"] == case["A"]],
                   key=lambda r: next(b["recordedAt"] for b in rows["Settlement"] if b["key"] == r["billedOn_key"]))
    data = dict(检查=study["examName"], 按时间排序的行金额分=[r["lineFen"] for r in lines], 规则=trace["rules"],
                事件=[dict(操作=s["event"], 结论=s["apps"], 佐证路径=list(s["proofs"].get("supported(S)", {}).get("via", {})))
                      for s in trace["timeline"]])
    prompt = ("医保影像云合成教学案例。两笔正收费能解释为冲退后重收吗？输入金额单位为分，"
              "回答时换算成人民币元并明确写出单位。用给定事实简短解释净额、"
              "撤回报告、再撤一个对象和撤冲退行对三个应用的不同影响。引用规则编号。"
              "注意事件顺序，撤冲退行之前两类影像证据都已恢复。失去证据只表示无法确认。"
              "证据撤回仅为模拟，不能认定违规或漏传，不自动解除预警。只按给定结论解释。\n"
              + json.dumps(data, ensure_ascii=False))
    steps = []
    workflow = DemoAgentWorkflow(DemoAgentConfig.from_env())
    answer = await workflow._invoke_json_model(Answer, prompt, steps=steps, label="解释跨应用证据")
    save("llm.json", dict(steps=steps, answer=answer.model_dump()))
    print(answer)


if __name__ == "__main__":
    asyncio.run(main())
