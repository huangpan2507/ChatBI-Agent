"""Python + SQL 工具。当前案例很小，每次从仍有效的凭据完整重算。"""
from collections import defaultdict

from case_data import events, load

PAIR = "matched(F1012, F1002)"
DIRECT, OLD = "lineStudy(F1012, DR)", "lineStudy(F1002, DR)"
REPORT = "reportIndex(DR, BG202606101002782)"
VIEWS, AP, LAT = "requiredViews(DR, AP, LAT)", "listed(AP)", "listed(LAT)"
ORG = "refundAt(F1012, ML)"
LOCATED = "located(F1012, DR)"
REPORT_FOR = "reportFor(F1012, DR, BG202606101002782)"
IMAGES = "imagesIndexed(DR)"
IMAGES_FOR = "imagesFor(F1012, DR)"
READY = "indexReady(F1012)"
QUEUE = "reviewQueue(ML, F1012)"


def recompute(active):
    sources = defaultdict(list)
    for key, fact in sorted(active.items()):
        sources[fact].append(key)

    # 同一目标允许多条理由。每个分支显式记录命中的条件，供界面追问。
    why = defaultdict(list)
    if PAIR in sources and DIRECT in sources:
        why[LOCATED].append(("R1", [PAIR, DIRECT]))
    if PAIR in sources and OLD in sources:
        why[LOCATED].append(("R2", [PAIR, OLD]))
    if LOCATED in why and REPORT in sources:
        why[REPORT_FOR].append(("R3", [LOCATED, REPORT]))
    if VIEWS in sources and AP in sources and LAT in sources:
        why[IMAGES].append(("R4", [VIEWS, AP, LAT]))
    if LOCATED in why and IMAGES in why:
        why[IMAGES_FOR].append(("R5", [LOCATED, IMAGES]))
    if REPORT_FOR in why and IMAGES_FOR in why:
        why[READY].append(("R6", [REPORT_FOR, IMAGES_FOR]))
    if READY in why and ORG in sources:
        why[QUEUE].append(("R7", [READY, ORG]))
    return dict(sources), dict(why)


def step(active, previous, additions, withdrawals):
    for key in withdrawals:
        active.pop(key)
    active.update(additions)
    sources, why = recompute(active)
    now = sources.keys() | why.keys()
    return sources, why, now - previous, previous - now


if __name__ == "__main__":
    _, initial = load()
    active, facts = {}, set()
    for stage, additions, withdrawals in events(initial):
        sources, why, added, removed = step(active, facts, additions, withdrawals)
        facts = sources.keys() | why.keys()
        print(stage, QUEUE in why, "报告来源", sources.get(REPORT, []),
              "定位", [rule for rule, _ in why.get(LOCATED, [])],
              "新增", sorted(added), "撤回", sorted(removed))
