"""一轮生成，直接在本地合成投影执行。不运行连接关系校验器，不把结果再送回模型。"""
import argparse
import asyncio
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from pydantic import BaseModel
import sqlglot
from sqlglot import exp

from chatbi_demo_agent.config import DemoAgentConfig
from chatbi_demo_agent.workflow import DemoAgentWorkflow
from .run import QUESTIONS, directory


class Queries(BaseModel):
    queries: list[str]


async def direct(source, case, snapshot):
    data = directory(source, snapshot)
    prompt = ("请根据下面的表结构、字段注释和连接关系回答问题。只生成解决问题所需的 SQLite 只读 SQL。"
              "每个数组元素是一条可独立执行的 SELECT 或 WITH 查询。你决定查询数量和写法。"
              "结果列要有清楚的名称。不要猜测数据值。\n"
              + json.dumps({"问题": QUESTIONS[case], "数据目录": data}, ensure_ascii=False))
    steps = []
    workflow = DemoAgentWorkflow(DemoAgentConfig.from_env())
    plan = await workflow._invoke_json_model(Queries, prompt, steps=steps, label="直接生成")
    with closing(sqlite3.connect(snapshot.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        db.row_factory = sqlite3.Row
        for sql in plan.queries:
            parsed = sqlglot.parse(sql, dialect="sqlite")
            if len(parsed) != 1 or not isinstance(parsed[0], (exp.Select, exp.Union)):
                raise ValueError("只允许单条只读查询")
            try:
                rows = [dict(row) for row in db.execute(sql).fetchmany(101)]
                output = {"rows": rows[:100], "truncated": len(rows) > 100}
            except sqlite3.Error as error:
                output = {"error": str(error)}
            steps.append({"step": "SQLite", "input": sql, "output": output})
    if source == "plain" and "semantica" in sys.modules:
        raise RuntimeError("普通组意外加载了 Semantica")
    return {"source": source, "semantica_loaded": "semantica" in sys.modules,
            "question": QUESTIONS[case], "steps": steps}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=("plain", "owl"))
    parser.add_argument("case", choices=QUESTIONS)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    result = asyncio.run(direct(args.source, args.case, args.snapshot))
    print(json.dumps(result, ensure_ascii=False, indent=2))
