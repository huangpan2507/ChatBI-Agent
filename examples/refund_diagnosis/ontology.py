"""B 组。先在接收副本定位，再开放第二讲的源端图，复用第三讲对账和第四讲缺口规则。"""
import sqlite3
from contextlib import closing
from pathlib import Path

from rdflib import Graph
from semantica.ontology import run_shacl_validation
from semantica.reasoning import FactSupport, Rule, TruthMaintenanceSession

import ask
from lesson03 import GRAPH, verify_study
from model import DB, P, ROOT, iri, save
from operations import diagnose
from snapshots import find_gap, rate, snapshot


def source_trace(gap):
    graph = Graph().parse(GRAPH)
    cases, lines = ask.reconcile(graph)  # SPARQL 查询两种关系、费用路径，与完整模拟库逐笔核对
    pair = (gap["organ_code"], gap["system_id"], gap["original_id"], gap["reversal_id"])
    case, = [c for c in cases if (c["organ"], c["system"], c["original"], c["reversal"]) == pair]
    fees = [r for r in lines if (r["org"], r["system"]) == pair[:2] and r["settlement"] in pair[2:]]
    line, = [r for r in fees if r["settlement"] == case["reversal"]]  # 本例只冲销一行
    old, = [r for r in fees if r["settlement"] == case["original"] and r["line"] == line["old"]]
    with closing(sqlite3.connect(DB.as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute((ROOT / "baseline.sql").read_text(), case)
        row, = [r for r in rows if r["data_source"] == case["system"] and r["feedetl_sn"] == line["serial"]]
        reports = [r[0] for r in db.execute(
            "SELECT result_id FROM dwd_dp_report_info WHERE link_id=? ORDER BY result_id", (row["link_id"],))]
    study = verify_study(graph, line, row, reports)
    evidence = dict(checked_refunds=len(cases), checked_fees=len(lines), pair=case,
                    reversal_line=line, original_line=old, study=study)
    return evidence, fees


def compare(cloud, case, fees):
    received = {}
    for role in ("original", "reversal"):
        key = (case["organ"], case["system"], case[role])
        rows = cloud.execute("""SELECT feedetl_sn, rpt_no FROM SETL_INFO
            WHERE organ_code=? AND system_id=? AND setl_hos_id=? ORDER BY feedetl_sn""", key)
        received[role] = [tuple(r) for r in rows]
    # 第四讲的 paired 要求可见的明细集合与已核对的源端一致。整单缺失另记。
    paired = case["line_match"] and all(
        rows == sorted((r["serial"], r["request"]) for r in fees if r["settlement"] == case[role])
        for role, rows in received.items() if rows)
    flags = dict(original_present=bool(received["original"]), current_present=bool(received["reversal"]),
                 line_match=paired)
    events = []
    state = diagnose(dict(case, **flags), events)
    return dict(pct=rate(cloud)["reversal_pct"], received=received, flags=flags, state=state, events=events)


def withdraw(key, before, after):
    """演示层显式替换观测凭证，Semantica 根据依赖撤回旧结论。"""
    if (before["state"], after["state"]) != ("gap", "matched"):
        raise ValueError("本实验需要先确认冲退缺失，再确认同笔冲退已恢复")
    session = TruthMaintenanceSession(rules=[
        Rule("GAP", "只缺冲退，提议核查", ["original(?r)", "paired(?r)", "missing(?r)"], "proposal(?r)")])
    missing = f"gap/SETL_INFO/{key}/missing"
    session.apply(assertions=[
        FactSupport(f"both/SETL_INFO/{key}/original", f"original({key})"),
        FactSupport(f"source/reversesLine/{key}", f"paired({key})"),
        FactSupport(missing, f"missing({key})")])
    proof = ask.proof(session, f"proposal({key})")
    present = FactSupport(f"restored/SETL_INFO/{key}", f"present({key})")
    delta = session.apply(retractions=[missing], assertions=[present])
    if set(delta.removed_facts) != {f"missing({key})", f"proposal({key})"}:
        raise ValueError("撤回结果与依赖不符")
    return dict(proof=proof, retracted=missing, removed=sorted(delta.removed_facts),
                active=sorted(session.facts))


def shacl_counterexample(line):
    """单独的反例。第二讲样例图保留两张表头，只移除已定位的整条冲退明细。"""
    graph = Graph().parse(ROOT / "lesson02/04-case.ttl")
    fee = iri("FeeLine:" + line["line"])
    if (fee, P.billedOn, iri("Settlement:" + line["bill"])) not in graph:
        raise ValueError("反例图未包含相同的冲退明细")
    graph.remove((fee, None, None))
    graph.remove((None, None, fee))
    result = {}
    for path in ("output/02-core.ttl", "rules.ttl"):
        report = run_shacl_validation(graph.serialize(), (ROOT / path).read_text())
        result[path] = dict(conforms=report.conforms, violations=report.violation_count)
    return dict(removed=line["serial"], checks=result)


if __name__ == "__main__":
    with snapshot("gap") as cloud:
        gap = find_gap(cloud)
        source, fees = source_trace(gap)
        case = source["pair"]
        before = compare(cloud, case, fees)
    with snapshot("wrong_line") as cloud:
        wrong = compare(cloud, case, fees)
    with snapshot("restored") as cloud:
        after = compare(cloud, case, fees)
    result = dict(cloud_only=gap, source=source, before=before, wrong_line=wrong, after=after,
                  withdrawal=withdraw(case["case_id"], before, after),
                  shacl_counterexample=shacl_counterexample(source["reversal_line"]))
    save(Path(__file__).resolve().parent, "ontology.json", result)
    print(case["case_id"], source["study"]["exam"], before["state"], "→", after["state"])
