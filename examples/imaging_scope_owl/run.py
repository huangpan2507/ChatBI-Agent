"""对照每个资料主键、检查键和优先标记。可选 --mcp 按推导的检查键取回院级明细。"""
import asyncio
import hashlib
import json
import sys
from rdflib import RDF
from .baseline import baseline
from .graph import A, D, HERE, I, load, save
from .infer import MODULES, infer


def explain(g):
    # 从一笔真实退费取出事实和推导的见证路径，不参与筛选。
    r = D["Refund/R12320411467389527W_2026061061000101"]
    b, = g.objects(r, I.reversal)
    f, = g.objects(b, A.hasLine)
    app, = g.objects(f, I.forApplication)
    study, = g.objects(app, I.requestsStudy)
    report, = g.objects(study, A.hasReport)
    series = sorted(g.subjects(I.seriesOf, study))
    obj, = g.subjects(I.storedIn, series[0])
    witness = [(r, I.reversal, b), (b, A.hasLine, f), (f, I.forApplication, app),
               (app, I.requestsStudy, study), (r, A.affectsStudy, study),
               (report, I.secondReviewTime, g.value(report, I.secondReviewTime)),
               (study, RDF.type, A.RefundedStudy), (study, RDF.type, A.ReviewedStudy),
               (study, RDF.type, A.PriorityStudy), (obj, I.storedIn, series[0]),
               (series[0], I.seriesOf, study), (obj, A.aboutStudy, study),
               (obj, RDF.type, A.ReviewItem), (obj, RDF.type, A.PriorityItem)]
    assert all(t in g for t in witness)
    return [[x.removeprefix(str(D)).removeprefix(str(I)).removeprefix(str(A)) for x in t] for t in witness]


def run():
    sql = baseline()
    facts = load()
    assert not any(str(p).startswith(str(A)) or str(o).startswith(str(A)) for _, p, o in facts)
    result = {"query": (HERE / "items.rq").read_text(), "runs": {}}
    for name in MODULES:
        counts, items, g = infer(facts, name)
        expected = {"original": [], "report": sql["report"], "expanded": sql["expanded"],
                    "no_chain": sql["report"]}[name]
        assert items == expected, (name, len(items), len(expected))
        result["runs"][name] = dict(counts=counts, rows=len(items),
            sha256=hashlib.sha256(json.dumps(items).encode()).hexdigest(), matches_expected=True)
        if name == "expanded":
            result["witness"] = explain(g)
            assert len(items) == counts["ReviewItem"] == 2224 and sum(p for _, _, p in items) == 18
            assert len({s for s, _, _ in items}) == 45
            save("items.json", items)
        del g
    result["wrong_role_extra_studies"] = sorted({s for s, _, _ in sql["wrong_role"]} -
                                                {s for s, _, _ in sql["report"]})
    save("comparison.json", result)


if __name__ == "__main__":
    run()
    if "--mcp" in sys.argv:
        from .chatbi import enrich
        asyncio.run(enrich())
