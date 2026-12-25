"""对独立部门的假设提案做冲突检测。只读副本，禁止将冲突图当作生产查询结果。"""
import sqlite3
from contextlib import closing
from owlrl import DeductiveClosure, OWLRL_Semantics
from owlrl.Namespaces import ERRNS
from rdflib import Literal, RDF, XSD
from .baseline import baseline
from .graph import A, D, DB, HERE, I, OWL_FILE, load, save


def check():
    g = load()
    with closing(sqlite3.connect(DB.as_uri()+"?mode=ro", uri=True)) as db:
        devices = dict(db.execute("SELECT link_id,dev_code FROM dwd_dp_study_info"))
    for study, device in devices.items():
        g.add((D["Study/"+study], I.deviceCode, Literal(device, datatype=XSD.string)))
    g.parse(OWL_FILE)
    for name in ["finance", "quality", "audit", "storage", "proposal"]:
        g.parse(HERE / (name+".ttl"))
    DeductiveClosure(OWLRL_Semantics).expand(g)
    before = list(g.objects(None, ERRNS.error))
    priority = set(g.subjects(RDF.type, A.PriorityItem))
    exempt = set(g.subjects(RDF.type, A.ExemptItem))
    assert not before
    # 不改任何事实和分类定义，只补入互斥公理。
    g.parse(HERE / "policy.ttl")
    DeductiveClosure(OWLRL_Semantics).expand(g)
    errors = sorted(str(e) for e in g.objects(None, ERRNS.error))
    print("owlrl", len(errors), errors[:1], flush=True)

    # 下面是普通组独立实现的交叉检查，未输入 OWL 推理过程。
    overlaps = [(s, m) for s, m, p in baseline()["expanded"] if p and devices[s] == "CZ02DR01"]
    assert len(overlaps) == len(errors) == 6
    assert {str(D[m]) for s, m in overlaps} == {e.split()[-1] for e in errors}
    save("conflict.json", dict(pilot_studies=len(set(g.subjects(RDF.type, A.PilotStudy))),
         exempt_items=len(exempt), priority_items=len(priority), overlap_without_policy=len(priority & exempt),
         errors_without_policy=len(before), messages=errors,
         sql_python_overlaps=overlaps, equal=True))


if __name__ == "__main__":
    check()
