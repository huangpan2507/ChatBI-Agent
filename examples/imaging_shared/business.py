"""两组共用的定义、证据提取与消费端。只处理这次单冲退行的教学切片。"""
import json
from .source import HERE, LESSON


def catalog(owl):
    if not owl:
        pairs = json.loads((HERE / "dictionary.json").read_text())
        return lambda src, rel, dst: pairs.get(rel) == [src, dst]
    from semantica.semantic_extract import ExtractionSchema
    schema = ExtractionSchema.from_owl(str(LESSON / "imaging.ttl"))
    return schema.allows_relation


def graph(rows, allows):
    # 本切片中各类的实际键互不重复。用实体所在的投影判断目标类型。
    nodes = {r["key"]: (kind, r) for kind, records in rows.items() for r in records}
    assert len(nodes) == sum(map(len, rows.values()))
    edges = []
    for key, (src, row) in nodes.items():
        for field, target in row.items():
            if not field.endswith("_key") or target is None:
                continue
            rel, dst = field[:-4], nodes[target][0]
            if not allows(src, rel, dst):
                raise ValueError((src, rel, dst))
            edges.append((key, rel, target))
    return nodes, edges


def evidence(rows, allows):
    nodes, edges = graph(rows, allows)

    def one(key, rel):
        dest, = [b for a, p, b in edges if a == key and p == rel]
        return dest

    def incoming(key, rel):
        return [a for a, p, b in edges if b == key and p == rel]

    refund, = rows["Refund"]
    rid = refund["key"]
    orig, rev = one(rid, "original"), one(rid, "reversal")
    neg, = incoming(rev, "billedOn")
    pos = one(neg, "reversesLine")
    app = one(pos, "forApplication")
    study = one(app, "requestsStudy")
    visit = one(app, "inVisit")
    data = {k: r for k, (_, r) in nodes.items()}
    supports = {}

    def put(fact, *keys):
        supports["E" + str(len(supports) + 1)] = {"fact": fact, "keys": list(keys)}

    def signature(key):
        line = data[key]
        return line["feeItem"], line["priceFen"], line["quantity"], line["lineFen"]

    # 仅以同申请、收费项目名、单价、数量、金额及时间识别候选重收。
    a, b = data[orig], data[rev]
    if (one(orig, "settlesVisit") == one(rev, "settlesVisit") == visit
            and a["billingSystem"] == b["billingSystem"] and a["recordedAt"] < b["recordedAt"]
            and (a["reversalFlag"], b["reversalFlag"]) == (0, 1) and a["totalFen"] > 0 > b["totalFen"]):
        put("linked(R)", rid, orig, rev, visit)
    item, price, qty, amount = signature(pos)
    if (one(pos, "billedOn") == orig and one(neg, "forApplication") == app
            and amount == price * qty > 0 and signature(neg) == (item, price, -qty, -amount)):
        put("offset(R, A)", pos, neg, app, rid)
    candidates = []
    for line in incoming(app, "forApplication"):
        bill = one(line, "billedOn")
        c = data[bill]
        if (signature(line) == signature(pos) and one(bill, "settlesVisit") == visit
                and c["reversalFlag"] == 0 and c["billingSystem"] == b["billingSystem"]
                and c["recordedAt"] > b["recordedAt"]):
            candidates.append(line)
    if len(candidates) == 1:
        again, = candidates
        put("recharged(R, A)", pos, again, one(again, "billedOn"), rev, app, visit)
    put("requested(A, S)", app, study)
    for report in incoming(study, "reportsStudy"):
        if data[report]["resultId"]:
            put("report(S)", report, study)
    series = incoming(study, "seriesOf")
    images = [i for s in series for i in incoming(s, "storedIn")]
    if (len(images) == data[study]["imageTotal"] > 0
            and all(len(incoming(s, "storedIn")) == data[s]["imageCount"] > 0 for s in series)
            and all(data[i]["objectBytes"] > 0 for i in images)):
        put("objects(S)", study, *series, *images)
    return dict(bindings=dict(R=rid, A=app, S=study), supports=supports, edge_count=len(edges))


# 每个会话只含一个案件。R、A、S 的完整键在 bindings 中。
RULES = {
    "F1": (["linked(R)", "offset(R, A)"], "balanced(R)"),
    "F2": (["balanced(R)", "recharged(R, A)", "requested(A, S)"], "rebilled(R, S)"),
    "Q1": (["report(S)"], "supported(S)"),
    "Q2": (["objects(S)"], "supported(S)"),
    "Q3": (["report(S)", "objects(S)"], "both(S)"),
    "A1": (["rebilled(R, S)", "supported(S)"], "review(R, S)"),
}


def apps(facts):
    return {
        "finance": {"原行冲退配平": "balanced(R)" in facts, "同检查重收候选": "rebilled(R, S)" in facts},
        "quality": {"达到佐证门槛": "supported(S)" in facts, "报告和对象计数均有佐证": "both(S)" in facts},
        "audit": "建议人工复核解除预警" if "review(R, S)" in facts else "保留预警，待补证",
    }
