"""对同一笔退费做模块对照。只用已通过验证的静态图，独立于真值维护和语言模型。"""
import hashlib
import json
import os
from pathlib import Path

from owlrl import DeductiveClosure, OWLRL_Semantics
from owlrl.Namespaces import ERRNS
from rdflib import Graph, RDF

from examples.imaging_scope_owl.baseline import baseline
from examples.imaging_scope_owl.graph import A, D, DB, HERE, I, OWL_FILE
from examples.imaging_scope_owl.infer import MODULES, infer


def related(graph, refund):
    # 原单与冲退单都入图，让未退费的 CT 也参与对照，不预先选定 DR。
    relations = {I.original, I.reversal, I.billedOn, I.forApplication, I.requestsStudy,
                 I.reportsStudy, I.seriesOf, I.storedIn}
    facts, seen, pending = Graph(), set(), {D["Refund/"+refund]}
    while pending:
        node = pending.pop()
        seen.add(node)
        for p, obj in graph.predicate_objects(node):
            if p in relations:
                pending.add(obj)
            if p in relations or p in (RDF.type, I.secondReviewTime, I.deviceCode):
                facts.add((node, p, obj))
        for subject, p in graph.subject_predicates(node):
            if p in relations:
                pending.add(subject)
        pending -= seen
    return facts


if __name__ == "__main__":
    root = Path(os.environ["DATA_AGENT_RELEASE"])
    release = json.loads((root / "release.json").read_text())
    assert release["source"] == "Doris"
    for path in (DB, OWL_FILE, root / "validated.ttl"):
        assert hashlib.sha256(path.read_bytes()).hexdigest() == release["sha256"][path.name]
    facts = related(Graph().parse(root / "validated.ttl"), release["case"])
    devices = {s.split("/")[-1]: str(facts.value(s, I.deviceCode)) for s in facts.subjects(RDF.type, I.Study)}
    assert len(devices) == 2
    sql = baseline()
    wrong = [row for row in sql["wrong_role"] if row[0] in devices]
    result = dict(case=release["case"], devices=devices, input_triples=len(facts),
                  wrong_role_reports=wrong, experiments={})
    for version, modules in MODULES.items():
        counts, items, graph = infer(facts, version)
        compared = {"report": "report", "expanded": "expanded", "no_chain": "report"}.get(version)
        expected = sorted(row for row in sql[compared] if row[0] in devices) if compared else []
        assert items == expected
        result["experiments"][version] = dict(modules=modules, remove_chain=version == "no_chain",
            counts=counts, items=items, sql_variant=compared, expected=expected)
        if version == "expanded":
            diagnostic = graph
    diagnostic.parse(HERE / "proposal.ttl")
    closure = DeductiveClosure(OWLRL_Semantics)
    closure.expand(diagnostic)
    assert not list(diagnostic.objects(None, ERRNS.error))
    diagnostic.parse(HERE / "policy.ttl")
    closure.expand(diagnostic)
    errors = sorted(str(e) for e in diagnostic.objects(None, ERRNS.error))
    overlaps = [item for s, item, priority in sql["expanded"] if priority and devices.get(s) == "CZ02DR01"]
    assert len(wrong) == 2 and len(result["experiments"]["report"]["items"]) == 1
    assert len(errors) == len(overlaps) == 3
    assert {str(D[item]) for item in overlaps} == {msg.split()[-1] for msg in errors}
    result.update(conflicts_before_policy=0, conflicts=errors, sql_overlaps=overlaps)
    print("conflicts", len(errors))
    (root.parent / (root.name+"-owl.json")).write_text(json.dumps(result, ensure_ascii=False, indent=2)+"\n")
