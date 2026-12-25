"""把 OWL 换成人工维护的最小关系表，复用完全相同的路径选择器。"""
from joins import SCOPES, TARGETS, candidates, choose, query

RELATIONS = [
    ("Refund", "reversal", "Settlement"),
    ("Settlement", "settlesVisit", "Visit"),
    ("Application", "inVisit", "Visit"),
    ("Refund", "original", "Settlement"),
    ("FeeLine", "billedOn", "Settlement"),
    ("FeeLine", "forApplication", "Application"),
    ("Application", "requestsStudy", "Study"),
    ("Report", "reportsStudy", "Study"),
    ("Series", "seriesOf", "Study"),
    ("StoredImage", "storedIn", "Series"),
]


def substitute(plans):
    keys = [(owner, name + "_key", name, ref) for owner, name, ref in RELATIONS]
    used = set()
    for scope, (role, via) in SCOPES.items():
        for target in TARGETS:
            names, joins = choose(candidates(keys, target), role, via)
            used.update(names)
            assert query(target, joins) == plans[f"owl/{scope}/{target}"]
    assert used == {name for _, name, _ in RELATIONS}
    return dict(same_sql=len(SCOPES) * len(TARGETS), relations=sorted(used))
