"""实跑 Semantica，对照独立的 Python 工具，输出可逐步核查的记录。"""
import json
from pathlib import Path

from ask import proof  # 复用前面影像云第 3 讲的递归解释函数
from semantica.reasoning import FactSupport, Rule, TruthMaintenanceSession

import plain
from case_data import events, load

RULES = [
    Rule("R1", "沿冲退行找检查",
         ["matched(?f, ?o)", "lineStudy(?f, ?s)"], "located(?f, ?s)"),
    Rule("R2", "沿已配对的原行找检查",
         ["matched(?f, ?o)", "lineStudy(?o, ?s)"], "located(?f, ?s)"),
    Rule("R3", "把这项检查的报告号挂到冲退行",
         ["located(?f, ?s)", "reportIndex(?s, ?p)"], "reportFor(?f, ?s, ?p)"),
    Rule("R4", "本例要求的两个体位都有目录项",
         ["requiredViews(?s, ?a, ?b)", "listed(?a)", "listed(?b)"], "imagesIndexed(?s)"),
    Rule("R5", "把成对目录挂到冲退行",
         ["located(?f, ?s)", "imagesIndexed(?s)"], "imagesFor(?f, ?s)"),
    Rule("R6", "同一费用行和检查同时具备报告号及影像目录",
         ["reportFor(?f, ?s, ?p)", "imagesFor(?f, ?s)"], "indexReady(?f)"),
    Rule("R7", "按冲退所属机构列入人工复核清单",
         ["indexReady(?f)", "refundAt(?f, ?h)"], "reviewQueue(?h, ?f)"),
]


def update(session, additions, withdrawals):
    return session.apply(
        assertions=[FactSupport(key, fact) for key, fact in additions.items()],
        retractions=withdrawals,
    )


def explain_all(session):
    sources, why = {}, {}
    for fact in sorted(session.facts):
        info = session.explain(fact)
        if info.explicit_support_ids:
            sources[fact] = list(info.explicit_support_ids)
        if info.derivations:
            why[fact] = [(d.rule_id, list(d.premises)) for d in info.derivations]
    return sources, why


def compare(session, delta, baseline):
    sources, why = explain_all(session)
    assert (sources, why, delta.added_facts, delta.removed_facts) == baseline
    assert session.facts == sources.keys() | why.keys()
    return sources, why


def replay(initial):
    session = TruthMaintenanceSession(rules=RULES)
    active, previous, steps = {}, set(), []
    for stage, additions, withdrawals in events(initial):
        baseline = plain.step(active, previous, additions, withdrawals)
        previous = baseline[0].keys() | baseline[1].keys()
        delta = update(session, additions, withdrawals)
        sources, why = compare(session, delta, baseline)
        assert {s.support_id: s.fact for s in delta.added_supports} == additions
        assert sorted(s.support_id for s in delta.removed_supports) == sorted(withdrawals)
        queue = session.explain(plain.QUEUE)
        steps.append(dict(stage=stage, version=delta.version, add=additions, withdraw=withdrawals,
                          removed_supports={s.support_id: s.fact for s in delta.removed_supports},
                          added=sorted(delta.added_facts), removed=sorted(delta.removed_facts),
                          sources=sources, derivations=why, queued=queue.active,
                          python_queued=plain.QUEUE in baseline[1]))
        print(stage, "v", delta.version, "报告", sources.get(plain.REPORT, []),
              "定位", [r for r, _ in why.get(plain.LOCATED, [])], "入队", queue.active,
              "新增", len(delta.added_facts), "撤回", len(delta.removed_facts))
        if stage == "T2":
            checkpoint = session.to_checkpoint()
        if stage == "T3":
            assert not queue.active and not queue.derivations
            old = TruthMaintenanceSession.from_checkpoint(checkpoint)
            assert explain_all(old) == (steps[-2]["sources"], steps[-2]["derivations"])
            historical_proof = proof(old, plain.QUEUE)
    assert [s["queued"] for s in steps] == [True, True, True, False, False, False, True, False, True]
    return steps, historical_proof


def check_combinations(initial):
    # 格雷码让相邻输入只改变一份凭据，用同一会话连续检查两个方向的变化。
    session = TruthMaintenanceSession(rules=RULES)
    active, previous, count = {}, set(), 0
    total = 1 << len(initial)
    for i in range(total):
        mask = i ^ (i >> 1)
        selected = {k for j, k in enumerate(initial) if mask & (1 << j)}
        additions = {k: initial[k] for k in selected - active.keys()}
        withdrawals = sorted(active.keys() - selected)
        baseline = plain.step(active, previous, additions, withdrawals)
        previous = baseline[0].keys() | baseline[1].keys()
        delta = update(session, additions, withdrawals)
        compare(session, delta, baseline)
        expected = ({"pair", "org", "views", "ap", "lat"} <= selected
                    and bool(selected & {"direct", "via_old"}) and bool(selected & {"emr", "yb"}))
        assert session.explain(plain.QUEUE).active == expected, selected
        count += int(expected)
    return dict(matched=total, queued=count, not_queued=total - count)


if __name__ == "__main__":
    rows, initial = load()
    steps, proof_t2 = replay(initial)
    checks = check_combinations(initial)
    print(checks)
    trace = dict(rows=rows, steps=steps, restored_proof_T2=proof_t2, combinations=checks)
    Path(__file__).with_name("trace.json").write_text(
        json.dumps(trace, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
