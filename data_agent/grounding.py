"""单笔部分冲退的教学回放。独立会话隔离病例，使用原始业务时间和入库时间。"""
from dataclasses import asdict
from datetime import datetime, timedelta, timezone

from semantica.context import (
    ContextArtifactIndex, ContextDependencies, ContextRetriever, GroundedArtifact,
    GroundedContextAssembler, TruthSnapshotProvider,
)
from semantica.reasoning import Rule, TemporalTruthMaintenanceAdapter


CASE = "R12320411467389527W_2026061061000101"
LOCAL = timezone(timedelta(hours=8))
# R 只指当前会话内的一笔退费。规则由人编写，与自动归纳候选隔离。
RULES = [
    dict(rule_id="F1", name="部分冲退行已配平",
         conditions=["partial(R)", "offset(R)"], conclusion="balanced(R)"),
    dict(rule_id="I1", name="部分冲退已定位到检查",
         conditions=["balanced(R)", "study(R)"], conclusion="traced(R)"),
]


def _time(value):
    dt = datetime.fromisoformat(str(value))
    return dt.astimezone(LOCAL) if dt.tzinfo else dt.replace(tzinfo=LOCAL)


def _evidence(tables, case):
    def one(kind, key):
        matches = [r for r in tables[kind] if r["key"] == key]
        if len(matches) != 1:
            raise ValueError(f"{kind} 关联缺失或不唯一")
        return matches[0]

    refund = one("Refund", case)
    orig = one("Settlement", refund["original_key"])
    rev = one("Settlement", refund["reversal_key"])
    if not (orig["settlesVisit_key"] == rev["settlesVisit_key"]
            and orig["billingSystem"] == rev["billingSystem"]
            and (orig["reversalFlag"], rev["reversalFlag"]) == (0, 1)
            and _time(orig["recordedAt"]) < _time(rev["recordedAt"])
            and 0 < -rev["totalFen"] < orig["totalFen"]):
        raise ValueError("结算未通过同就诊、同系统、方向、时序和部分冲退校验")
    lines = [r for r in tables["FeeLine"] if r["billedOn_key"] == rev["key"]]
    if len(lines) != 1 or rev["lineCount"] != 1:
        raise ValueError("本例仅处理一条冲退明细")
    neg = lines[0]
    pos = one("FeeLine", neg["reversesLine_key"])
    app = one("Application", pos["forApplication_key"])
    study = one("Study", app["requestsStudy_key"])
    if not (pos["billedOn_key"] == orig["key"] and neg["forApplication_key"] == app["key"]
            and app["inVisit_key"] == rev["settlesVisit_key"] and neg["feeItem"] == pos["feeItem"]
            and neg["quantity"] == -pos["quantity"] < 0 and neg["priceFen"] == pos["priceFen"]
            and neg["lineFen"] == rev["totalFen"] == -pos["lineFen"] == neg["priceFen"] * neg["quantity"]):
        raise ValueError("冲退行未通过申请、项目、单价、数量和金额校验")

    evidence = []

    def add(code, fact, valid, rows, citation):
        known = max(_time(row["storedAt"]) for row in rows)
        evidence.append(dict(source=case, target=rows[-1]["key"], type=code,
                             valid_from=valid.isoformat(), recorded_at=known.isoformat(),
                             metadata=dict(keys=[r["key"] for r in rows], citation=citation,
                                           truth_maintenance=dict(support_id=code, fact=fact))))

    reversal = _time(rev["recordedAt"])
    add("header", "partial(R)", reversal, [refund, orig, rev],
        f"原单 {orig['localNumber']} 合计 {orig['totalFen']} 分，冲退单 {rev['localNumber']} 合计 {rev['totalFen']} 分。")
    add("line", "offset(R)", reversal, [orig, rev, pos, app, neg],
        f"明细 {neg['feeSerial']} 冲销 {pos['feeSerial']}，项目 {pos['feeItem']}，"
        f"数量 {neg['quantity']}，单价 {neg['priceFen']} 分。")
    add("exam", "study(R)", max(reversal, _time(study["performedAt"])), [neg, app, study],
        f"申请 {app['requestNumber']} 对应检查 {study['key']}，项目 {study['examName']}。")
    return evidence


class _ByRefund:
    """精确按退费键取候选，交给组装器按时间、事实和证据标记过滤。"""

    def __init__(self, case, records):
        self.case, self.records = case, records

    def search(self, *, query, limit):
        return self.records[:limit] if query == self.case else []


def _assembler(adapter, case, edges):
    provider = TruthSnapshotProvider(adapter, namespace=case)
    stamp = provider.capture().stamp
    index = ContextArtifactIndex(namespace=case)
    for edge in edges:
        code = edge["type"]
        index.register(GroundedArtifact(
            code, "citation", edge["metadata"]["citation"],
            ContextDependencies(required_support_ids=[code]), stamp, "dependencies"))
    records = []
    for key, fact, content, refs in [
        ("finance", "balanced(R)", "本次为部分冲退，对应原费用行与冲退行配平。", ("header", "line")),
        ("imaging", "traced(R)", "该冲退行可以经申请定位到检查。", ("line", "exam")),
    ]:
        index.register(GroundedArtifact(key, "summary", content, ContextDependencies(required_facts=[fact]),
                                        stamp, "dependencies", refs))
        records.append(dict(id=key, content=content, score=1.0, metadata={
            "grounded_artifact_id": key,
            "truth_maintenance": dict(schema_version=1, session_id=case,
                                      required_facts=[fact], required_support_ids=[])}))
    retriever = ContextRetriever(vector_store=_ByRefund(case, records), use_graph_expansion=False)
    return GroundedContextAssembler(retriever, provider=provider, artifacts=index)


def run(tables, case=CASE):
    """从已校验的投影构建单案事实，返回可信上下文和不影响正式结果的反事实实验。"""
    edges = _evidence(tables, case)
    # TemporalTruthMaintenanceAdapter 内部持有 TruthMaintenanceSession。
    adapter = TemporalTruthMaintenanceAdapter(rules=[Rule(**r) for r in RULES])
    valid = max(_time(e["valid_from"]) for e in edges)
    known = max(_time(e["recorded_at"]) for e in edges)
    delta = adapter.sync({"relationships": edges}, valid_at=valid, known_at=known)
    assembler = _assembler(adapter, case, edges)

    def view(snapshot, bundle):
        return dict(valid_at=snapshot.valid_at.astimezone(LOCAL).isoformat(),
                    known_at=snapshot.known_at.astimezone(LOCAL).isoformat(),
                    facts=sorted(snapshot.facts), context=bundle.text,
                    citations=[asdict(c) for c in bundle.citations],
                    excluded=[asdict(e) for e in bundle.exclusions])

    live = adapter.snapshot()
    current = view(live, assembler.assemble(case))
    # 假设晚到更正撤销“冲退行与原行配平”的证明。保留原证据，关闭知悉区间。
    later = known + timedelta(minutes=5)
    corrected = [dict(e, superseded_at=later.isoformat()) if e["type"] == "line" else e for e in edges]
    change = adapter.sync({"relationships": corrected}, valid_at=valid, known_at=later)
    after = view(adapter.snapshot(), assembler.assemble(case))

    def historical(at, seen):
        args = dict(valid_at=at, known_at=seen)
        return view(adapter.query_at(**args), assembler.assemble(case, **args))

    history = {
        "before_exam": historical(_time(edges[0]["valid_from"]), known),
        "before_ingest": historical(valid, _time(edges[2]["recorded_at"]) - timedelta(microseconds=1)),
        "as_known_then": historical(valid, known),
    }
    if history["as_known_then"] != current or adapter.facts != frozenset(after["facts"]):
        raise RuntimeError("历史回放不一致或移动了当前会话")
    return dict(case=case, policy="单行部分冲退教学规则 v1，未获生产审批", rules=RULES,
                supports=edges, proof=[asdict(e) for e in live.explanations], **current, history=history,
                events=[dict(event="入库", added=sorted(delta.added_facts)),
                        dict(event="模拟迟到更正", retracted="line", removed=sorted(change.removed_facts), **after)])
