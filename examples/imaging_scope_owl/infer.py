"""同一实例图、同一 SPARQL。每轮只切换加载的本体模块。"""
from collections import Counter
from owlrl import DeductiveClosure, OWLRL_Semantics
from rdflib import Graph, RDF
from .graph import A, D, HERE, OWL_FILE

MODULES = {
    "original": [],
    "report": ["finance", "quality", "audit"],
    "expanded": ["finance", "quality", "audit", "storage"],
    "no_chain": ["finance", "quality", "audit", "storage"],
}


def infer(facts, version):
    from rdflib import OWL
    g = Graph().parse(OWL_FILE)
    for name in MODULES[version]:
        g.parse(HERE / (name + ".ttl"))
    if version == "no_chain":
        g.remove((A.aboutStudy, OWL.propertyChainAxiom, None))
    g += facts
    DeductiveClosure(OWLRL_Semantics).expand(g)
    query = (HERE / "items.rq").read_text()
    items = sorted((s.split("/")[-1], m.removeprefix(str(D)), flag.toPython())
                   for s, m, flag in g.query(query))
    counts = {name: len(set(g.subjects(RDF.type, A[name]))) for name in (
        "RefundedStudy", "ReviewedStudy", "InScopeStudy", "PriorityStudy", "ReviewItem", "PriorityItem")}
    counts["by_kind"] = dict(Counter(m.split("/")[0] for _, m, _ in items))
    print(version, counts, flush=True)
    return counts, items, g
