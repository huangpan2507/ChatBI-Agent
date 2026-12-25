"""强基线。共享一次 SQL 定义，应用不重复写各自的查询。"""
import re
import sqlite3
from contextlib import closing
from .graph import COURSE, DB, HERE


def baseline():
    projections = dict(re.findall(r"-- @(\w+)\n(.*?);", (COURSE / "mapping.sql").read_text(), re.S))
    sql = (HERE / "dictionary.sql").read_text()
    storage = (HERE / "storage.sql").read_text()
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro", uri=True)) as db:
        for kind, query in projections.items():
            db.execute(f"CREATE TEMP VIEW {kind} AS {query}")
        db.execute("PRAGMA query_only=ON")
        def select(text):
            return [(s, m, bool(p)) for s, m, p in db.execute(text)]
        return {"report": select(sql), "expanded": select(sql.replace("/* storage */", storage)),
                "wrong_role": select(sql.replace("r.reversal_key", "r.original_key"))}
