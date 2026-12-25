"""从第二讲的 OWL、映射和合成库导出本题使用的关系。"""
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

import model  # semantica-imaging/model.py
from rdflib import SKOS

HERE = Path(__file__).resolve().parent

# 人工审定的接口映射，使用 imaging-cloud/verify.py 中的结算可见性口径。
FIELDS = {"original": "init_setl_hos_id", "reversal": "setl_hos_id"}


def export():
    with TemporaryDirectory() as tmp:
        _, tables = model.read_snapshot(Path(tmp))
        vocab, owl, keys, _ = model.mapping_plan(tables, model.ROOT / "imaging.ttl")
        graph, report = model.formal_graph(tables, Path(tmp))

    with closing(sqlite3.connect(f"{model.DB.as_uri()}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        refunds = db.execute("SELECT * FROM SETL_REFD_INFO").fetchall()
    projected = {row["key"]: row for row in tables["Refund"]}
    roles = {}
    for source, column, role, target in keys:
        if source != "Refund":
            continue
        if not vocab.allows_relation("Refund", role, "Settlement") or target != "Settlement":
            raise ValueError(f"本体端点不符 {role}")
        name = str(owl.value(model.P[role], SKOS.prefLabel)) + "关联率"
        field = FIELDS[role]
        # 用全部实例检查接口字段、mapping.sql 投影和图中的边是否一致。
        for row in refunds:
            rid = f"R{row['organ_code']}_{row['setl_hos_id']}"
            sid = f"{row['organ_code']}_{row['system_id']}_{row[field]}"
            edge = (model.iri("Refund:" + rid), model.P[role], model.iri("Settlement:" + sid))
            if projected[rid][column] != sid or edge not in graph:
                raise ValueError(f"映射与本体实例不符 {role} {rid}")
        roles[name] = {"path": [source, role, target], "refund_field": field}

    return {
        "version": report["version"], "classes": len(vocab.concepts),
        "relations": len(vocab.predicates), "conforms": report["conforms"],
        "refunds": len(refunds), "checked_edges": len(refunds) * len(roles),
        "sample": projected[model.MAIN],
        "wrong_path_allowed": vocab.allows_relation("Refund", "reversesLine", "Settlement"),
        "metrics": roles,
    }


if __name__ == "__main__":
    data = json.dumps(export(), ensure_ascii=False, indent=2, sort_keys=True)
    (HERE / "ontology.json").write_text(data + "\n")
    print(data)
