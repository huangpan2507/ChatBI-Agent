"""用两个单次生成的医院排名 SQL 复验舍入顺序。数据完全在内存中，和原库结果分开。"""
import json
import sqlite3
from contextlib import closing
from pathlib import Path


def ranking(db):
    # 每次检查各有报告、序列和对象。两院都只有首个对象多 1 字节。
    for org, count in (("甲院", 14), ("乙院", 15)):
        for i in range(count):
            key = f"{org}-{i}"
            db.execute("INSERT INTO dwd_dp_study_info(link_id,organ_code,organ_name,chk_modality) VALUES(?,?,?,'CT')",
                       (key, org, org))
            db.execute("INSERT INTO dwd_dp_report_info(primary_key,link_id,organ_code,rv2_dt) VALUES(?,?,?,'2026-01-02')",
                       (key, key, org))
            db.execute("INSERT INTO dwd_dp_series_info(primary_key,link_id,organ_code) VALUES(?,?,?)", (key, key, org))
            db.execute("INSERT INTO dwd_dp_oss_image_info(object_key,series_key,object_size) VALUES(?,?,?)",
                       (key, key, 100 + (i == 0)))
    db.execute("PRAGMA query_only=ON")
    result = {}
    for source in ("plain", "owl"):
        file = Path(__file__).with_name(f"direct-{source}-storage.json")
        sql = json.loads(file.read_text(encoding="utf-8"))["steps"][-1]["input"]
        result[source] = [dict(row) for row in db.execute(sql)]
    return result


if __name__ == "__main__":
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        schema = json.loads(Path(__file__).with_name("dictionary.json").read_text(encoding="utf-8"))
        for table, info in schema["entities"].items():
            db.execute(f"CREATE TABLE {table} ({', '.join(info['fields'])})")
        print(json.dumps(ranking(db), ensure_ascii=False, indent=2))
