"""同一道题在独立进程中跑两次。只改变提供给 ChatBI 的数据目录。"""
import argparse
import asyncio
import json
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from chatbi_demo_agent.config import DemoAgentConfig
from chatbi_demo_agent.imaging_explore import catalog, explore
from chatbi_demo_agent.imaging_routes import ontology
from chatbi_demo_agent.workflow import DemoAgentWorkflow


QUESTIONS = {
    "storage": "有二审时间的报告所对应的检查中，哪种模态的影像对象合计占用字节最多？在排名第一的模态内，哪家医院平均每次检查占用字节最多？请列出各模态及第一名模态下各医院的检查数、对象数、总字节和每次平均字节（保留两位小数），并列第一都保留。",
    "series": "各模态分别有多少次检查、多少个序列？每次检查平均有几个序列，保留两位小数。",
}


def directory(source, snapshot):
    if source == "plain":
        data = json.loads(Path(__file__).with_name("dictionary.json").read_text(encoding="utf-8"))
        for table, info in data["entities"].items():
            info["table"] = table
        for link in data["relations"].values():
            link["keys"] = list(map(tuple, link["keys"]))
    else:
        data = catalog(ontology().schema)
    # SQLite 不存这些业务注释。两边都直接向同一份只读副本取列名和类型。
    with closing(sqlite3.connect(snapshot.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for info in data["entities"].values():
            types = dict(db.execute("SELECT name, type FROM pragma_table_info(?)", (info["table"],)))
            if types.keys() != info["fields"].keys():
                raise ValueError(f"目录与投影列不符 {info['table']}")
            info["types"] = types
    return data


async def run(source, case, snapshot):
    config = replace(DemoAgentConfig.from_env(), read_only=True, auto_publish=False)
    data = directory(source, snapshot)
    workflow = DemoAgentWorkflow(config)
    state = await explore(QUESTIONS[case], config, workflow._invoke_json_model, directory=data)
    state["tool_traces"] = [trace.model_dump() for trace in state["tool_traces"]]
    loaded = "semantica" in sys.modules
    if source == "plain" and loaded:
        raise RuntimeError("普通组意外加载了 Semantica")
    return {"source": source, "semantica_loaded": loaded, "question": QUESTIONS[case], **state}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=("plain", "owl"))
    parser.add_argument("case", choices=QUESTIONS)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    result = asyncio.run(run(args.source, args.case, args.snapshot))
    print(json.dumps(result, ensure_ascii=False, indent=2))
