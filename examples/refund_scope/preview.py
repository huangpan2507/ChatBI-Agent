"""在 ChatBI 的 Python 环境里执行离线预览。请求走项目代码，执行器使用本地 SQLite。"""
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from chatbi_demo_agent.models import VirtualDatasetPlan
from chatbi_demo_agent.tool_contract import build_execute_sql_input
from chatbi_demo_agent.workflow import DemoAgentWorkflow


def preview(db, name, sql):
    plan = VirtualDatasetPlan(dataset_name=name, sql=sql, reason="按退费、检查和目标键去重")
    payload = build_execute_sql_input(1, plan.sql, schema_name="main")
    rows = [dict(row) for row in db.execute(payload["sql"])]
    status, reason = DemoAgentWorkflow._classify_sql_result({"rows": rows})
    if status != "ok":
        raise ValueError((name, status, reason))
    return {"status": status, "payload": payload, "rows": rows}


if __name__ == "__main__":
    uri = Path(sys.argv[1]).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        results = {name: preview(db, name, sql) for name, sql in json.load(sys.stdin).items()}
    json.dump(results, sys.stdout, ensure_ascii=False)
