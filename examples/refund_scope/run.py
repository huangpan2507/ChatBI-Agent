"""同一批教学数据、同一 ChatBI 预览和规则，比较手写关系与第二讲的映射。"""
import json
import os
import sqlite3
import subprocess
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from semantica.reasoning import FactSupport, Rule, TruthMaintenanceSession

import model
from control import substitute
from joins import SCOPES, TARGETS, candidates, choose, handwritten, query

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
CHATBI_PYTHON = PROJECT.parent / "spikes/002-chatbi-superset-mcp-demo-agent/.venv/bin/python"


def materialize(tables, db_path):
    # 两边都用第二讲 mapping.sql 的投影。临时库只保存本次查询要用的表。
    with closing(sqlite3.connect(db_path)) as db:
        for name, rows in tables.items():
            if name in ("Patient", "Hospital"):
                continue
            columns = list(rows[0])
            db.execute(f"CREATE TABLE {name} ({', '.join(columns)}, PRIMARY KEY(key))")
            marks = ", ".join("?" for _ in columns)
            db.executemany(f"INSERT INTO {name} VALUES ({marks})",
                           ([row[col] for col in columns] for row in rows))
        db.commit()


def run_plans(db_path, plans):
    # 两个项目使用不同虚拟环境，传给 ChatBI 的只有查询文本和只读临时库路径。
    result = subprocess.run([CHATBI_PYTHON, "-B", HERE / "preview.py", db_path],
                            input=json.dumps(plans), check=True, text=True, stdout=subprocess.PIPE,
                            env={**os.environ, "PYTHONPATH": str(PROJECT)})
    return json.loads(result.stdout)


def build_plans(tables):
    plans, paths = {}, {}
    for scope, (role, via) in SCOPES.items():
        for target in TARGETS:
            plans[f"sql/{scope}/{target}"] = query(target, handwritten(role, via, target))

    # 第二讲已有的代码读 OWL、核对 SQL 投影并提供关系列表。
    _, _, keys, _ = model.mapping_plan(tables, model.ROOT / "imaging.ttl")
    for target in TARGETS:
        options = candidates(keys, target)
        paths[target] = [{"nodes": n, "relations": r} for n, r, _ in options]
        for scope, (role, via) in SCOPES.items():
            _, joins = choose(options, role, via)
            plans[f"owl/{scope}/{target}"] = query(target, joins)
    try:
        choose(candidates(keys, "StoredImage"))
    except ValueError as exc:
        ambiguity = str(exc)
    else:
        raise AssertionError("缺少结算角色和途经对象时不应自动选路")
    return plans, paths, ambiguity


def totals(rows):
    return dict(raw=sum(r["raw_hits"] for r in rows), refunds=len({r["refund_id"] for r in rows}),
                studies=len({r["study_id"] for r in rows}), targets=len({r["target_id"] for r in rows}),
                pairs=len({(r["refund_id"], r["target_id"]) for r in rows}))


def infer(results, route, scope):
    # 事实粒度为退费和检查。报告、影像存在性统一从较宽的就诊查询中取。
    evidence = set()
    for row in results[f"{route}/{scope}/Study"]["rows"]:
        evidence.add(f"inScope({row['refund_id']}, S{row['study_id']})")
    for target, pred in (("StoredImage", "hasImage"), ("Report", "hasReport")):
        for row in results[f"{route}/visit/{target}"]["rows"]:
            evidence.add(f"{pred}(S{row['study_id']})")
    session = TruthMaintenanceSession(rules=[
        Rule("R1", "范围内有影像目录", ["inScope(?r, ?s)", "hasImage(?s)"], "checkImage(?r, ?s)"),
        Rule("R2", "同时可索引报告", ["checkImage(?r, ?s)", "hasReport(?s)"], "review(?r, ?s)"),
    ])
    session.apply(assertions=[FactSupport(fact, fact) for fact in sorted(evidence)])
    return sorted(f for f in session.facts if f.startswith("review("))


def compare(results):
    summary, sample, review = {}, {}, {}
    for scope in SCOPES:
        summary[scope] = {}
        for target in TARGETS:
            rows = results[f"sql/{scope}/{target}"]["rows"]
            assert rows == results[f"owl/{scope}/{target}"]["rows"]
            summary[scope][target] = totals(rows)
        images = results[f"sql/{scope}/StoredImage"]["rows"]
        sample[scope] = dict(Counter(r["exam"] for r in images if r["refund_id"] == model.MAIN))
        facts = infer(results, "sql", scope)
        assert facts == infer(results, "owl", scope)
        review[scope] = {"count": len(facts), "example": [f for f in facts if model.MAIN in f]}
    assert sample["current"] == {"DR右髋关节正侧位": 2}
    assert sample["visit"] == {"DR右髋关节正侧位": 2, "颅脑CT平扫": 83}
    return summary, sample, review


def check_rename(db_path, tables, plans):
    """模拟接入方更改投影列名。只改即将清理的临时库。"""
    with closing(sqlite3.connect(db_path)) as db:
        db.row_factory = sqlite3.Row
        db.execute("ALTER TABLE StoredImage RENAME COLUMN storedIn_key TO series_key")
        count = len(db.execute(plans["sql/current/Study"]).fetchall())
        try:
            db.execute(plans["sql/current/StoredImage"])
        except sqlite3.OperationalError as exc:
            sql_error = str(exc)
            assert "storedIn_key" in sql_error
        else:
            raise AssertionError("对象查询应当被缺列拦截")
        sample = dict(db.execute("SELECT * FROM StoredImage LIMIT 1").fetchone())
    try:
        model.mapping_plan({**tables, "StoredImage": [sample]}, model.ROOT / "imaging.ttl")
    except ValueError as exc:
        assert "storedIn_key" in str(exc) and "series_key" in str(exc)
        return dict(study_rows=count, object_query_error=sql_error,
                    mapping_error="StoredImage 缺少 storedIn_key，多出 series_key")
    raise AssertionError("第二讲的投影检查应当指出列名变化")


def main():
    with TemporaryDirectory() as directory:
        tmp = Path(directory)
        _, tables = model.read_snapshot(tmp)
        db = tmp / "views.sqlite"
        materialize(tables, db)
        plans, paths, ambiguity = build_plans(tables)
        results = run_plans(db, plans)
        rename = check_rename(db, tables, plans)
    summary, sample, review = compare(results)
    output = dict(ambiguity=ambiguity, paths=paths, summary=summary, case=sample, review=review,
                  manual_catalog=substitute(plans), rename=rename,
                  comparisons=len(plans) // 2, status=Counter(r["status"] for r in results.values()))
    for name, data in (("results", output), ("queries", {n: v["payload"] for n, v in results.items()})):
        (HERE / f"{name}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps({k: v for k, v in output.items() if k != "paths"}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
