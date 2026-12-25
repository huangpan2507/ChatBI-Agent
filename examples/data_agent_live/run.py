"""从同一个 /api/chat 入口提交自然语言，不传意图、案件键、查询语句或工具顺序。"""
import argparse
import json
from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from chatbi_demo_agent.server import app

QUESTIONS = {
    "knowledge": "医保影像云里，为什么核对一次冲退不能直接拿原缴费的所有检查？解释应沿哪条业务关系找到被冲销的检查，以及如何区分机构内的单号。只讲业务定义，无需查数。",
    "query": "各医院不同检查模态分别做了多少次检查，其中有二审时间的报告所对应的检查有多少次？按医院、模态列出，避免重复计数。",
    "reasoning": "常州市江南瑞和医院共有多少笔只含一条冲退明细的部分冲退？取冲退记账时间最近的一笔（如并列取退费键升序第一），核对冲退金额是否与被冲销的原费用行配平、对应哪项检查。请给出引用和单据依据，能否断定医院漏传？",
    "report": "请用柱状图展示各检查模态实际归档的影像对象数量，按影像对象计数，横轴用模态，说明哪种最多。只需预览，不要发布看板。",
}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="*", default=list(QUESTIONS))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    failed = []
    with TestClient(app) as client:
        for case in args.cases:
            payload = dict(request=QUESTIONS[case])
            start = datetime.now().astimezone()
            print(start.isoformat(), case, flush=True)
            response = client.post("/api/chat", json=payload)
            result = response.json()
            log = dict(start=start.isoformat(), end=datetime.now().astimezone().isoformat(),
                       path="/api/chat", input=payload, http=response.status_code, output=result)
            (args.out / f"{case}.json").write_text(json.dumps(log, ensure_ascii=False, indent=2)+"\n")
            print(result.get("route"), result.get("outcome"), str(result.get("final_message",result.get("error")))[:175],
                  [s["step"] for s in result.get("steps", [])], flush=True)
            if not response.is_success or result["route"] != case or result["outcome"] != "success":
                failed.append(case)
    if failed:
        raise SystemExit("需复核 " + ", ".join(failed))
