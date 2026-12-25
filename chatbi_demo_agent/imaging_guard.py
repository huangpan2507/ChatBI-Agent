"""对模型生成的 SQLite 读查询按本次任务的字段和参数契约进行校验。"""
from __future__ import annotations

import re

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import build_scope

# 只放行本业务用到的表达式。未知函数、表值函数、写操作和集合拼接均不在内。
_ALLOWED = set("""
    select with cte from table tablealias identifier column alias join subquery distinct
    where group having order ordered paren and or not is in exists eq neq lt lte gt gte
    null literal placeholder neg add sub mul div case if coalesce nullif cast datatype
    star count sum min max avg round abs strposition rownumber window filter
""".split())


def _bind(query, params):
    slots = list(query.find_all(exp.Placeholder))
    if not slots and not params:
        return
    from .imaging import CASE_KEYS, _literal

    if {slot.name for slot in slots} != set(params) or not set(params) <= {"hospital", *CASE_KEYS}:
        raise ValueError("命名参数与当前任务不一致")
    for slot in slots:
        # 参数只能用在筛选或关联条件中，不能用 SELECT :hospital 冒充查询结果。
        test = slot.parent
        if isinstance(test, exp.EQ):
            valid = isinstance(test.left if test.right is slot else test.right, exp.Column)
        elif isinstance(test, exp.In):
            valid = isinstance(test.this, exp.Column) and test.expressions == [slot]
        elif isinstance(test, exp.StrPosition):
            valid = (slot.name == "hospital" and isinstance(test.this, exp.Column)
                     and isinstance(test.parent, exp.GT) and test.parent.right == exp.Literal.number(0))
            test = test.parent
        else:
            valid = False
        if not valid:
            raise ValueError("命名参数应与字段比较")
        while isinstance(test.parent, (exp.Paren, exp.And)):
            test = test.parent
        if not isinstance(test.parent, (exp.Where, exp.Join)) or not isinstance(test.parent.parent, exp.Select):
            raise ValueError("命名参数必须用于 WHERE 或 JOIN 条件")
        slot.replace(exp.Literal.string(_literal(params[slot.name])[1:-1]))


def _origin(scope, column):
    """沿 CTE/子查询的直接投影追溯连接列，不把换算后的表达式当作键。"""
    while scope is not None:
        if column.table not in scope.selected_sources:
            scope = scope.parent
            continue
        source = scope.selected_sources[column.table][1]
        if isinstance(source, exp.Table):
            return source.name, column.name
        scope = source
        field = next((f for f in scope.expression.selects if f.alias_or_name == column.name), None)
        if field is None or not isinstance(field.unalias(), exp.Column):
            break
        column = field.unalias()
    raise ValueError(f"连接键 {column.name} 必须来自原始列")


def _check_edges(root, joins):
    used = set()
    for scope in root.traverse():
        sources = scope.selected_sources
        if scope.is_subquery and not scope.is_correlated_subquery:
            raise ValueError("独立子查询不能代替本体关联，请用 CTE 和等值连接")
        conditions = [(join.this.alias_or_name, join.args.get("on"))
                      for join in scope.expression.args.get("joins") or []]
        if scope.is_correlated_subquery:
            conditions.append((None, scope.expression.args.get("where")))
        for alias, condition in conditions:
            pairs = {}
            if isinstance(condition, exp.Where):
                condition = condition.this
            for eq in condition.flatten() if isinstance(condition, exp.And) else [condition]:
                if not isinstance(eq, exp.EQ) or not all(isinstance(x, exp.Column) for x in (eq.left, eq.right)):
                    continue
                a, b = eq.left, eq.right
                if alias and alias not in (a.table, b.table):
                    continue
                if not alias and (a.table in sources) == (b.table in sources):
                    continue
                left, x = _origin(scope, a)
                right, y = _origin(scope, b)
                if (right, left) in joins:
                    left, right, x, y, a, b = right, left, y, x, b, a
                pairs.setdefault((left, right, a.table, b.table), set()).add((x, y))
            if not pairs:
                raise ValueError("每个 JOIN 或关联子查询都需要明确的本体等值连接键")
            for (left, right, _, _), fields in pairs.items():
                if (left, right) not in joins or fields != set(joins[left, right]):
                    raise ValueError(f"{left} 与 {right} 的等值连接不符合声明的关系或缺键")
                used.add((left, right))
    if used != set(joins):
        raise ValueError("声明的本体关系和查询中的实际连接不一致")


def checked_sql(sql: str, *, tables: dict[str, list[str]], output: list[str] | None, params: dict[str, str],
                preserve_rows: bool = False, joins: dict | None = None, values: tuple[str, ...] = ()) -> str:
    """用 SQLGlot 按作用域解析 CTE 和列名。只执行从已校验语法树重新生成的 SQL。"""
    if not isinstance(sql, str) or not sql.strip() or len(sql) > 20000:
        raise ValueError("SQL 为空或过长")
    try:
        statements = sqlglot.parse(sql, dialect="sqlite")
        if len(statements) != 1 or not isinstance(statements[0], exp.Select):
            raise ValueError("只允许单条 SELECT 或非递归 WITH 查询")
        query = statements[0]
        if preserve_rows and query.find(exp.Distinct, exp.Group, exp.Having):
            raise ValueError("源端取证必须保留重复行，所有层都禁止 DISTINCT、GROUP BY 和 HAVING")
        if preserve_rows:
            for select in query.find_all(exp.Select):
                for field in select.selects:
                    value = field.unalias()
                    if (field.alias_or_name == "row_count" and isinstance(value, exp.Window)
                            and isinstance(value.this, exp.Count) and isinstance(value.this.this, exp.Star)
                            and not any(value.args.get(k) for k in ("partition_by", "order", "spec"))):
                        continue
                    if not isinstance(value, exp.Column):
                        raise ValueError("取证各层只能选原始字段及 COUNT(*) OVER ()，不得换算单位或计算金额")
        for node in query.walk():
            if node.key not in _ALLOWED or node.args.get("recursive"):
                raise ValueError(f"不允许的 SQL 表达式 {node.key}")
            if isinstance(node, exp.Table) and (node.db or node.catalog or not isinstance(node.this, exp.Identifier)):
                raise ValueError("不允许跨库引用或表值函数")
            if isinstance(node, exp.Literal):
                if node.is_string and joins is not None and (not node.this or node.this in values):
                    continue
                if node.is_string or not re.fullmatch(r"(?:0|1|2|100)(?:\.0*)?", node.this):
                    raise ValueError("只允许已观察的文本和常数 0、1、2、100" if joins is not None
                                     else "禁止硬编码业务值，请使用命名参数")
            if isinstance(node, exp.Star) and not isinstance(node.parent, exp.Count):
                raise ValueError("请显式列出所需字段")

        schema = {table: {col: "UNKNOWN" for col in fields} for table, fields in tables.items()}
        qualify(query, dialect="sqlite", schema=schema, max_nodes=4096)
        # qualify 可能保留 HAVING 中未解析的列，只有 ORDER BY 可直接引用投影别名。
        for column in query.find_all(exp.Column):
            if not column.table and not (isinstance(column.parent, exp.Ordered)
                                         and column.name in column.find_ancestor(exp.Select).named_selects):
                raise ValueError(f"无法确认字段来源 {column.name}")
        root = build_scope(query)
        refs = root.ref_count()
        allowed_tables = {name.lower() for name in tables}
        used_tables = set()
        if any(cte.alias.lower() in allowed_tables for cte in query.find_all(exp.CTE)):
            raise ValueError("CTE 不得与业务表重名")
        for scope in root.traverse():
            if scope.is_cte and not refs[id(scope)]:
                raise ValueError("不允许未引用的 CTE")
            if not scope.selected_sources:
                raise ValueError("查询必须读取业务表")
            for _, source in scope.selected_sources.values():
                if isinstance(source, exp.Table) and source.name.lower() not in allowed_tables:
                    raise ValueError(f"当前阶段不可访问表 {source.name}")
                if isinstance(source, exp.Table):
                    used_tables.add(source.name.lower())
            if not isinstance(scope.expression.parent, exp.Exists):
                for field in scope.expression.selects:
                    if not field.find(exp.Column, exp.Count, exp.RowNumber, exp.Exists):
                        raise ValueError("不允许使用常量伪造结果列")
        names = query.named_selects
        if joins is not None:
            if used_tables != allowed_tables:
                raise ValueError("声明的实体和实际使用的业务表不一致")
            _check_edges(root, joins)
        if len(names) != len(query.selects) or not all(names) or len(set(names)) != len(names):
            raise ValueError("请给每个输出字段指定唯一列名")
        if output is not None and (len(names) != len(output) or set(names) != set(output)):
            raise ValueError("结果列与任务要求不一致")
        _bind(query, params)
        return query.sql("sqlite", comments=False, unsupported_level=sqlglot.ErrorLevel.RAISE)
    except (sqlglot.errors.SqlglotError, RecursionError, KeyError, IndexError, TypeError) as exc:
        raise ValueError(f"无法解析查询或校验字段 {exc}") from exc
