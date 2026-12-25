"""把已成功执行的教学 SQL 重新跑在内存副本上，检查重复报告和零序列两种边界。"""
import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path


def replay(db, statements):
    db.execute("PRAGMA query_only=ON")
    return [Counter(db.execute(sql)) for sql in statements]


def check(db, event):
    statements = []
    for step in event["steps"]:
        if step["step"] == "SQLite" and "rows" in step["output"]:
            statements.append(step["input"])
        elif "execute_sql" in step["step"] and step["output"].get("success"):
            statements.append(step["output"]["statements"][0]["executed_sql"])
    if not statements:
        raise ValueError("没有成功执行的 SQL")
    before = replay(db, statements)
    db.execute("PRAGMA query_only=OFF")
    if any("dwd_dp_oss_image_info" in sql.lower() for sql in statements):
        added = db.execute("""
            INSERT INTO dwd_dp_report_info (primary_key, link_id, organ_code, rpt_dt, rv_dt, rv2_dt)
            SELECT 'extra-review', r.link_id, r.organ_code, r.rpt_dt, r.rv_dt, r.rv2_dt
            FROM dwd_dp_report_info r JOIN dwd_dp_study_info s USING (organ_code, link_id)
            WHERE s.chk_modality='CT' AND r.rv2_dt <> '' ORDER BY r.primary_key LIMIT 1
        """).rowcount
        after = replay(db, statements)
        print(f"已有二审的 CT 检查新增 {added} 份二审报告，核对 {len(before)} 个结果集")
        return added == 1 and before == after

    n, count = db.execute("""
        SELECT COUNT(DISTINCT s.link_id), COUNT(se.primary_key)
        FROM dwd_dp_study_info s LEFT JOIN dwd_dp_series_info se USING (organ_code, link_id)
        WHERE s.chk_modality='CT'
    """).fetchone()
    db.execute("""
        INSERT INTO dwd_dp_study_info (link_id, organ_code, organ_name, chk_modality)
        SELECT 'zero-series', organ_code, organ_name, chk_modality
        FROM dwd_dp_study_info WHERE chk_modality='CT' ORDER BY link_id LIMIT 1
    """)
    after = replay(db, statements)
    print(f"新增零序列 CT 检查，预期检查数 {n} → {n+1}、序列数 {count} 不变、均值 {count/n:.2f} → {count/(n+1):.2f}")
    # 两次结果各自只应有一个 CT 行发生改变，忽略别名、列顺序和行顺序。
    old, new = before[-1], after[-1]

    def matches(diff, studies):
        return diff.total() == 1 and Counter(next(iter(diff))) == Counter(
            ["CT", studies, count, round(count / studies, 2)])

    return matches(old - new, n) and matches(new - old, n + 1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("event", type=Path)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    with closing(sqlite3.connect(args.snapshot.resolve().as_uri() + "?mode=ro", uri=True)) as source, \
            closing(sqlite3.connect(":memory:")) as memory:
        source.backup(memory)
        memory.execute("PRAGMA temp_store=MEMORY")
        passed = check(memory, json.loads(args.event.read_text(encoding="utf-8")))
    print("通过" if passed else "未通过")
    raise SystemExit(0 if passed else 1)
