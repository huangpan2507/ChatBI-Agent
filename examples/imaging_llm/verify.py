"""离线复核实跑记录。只在内存 SQLite 中验证 SQL，不调用大模型和 Superset。"""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from chatbi_demo_agent.imaging_guard import checked_sql
from chatbi_demo_agent.imaging_model import GeneratedSQL, RECEIVER, SOURCE
from examples.refund_rates.cases import verify

HERE = Path(__file__).parent


def check_trace(record):
    # 用模型原文重建绑定后的 SQL，逐条比对业务工具实参。拒绝在校验与执行之间换用模板。
    sent = iter(t["payload"]["sql"] for t in record["tool_traces"] if t["tool_name"] == "execute_sql")
    raw = None
    for step in record["steps"]:
        name = step["step"]
        if name.startswith("LLM · 生成 SQL"):
            raw = step["output"].get("response")
        elif name == "校验 SQL 并绑定参数":
            operation = step["input"]["operation"]
            source = operation == "evidence"
            sql = GeneratedSQL.model_validate_json(raw).sql.strip()
            if sql.startswith("{"):
                sql = GeneratedSQL.model_validate_json(sql).sql
            binding = step["input"]["params"]
        elif name.endswith(" · execute_sql"):
            rows = step["output"]
            actual = checked_sql(sql, tables=SOURCE if source else RECEIVER, params=binding,
                                 output=list(rows[0]), preserve_rows=source)
            if actual != next(sent) or actual != step["input"]["sql"]:
                raise ValueError(f"{operation} 的模型 SQL 与 MCP 请求不一致")
            raw = None
    if next(sent, None) is not None:
        raise ValueError("有未核验的 SQL 调用")


def main(source):
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for case in ("knowledge", "query", "reasoning", "report", "dashboard", "control"):
            record = json.loads((HERE / f"{case}.json").read_text(encoding="utf-8"))
            if record["outcome"] != "success":
                raise ValueError(case)
            check_trace(record)
            print(case, [t["tool_name"] for t in record["tool_traces"]])
            if case in ("query", "report"):
                # 沿用上一讲按 Python 集合独立计算的八组对照。只改结果列别名。
                wrapped = ("SELECT organ_code, organ_name, refund_count, original_matched AS original_count, "
                           "reversal_matched AS reversal_count, original_pct, reversal_pct FROM ("
                           + record["sql_plan"]["sql"] + ")")
                print("通过", *verify(db, wrapped))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="未隐藏冲退明细的完整合成教学库")
    main(parser.parse_args().source)
