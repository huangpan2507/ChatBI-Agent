"""运行四种问法，按需再打开一张已登记的看板。仅对指定的合成教学库运行。"""
import argparse
import asyncio
import json
from dataclasses import replace

from chatbi_demo_agent.config import DemoAgentConfig
from chatbi_demo_agent.workflow import DemoAgentWorkflow


QUESTIONS = {
    "knowledge": "本次冲退关联率怎么算？",
    "query": "各医院的原缴费关联率和本次冲退关联率分别是多少？",
    "reasoning": "为什么常州明澜医院的本次冲退关联率只有85.71%？具体是哪一笔？对应哪项检查？是不是医院漏传了数据？",
    "report": "按医院展示原缴费关联率和本次冲退关联率对比图",
}


async def run(dashboard, require_model=False):
    config = replace(DemoAgentConfig.from_env(), auto_publish=False)
    if require_model and not config.openai_api_key:
        raise SystemExit("实跑需要 OPENAI_API_KEY，不能使用离线模板。")
    if not config.imaging_database_id or not config.superset_mcp_url:
        raise SystemExit("演示取数需要 IMAGING_DATABASE_ID 和 SUPERSET_MCP_URL。")
    workflow = DemoAgentWorkflow(config)
    cases = dict(QUESTIONS)
    if dashboard:
        cases["dashboard"] = f"打开{dashboard}看板"
    results = {}
    for case, question in cases.items():
        result = await workflow.run(question)
        expected = "report" if case == "dashboard" else case
        if require_model and not any(s["step"].startswith("LLM · ") for s in result.steps):
            raise RuntimeError(f"{case} 缺少模型调用记录")
        if result.route != expected or result.outcome != "success":
            raise RuntimeError(f"{case} → {result.outcome}，{result.final_message}")
        results[case] = {
            "request": question, "route": result.route, "outcome": result.outcome,
            "steps": result.steps, "tools": [trace.tool_name for trace in result.tool_traces],
            "answer": result.final_message,
        }
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-model", action="store_true", help="无真实模型时直接停止")
    parser.add_argument("--dashboard", help="另行验证打开看板，填标题主体，例如 医保影像云关联率")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(run(args.dashboard, args.require_model)), ensure_ascii=False, indent=2))
