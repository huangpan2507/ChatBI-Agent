"""离线对照。固定 SQL 后分别改变关系声明、目录和统计方式，不请求模型。"""
import argparse
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from chatbi_demo_agent.imaging_explore import Decision, validate
from .run import directory


def physical(data):
    """去掉本体英文标识，再比较字段、注释、类型、业务键和连接方向。"""
    tables = {}
    for info in data["entities"].values():
        fields = {k: re.sub(r"^\w+ \((.+)\)$", r"\1", v) for k, v in info["fields"].items()}
        tables[info["table"]] = {**info, "fields": fields}
    edges = {}
    for rel in data["relations"].values():
        pair = tuple(data["entities"][rel[k]]["table"] for k in ("from", "to"))
        edges[pair] = (rel["label"], sorted(map(tuple, rel["keys"])))
    return tables, edges


# 反例由实验者故意构造。键完全正确，但把连接后的序列行数当成了检查数。
WRONG_GRAIN = """SELECT s.chk_modality AS modality, COUNT(s.link_id) AS checks,
       COUNT(r.primary_key) AS series_count,
       ROUND(1.0 * COUNT(r.primary_key) / COUNT(s.link_id), 2) AS avg_series
FROM dwd_dp_study_info s LEFT JOIN dwd_dp_series_info r
ON r.link_id = s.link_id AND r.organ_code = s.organ_code
GROUP BY s.chk_modality ORDER BY s.chk_modality"""


def audit(path):
    models = {key: directory(key, path) for key in ("plain", "owl")}
    tables, edges = physical(models["plain"])
    if (tables, edges) != physical(models["owl"]):
        raise ValueError("两组物理目录不一致")
    log = Path(__file__).parents[1] / "imaging_explore" / "omitted.json"
    reply = Decision.model_validate_json(json.loads(log.read_text())["steps"][1]["output"]["response"])
    checks = {}
    for group, model in models.items():
        tables_used, edge = (["Study", "Series"], "seriesOf") if group == "owl" else (
            ["dwd_dp_study_info", "dwd_dp_series_info"], "fk_series_study")
        result = checks[group] = {}
        for case, sql, declared in (
            ("original_without_declaration", reply.sql, []),
            ("same_sql_with_declaration", reply.sql, [edge]),
            ("missing_key", WRONG_GRAIN.replace(" AND r.organ_code = s.organ_code", ""), [edge]),
            ("wrong_grain", WRONG_GRAIN, [edge]),
        ):
            action = reply.model_copy(update={"sql": sql, "entities": tables_used, "relations": declared})
            try:
                result[case] = validate(action, model, [])
            except ValueError as exc:
                result[case] = {"rejected": str(exc)}

    # 只在教学副本上回放先前的原句，不更改线上守卫。
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(row) for row in db.execute(reply.sql)]
        for group, result in checks.items():
            if not all(isinstance(result[k], dict) for k in ("missing_key", "original_without_declaration")):
                raise AssertionError(group)
            if not all(isinstance(result[k], str) for k in ("wrong_grain", "same_sql_with_declaration")):
                raise AssertionError((group, result))
            if rows != [dict(row) for row in db.execute(result["same_sql_with_declaration"])]:
                raise AssertionError(group)
        wrong = [dict(row) for row in db.execute(WRONG_GRAIN)]
    return {"tables": len(tables), "fields": sum(len(t["fields"]) for t in tables.values()),
            "relations": len(edges), "same_physical_metadata": True, "original_sql": reply.sql,
            "original_rows": rows, "checks": checks, "wrong_sql": WRONG_GRAIN, "wrong_rows": wrong}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    print(json.dumps(audit(parser.parse_args().snapshot), ensure_ascii=False, indent=2))
