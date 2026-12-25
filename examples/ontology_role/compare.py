"""复用 review_evidence 的规则和事件，只改变事实的取得方式。"""
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
PREVIOUS = HERE.parent / "review_evidence"
sys.path.insert(0, str(PREVIOUS))


def direct():
    # 从导入上次示例之前就记录文件访问。仅观察，不修改本体或上次的输出。
    reads = set()

    def observe(event, args):
        if event == "open" and isinstance(args[0], str):
            path = Path(args[0])
            if path.suffix in {".ttl", ".owl", ".rdf"} or path.name == "mapping.sql":
                reads.add(str(path))

    sys.addaudithook(observe)
    import run
    rows, initial = run.load()
    steps, proof = run.replay(initial)
    checks = run.check_combinations(initial)
    assert not reads, reads
    actual = dict(rows=rows, steps=steps, restored_proof_T2=proof, combinations=checks)
    assert json.loads(json.dumps(actual)) == json.loads((PREVIOUS / "trace.json").read_text())
    return rows, initial, steps, proof, dict(ontology_reads=sorted(reads), matches_previous=True,
                                            combinations=checks)


def from_graph(graph, rows):
    """在已经通过第二讲校验的图上取关系，沿用上一讲的单笔短名。"""
    from lesson02 import REFUND
    from model import P, iri

    current, = graph.subjects(P.billedOn, graph.value(REFUND, P.reversal))
    original, = graph.objects(current, P.reversesLine)
    study = iri("Study:" + rows["direct"]["link_id"])
    serial = {rows["pair"]["refund"]: "F1012", rows["pair"]["original"]: "F1002"}

    def fee(node):
        return serial[str(graph.value(node, P.feeSerial))]

    def locate(node):
        target, = graph.objects(node, P.forApplication / P.requestsStudy)
        if target != study:
            raise ValueError("申请映射到了另一项检查")
        return f"lineStudy({fee(node)}, DR)"

    records = [str(graph.value(r, P.resultId)) for r in graph.subjects(P.reportsStudy, study)]
    return {"pair": f"matched({fee(current)}, {fee(original)})",
            "direct": locate(current), "via_old": locate(original)}, records


def wrong_original(graph, core, rows, initial):
    """把 1012 的原行引用换成同申请、同价的重收行 1022。仅改内存副本。"""
    import case_data
    import lesson02
    import run
    from model import P, ROOT, run_shacl_validation

    case = lesson02.visit_graph(graph)
    current, = case.subjects(P.billedOn, case.value(lesson02.REFUND, P.reversal))
    old = case.value(current, P.reversesLine)
    later, = (f for f in case.subjects(P.forApplication, case.value(current, P.forApplication))
              if f not in (current, old))
    serial = str(case.value(later, P.feeSerial))
    case.set((current, P.reversesLine, later))
    data = case.serialize()
    shape = run_shacl_validation(data, core)
    business = run_shacl_validation(data, (ROOT / "rules.ttl").read_text())
    errors = [v.message.split()[0] for v in business.violations]

    # 同一错误交给上次的原样 SQL。更新的是内存 main 表，源库只读。
    with closing(sqlite3.connect(":memory:", uri=True)) as db:
        db.execute("ATTACH DATABASE ? AS src", (case_data.DB.as_uri() + "?mode=ro",))
        db.execute("""CREATE TABLE main.ods_dp_settlement_detail_duplicate AS
                      SELECT * FROM src.ods_dp_settlement_detail_duplicate""")
        before = len(db.execute(case_data.PAIR, case_data.KEY).fetchall())
        changed = db.execute("""UPDATE main.ods_dp_settlement_detail_duplicate SET init_feedetl_sn=?
                                WHERE organ_code=? AND data_source=? AND setl_hos_id=? AND feedetl_sn=?""",
                             (serial, *case_data.KEY, rows["pair"]["refund"]))
        assert before == changed.rowcount == 1
        count = len(db.execute(case_data.PAIR, case_data.KEY).fetchall())

    # 故意跳过 SQL 和图校验，测试规则引擎能否发现上游伪造的配对。
    bad = {**initial, "pair": f"matched(F1012, F{serial[-4:]})"}
    session = run.TruthMaintenanceSession(rules=run.RULES)
    run.update(session, bad, [])
    paths = [d.rule_id for d in session.explain(run.plain.LOCATED).derivations]
    queued = session.explain(run.plain.QUEUE).active
    assert serial.endswith("1022") and shape.conforms and errors == ["R02"] and count == 0
    assert paths == ["R1"] and queued
    return dict(wrong_serial=serial, structural_check=shape.conforms, business_errors=errors,
                sql_rows_before=before, sql_rows_after=count, injected=bad["pair"],
                remaining_paths=paths, queued=queued)


def main():
    rows, initial, steps, proof, result = direct()
    import lesson02
    import model
    import run

    with TemporaryDirectory() as folder:
        tmp = Path(folder)
        _, tables = model.read_snapshot(tmp)
        with patch.object(lesson02, "OUT", tmp):
            lesson02.mapping_test(tables, tmp)
        mapping = json.loads((tmp / "02-mapping.json").read_text())
        graph, summary = model.formal_graph(tables, tmp)
        facts, reports = from_graph(graph, rows)
        hybrid = {**initial, **facts}
        assert hybrid == initial and reports == [rows["reports"][0]["result_id"]]
        assert run.replay(hybrid) == (steps, proof)
        result["graph"] = dict(nodes=summary["nodes"], edges=summary["edges"], report_ids=reports,
            source_ids=[r["source"] for r in rows["reports"]], graph_facts=facts,
            same_steps_and_proof=True, queued=[s["queued"] for s in steps])
        result["mapping"] = {k: mapping[k] for k in ("correct", "changed")}
        result["wrong_original"] = wrong_original(graph, (tmp / "02-core.ttl").read_text(), rows, initial)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    (HERE / "result.json").write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
