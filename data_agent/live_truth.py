"""把模型查询得到的单笔冲退证据交给 Semantica，按请求时点重新推导。"""
from dataclasses import asdict
from decimal import Decimal, InvalidOperation

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import build_scope


_BILL = "key localNumber settlesVisit_key billingSystem reversalFlag totalFen recordedAt storedAt"
_LINE = "key billedOn_key forApplication_key feeSerial feeItem quantity priceFen lineFen storedAt"
# 每个角色只定义一组可核查的原始列。连接路径和筛选条件来自模型。
_ROLES = {
    "r": ("Refund", "退费", "key original_key reversal_key storedAt"),
    "o": ("Settlement", "原单", _BILL),
    "v": ("Settlement", "冲退单", _BILL + " lineCount"),
    "p": ("FeeLine", "原费用行", _LINE),
    "n": ("FeeLine", "冲退行", _LINE + " reversesLine_key"),
    "a": ("Application", "申请", "key inVisit_key requestsStudy_key requestNumber storedAt"),
    "s": ("Study", "检查", "key examName performedAt storedAt"),
}
_NUMBERS = {"reversalFlag", "totalFen", "lineCount", "quantity", "priceFen", "lineFen"}

CONTRACT = (
    "单行部分冲退取证须精确返回一行。下列每个角色直接引用对应类并使用独立表别名。"
    "逐列选择所有所列字段，以 角色_原字段 名作列别名，如 r.key AS r_key、"
    "n.reversesLine_key AS n_reversesLine_key。不得用常量、聚合或计算列代替。\n"
    + "\n".join(f"{role} {kind}({label}) {fields}" for role, (kind, label, fields) in _ROLES.items())
)


def check_projection(sql: str):
    """在通用只读校验之外，拒绝把模型生成的值或拼凑的字段当成取证列。"""
    query = sqlglot.parse_one(sql, dialect="doris")
    if not isinstance(query, exp.Select):
        raise ValueError("取证必须是单个 SELECT")
    sources = {k.lower(): src for k, (_, src) in build_scope(query).selected_sources.items()}
    fields = {p.alias_or_name.lower(): p.unalias() for p in query.selects}
    if len(fields) != len(query.selects):
        raise ValueError("取证列别名重复")
    for role, (kind, _, names) in _ROLES.items():
        source = None
        for name in names.split():
            label = f"{role}_{name}"
            column = fields.get(label.lower())
            if not isinstance(column, exp.Column) or column.name.lower() != name.lower():
                raise ValueError(f"{label} 必须直接选用 {kind}.{name}")
            table = sources.get(column.table.lower())
            if (not isinstance(table, exp.Table) or table.name.lower() != kind.lower()
                    or (source is not None and table is not source)):
                raise ValueError(f"角色 {role} 的所有取证列须来自同一 {kind} 表别名")
            source = table


def _value(value, field):
    if value is None or value == "":
        raise ValueError(f"取证字段 {field} 缺失")
    if field not in _NUMBERS:
        return str(value)
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError(f"{field} 不是数值") from exc
    if not number.is_finite() or number != number.to_integral_value():
        raise ValueError(f"{field} 必须是整数")
    return int(number)


def reason(rows: list[dict], *, valid_at: str | None = None, known_at: str | None = None) -> dict:
    """只接受来自 MCP 的明细行。按案件新建会话，只暴露两个时点下有效的支持。"""
    from . import grounding as g

    if len(rows) != 1:
        raise ValueError("请用机构、系统和业务键定位一笔单行部分冲退，取证须恰好一行")
    row = {k.lower(): v for k, v in rows[0].items()}
    tables = {}
    for role, (kind, _, fields) in _ROLES.items():
        entry = {f: _value(row.get(f"{role}_{f}".lower()), f) for f in fields.split()}
        tables.setdefault(kind, []).append(entry)
    case = tables["Refund"][0]["key"]
    edges = g._evidence(tables, case)
    valid = g._time(valid_at or known_at) if valid_at or known_at else max(g._time(e["valid_from"]) for e in edges)
    known = g._time(known_at) if known_at else max(g._time(e["recorded_at"]) for e in edges)
    adapter = g.TemporalTruthMaintenanceAdapter(rules=[g.Rule(**r) for r in g.RULES])
    adapter.sync({"relationships": edges}, valid_at=valid, known_at=known)
    snap = adapter.snapshot()
    bundle = g._assembler(adapter, case, edges).assemble(case)
    active = {s.support_id for s in snap.active_supports}
    return dict(case=case, valid_at=valid.isoformat(), known_at=known.isoformat(),
                rules=g.RULES, facts=sorted(snap.facts), proof=[asdict(e) for e in snap.explanations],
                supports=[e for e in edges if e["type"] in active], context=bundle.text,
                citations=[asdict(c) for c in bundle.citations])
