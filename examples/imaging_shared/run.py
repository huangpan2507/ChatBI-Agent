"""运行四组对照。为避免把网络差异计入对照，MCP 取数一次，四组重放相同切片。"""
import asyncio
import json
import sys
from copy import deepcopy

from .business import RULES, apps, catalog, evidence, graph
from .engines import PythonSession, SemanticaSession
from .source import HERE, extract, save


def simulate(case, engine, rules):
    session = engine(rules)
    supports = case["supports"]
    by_fact = {v["fact"]: v["keys"] for v in supports.values()}
    report = by_fact["report(S)"][0]
    image = by_fact["objects(S)"][-1]
    negative = by_fact["offset(R, A)"][1]
    steps = [
        ("初始", None, True), ("撤报告", report, False), ("再撤一个对象", image, False),
        ("仅恢复报告", report, True), ("恢复对象", image, True),
        ("撤冲退明细", negative, False), ("恢复冲退明细", negative, True)
    ]
    history, unavailable, active = [], set(), {}
    for label, key, restore in steps:
        if key:
            (unavailable.remove if restore else unavailable.add)(key)
        now = {k: v["fact"] for k, v in supports.items() if unavailable.isdisjoint(v["keys"])}
        add = {k: now[k] for k in sorted(now.keys() - active.keys())}
        remove = sorted(active.keys() - now.keys())
        added, lost, proofs = session.change(add, remove)
        history.append(dict(event=label, row=key, assertions=add, retractions=remove,
                            added=added, lost=lost, proofs=proofs, apps=apps(proofs)))
        active = now
    return history


def controls(rows, allows):
    bad = deepcopy(rows)
    bad["StoredImage"][0]["storedIn_key"] = rows["Study"][0]["key"]
    try:
        graph(bad, allows)
    except ValueError as exc:
        rejected = exc.args[0]
        assert rejected == ("StoredImage", "storedIn", "Study")
    else:
        raise AssertionError("错误目标未被拦截")
    # 故意把一个费用行指向另一次真实的同类型申请。类型合法，仍须业务核对。
    bad = deepcopy(rows)
    line, = [r for r in bad["FeeLine"] if r["reversesLine_key"]]
    line["forApplication_key"], = [r["key"] for r in rows["Application"] if r["key"] != line["forApplication_key"]]
    case = evidence(bad, allows)
    assert "offset(R, A)" not in [v["fact"] for v in case["supports"].values()]
    return dict(rejected=rejected, wrongApplication="类型通过，人工定义的同申请核对失败")


def compare(rows):
    reference = None
    results = {}
    strict = {k: v for k, v in RULES.items() if k not in ("Q1", "Q2")}
    strict["Q4"] = (["both(S)"], "supported(S)")
    for owl in (False, True):
        allows = catalog(owl)
        case = evidence(rows, allows)
        checks = controls(rows, allows)
        for engine in (PythonSession, SemanticaSession):
            history = simulate(case, engine, RULES)
            stricter = simulate(case, engine, strict)
            for run, expected in ((history, "1101101"), (stricter, "1000101")):
                assert "".join(str(int("review(R, S)" in s["proofs"])) for s in run) == expected
                assert run[0]["proofs"] == run[-1]["proofs"]
            assert list(history[0]["proofs"]["supported(S)"]["via"]) == ["Q1", "Q2"]
            assert list(history[1]["proofs"]["supported(S)"]["via"]) == ["Q2"]
            assert history[2]["apps"]["finance"] == history[0]["apps"]["finance"]
            assert history[5]["apps"]["quality"] == history[0]["apps"]["quality"]
            changes = {i: [k for k in x["apps"] if x["apps"][k] != y["apps"][k]]
                       for i, (x, y) in enumerate(zip(history, stricter)) if x["apps"] != y["apps"]}
            assert changes == {1: ["quality", "audit"], 3: ["quality", "audit"]}
            current = (case, checks, history, stricter)
            if reference is None:
                reference = current
            assert current == reference
            name = ("OWL" if owl else "dictionary") + "+" + engine.__name__
            results[name] = dict(semantica_loaded="semantica" in sys.modules,
                                 states_compared=len(history) + len(stricter), equal=True)
            print(name, results[name])
    return dict(groups=results, evidence=case, controls=checks, rules=RULES, timeline=history,
                strict_rules=strict, changed_apps=changes, strict_timeline=stricter)


if __name__ == "__main__":
    snapshot = asyncio.run(extract())
    if (HERE / "snapshot.json").exists():
        recorded = json.loads((HERE / "snapshot.json").read_text())
        assert snapshot == recorded
        snapshot = recorded
    save("trace.json", compare(snapshot["rows"]))
