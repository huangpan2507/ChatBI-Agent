"""只允许模型查询经发布包校验的语义投影，按查询实际使用的类生成 Doris CTE。"""
import sqlglot
from sqlglot import exp
from sqlglot.optimizer.qualify import qualify
from sqlglot.optimizer.scope import build_scope

_ALLOWED = set("""
    select with cte from table tablealias identifier column alias join subquery union distinct
    where group having order ordered limit offset paren and or not is in exists eq neq lt lte gt gte
    null literal boolean neg add sub mul div mod case if coalesce nullif cast datatype datatypeparam
    star count sum min max avg round abs floor ceil greatest least rownumber window windowspec
    rank denserank lag lead strposition concat concatws groupconcat like between upper lower trim
    substring substringindex left right length year month day tsordstodate tsordstotimestamp
    timetostr timestamptrunc datediff timestampdiff var
""".split())
_HIDDEN = {"visitNumber", "registrationNumber", "applyingDoctorCode", "reportingDoctorCode"}
_PATIENT_KEYS = {("Patient", "key"), ("Visit", "forPatient_key")}


def _views(projections):
    views = {}
    for name, binding in projections.items():
        view = sqlglot.parse_one(binding["sql"], read="doris")
        view.set("expressions", [f for f in view.selects if f.alias_or_name not in _HIDDEN])
        views[name] = view
    return views


def allowed_fields(projections: dict) -> dict[str, list[str]]:
    return {name: view.named_selects for name, view in _views(projections).items()}


def _check_patient_keys(scope):
    def origin(column):
        if isinstance(column, exp.Column) and column.table in scope.selected_sources:
            source = scope.selected_sources[column.table][1]
            if isinstance(source, exp.Table):
                return source.name, column.name

    for column in scope.columns:
        if origin(column) not in _PATIENT_KEYS:
            continue
        parent = column.parent
        if isinstance(parent, exp.Distinct):
            parent = parent.parent
        if isinstance(parent, exp.Count):
            continue
        if (isinstance(parent, exp.EQ) and parent.find_ancestor(exp.Join)
                and {origin(parent.left), origin(parent.right)} == _PATIENT_KEYS):
            continue
        raise ValueError("患者标识仅允许用于 Patient.key 与 Visit.forPatient_key 的等值连接或 COUNT")


def compile_sql(sql: str, projections: dict, limit: int = 100) -> str:
    """输入是模型的逻辑查询和可信的发布包投影，输出可交给 execute_sql 的单条 SQL。"""
    if not isinstance(sql, str) or not sql.strip() or len(sql) > 20000 or not 0 < limit <= 1000:
        raise ValueError("SQL 为空、过长或行数上限无效")
    try:
        statements = sqlglot.parse(sql, read="doris")
        if len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.Union)):
            raise ValueError("仅允许单条 SELECT 或非递归 WITH 查询")
        query = statements[0]
        views = _views(projections)
        reserved = {name.lower() for name in views}
        for node in query.walk():
            if node.key not in _ALLOWED or node.args.get("recursive"):
                raise ValueError(f"不允许的 SQL 表达式 {node.key}")
            if isinstance(node, exp.Table) and (node.db or node.catalog or not isinstance(node.this, exp.Identifier)):
                raise ValueError("禁止跨库查询及表值函数")
            if isinstance(node, exp.Star) and not isinstance(node.parent, exp.Count):
                raise ValueError("请显式列出需要的字段")
            if isinstance(node, exp.CTE) and node.alias.lower() in reserved:
                raise ValueError("CTE 不得覆盖已发布的类")
            if isinstance(node, exp.Limit) and not node.expression.is_int:
                raise ValueError("LIMIT 必须是非负整数常量")

        schema = {name: {field: "UNKNOWN" for field in view.named_selects} for name, view in views.items()}
        qualify(query, dialect="doris", schema=schema, max_nodes=4096)
        for column in query.find_all(exp.Column):
            if not column.table and not (isinstance(column.parent, exp.Ordered)
                                         and column.name in column.find_ancestor(exp.Select, exp.Union).named_selects):
                raise ValueError(f"未确认列来源 {column.name}")
        root = build_scope(query)
        refs = root.ref_count()
        used = set()
        for scope in root.traverse():
            if scope.is_cte and not refs[id(scope)]:
                raise ValueError("禁止未使用的 CTE")
            if isinstance(scope.expression, exp.Union):
                continue
            if not scope.selected_sources:
                raise ValueError("查询必须读取已发布的业务类")
            for _, source in scope.selected_sources.values():
                if isinstance(source, exp.Table):
                    if source.name not in views:
                        raise ValueError(f"未发布的业务类 {source.name}")
                    used.add(source.name)
            _check_patient_keys(scope)
            if not isinstance(scope.expression.parent, exp.Exists) and not any(
                    f.find(exp.Column, exp.Count, exp.RowNumber, exp.Exists) for f in scope.expression.selects):
                raise ValueError("不允许用常量代替查询结果")
        names = query.named_selects
        if not used or len(names) != len(query.selects) or len(set(n.lower() for n in names)) != len(names):
            raise ValueError("请使用已发布的业务类并为每列指定唯一名称")
        if query.args.get("limit") is None or int(query.args["limit"].expression.this) > limit:
            query = query.limit(limit)
        prefix = [exp.CTE(this=view, alias=exp.TableAlias(this=exp.to_identifier(name)))
                  for name, view in views.items() if name in used]
        query.set("with_", exp.With(expressions=prefix + query.ctes))
        return query.sql("doris", identify=True, comments=False, unsupported_level=sqlglot.ErrorLevel.RAISE)
    except (sqlglot.errors.SqlglotError, RecursionError, KeyError, IndexError, TypeError) as exc:
        raise ValueError(f"无法校验 SQL，请核对类名及字段 {exc}") from exc
