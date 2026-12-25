"""两条路径共用口径和统计粒度。关系来自手写 JOIN 或第二讲的 OWL 映射。"""
from collections import defaultdict

# 业务选择由人确认。不能根据两个类之间的距离决定退费范围。
SCOPES = {
    "current": ("reversal", "FeeLine"),
    "original": ("original", "FeeLine"),
    "visit": ("reversal", "Visit"),
}
TARGETS = ("Study", "Report", "Series", "StoredImage")


def handwritten(role, via, target):
    # 直接 SQL 也复用公共部分。三种统计范围、四种对象不必写十二条查询。
    bridge = {
        "FeeLine": """JOIN FeeLine ON FeeLine.billedOn_key = Settlement.key
JOIN Application ON FeeLine.forApplication_key = Application.key""",
        "Visit": """JOIN Visit ON Settlement.settlesVisit_key = Visit.key
JOIN Application ON Application.inVisit_key = Visit.key""",
    }
    series = "JOIN Series ON Series.seriesOf_key = Study.key"
    tail = {
        "Study": "",
        "Report": "JOIN Report ON Report.reportsStudy_key = Study.key",
        "Series": series,
        "StoredImage": series + "\nJOIN StoredImage ON StoredImage.storedIn_key = Series.key",
    }
    return f"""JOIN Settlement ON Refund.{role}_key = Settlement.key
{bridge[via]}
JOIN Study ON Application.requestsStudy_key = Study.key
{tail[target]}""".strip()


def candidates(keys, target):
    """本例只枚举不重复类的路径。正向和反向使用同一个外键条件。"""
    neighbors = defaultdict(list)
    for owner, column, name, ref in sorted(keys):
        condition = f"{owner}.{column} = {ref}.key"
        neighbors[owner].append((ref, name, condition))
        neighbors[ref].append((owner, name, condition))

    def walk(nodes, names, joins):
        if nodes[-1] == target:
            yield nodes, names, "\n".join(joins)
            return
        for other, name, condition in neighbors[nodes[-1]]:
            if other not in nodes:
                yield from walk(nodes + [other], names + [name],
                                joins + [f"JOIN {other} ON {condition}"])

    return list(walk(["Refund"], [], []))


def choose(paths, role=None, via=None):
    matches = [(names, sql) for nodes, names, sql in paths
               if (role is None or names[0] == role) and (via is None or via in nodes)]
    if len(matches) != 1:
        raise ValueError(f"候选路径 {len(matches)} 条，需确认结算角色和途经对象")
    return matches[0]


def query(target, joins):
    # 每个退费、检查、目标键一行。次数用来观察同一检查的多条费用行造成的重复。
    return f"""SELECT Refund.key AS refund_id, Study.key AS study_id, Study.examName AS exam,
       {target}.key AS target_id, COUNT(*) AS raw_hits
FROM Refund
{joins}
GROUP BY Refund.key, Study.key, Study.examName, {target}.key
ORDER BY refund_id, study_id, target_id"""
