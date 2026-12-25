from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any

from .models import ChartMetric, ChartPlan, DatasetSelection, FilterSpec, SqlPlan

LIST_DATASETS = "list_datasets"
GET_DATASET = "get_dataset"
GET_DATASET_INFO = "get_dataset_info"
EXECUTE_SQL_PREVIEW = "execute_sql_preview"
EXECUTE_SQL = "execute_sql"
PREVIEW_CHART_DATA = "preview_chart_data"
QUERY_DATASET = "query_dataset"
GET_CHART_TYPE_SCHEMA = "get_chart_type_schema"
GENERATE_EXPLORE_LINK = "generate_explore_link"
GENERATE_CHART = "generate_chart"
GENERATE_DASHBOARD = "generate_dashboard"
ADD_CHART_TO_EXISTING_DASHBOARD = "add_chart_to_existing_dashboard"
# Tools used by the custom-SQL (unregistered raw table) path.
LIST_DATABASES = "list_databases"
CREATE_VIRTUAL_DATASET = "create_virtual_dataset"
LIST_DASHBOARDS = "list_dashboards"
GET_DASHBOARD_INFO = "get_dashboard_info"


@dataclass(frozen=True)
class ToolProfile:
    name: str
    report_focus: bool
    list_datasets_tools: tuple[str, ...]
    get_dataset_tools: tuple[str, ...]
    sql_preview_tools: tuple[str, ...]
    chart_preview_tools: tuple[str, ...] = field(default_factory=tuple)
    chart_schema_tools: tuple[str, ...] = field(default_factory=tuple)
    chart_publish_tools: tuple[str, ...] = field(default_factory=tuple)
    dashboard_publish_tools: tuple[str, ...] = field(default_factory=tuple)
    # Custom-SQL path (unregistered raw tables).
    list_databases_tools: tuple[str, ...] = field(default_factory=tuple)
    execute_sql_tools: tuple[str, ...] = field(default_factory=tuple)
    create_virtual_dataset_tools: tuple[str, ...] = field(default_factory=tuple)


# Single tool profile: the full report-capable tool set. Whether write tools
# (generate_chart / generate_dashboard) actually fire is gated at runtime by
# `report_focus`, which is derived from the DEMO_READ_ONLY switch rather than
# baked into a named profile. (Previously there were two named profiles whose
# only real difference was this boolean; the read-only one had become a dead
# shadow, so it was collapsed into a single switch.)
_BASE_PROFILE = ToolProfile(
    name="report",
    report_focus=True,
    list_datasets_tools=(LIST_DATASETS,),
    get_dataset_tools=(GET_DATASET_INFO, GET_DATASET),
    sql_preview_tools=(EXECUTE_SQL, QUERY_DATASET, EXECUTE_SQL_PREVIEW),
    chart_preview_tools=(GENERATE_EXPLORE_LINK, GENERATE_CHART, PREVIEW_CHART_DATA),
    chart_schema_tools=(GET_CHART_TYPE_SCHEMA,),
    chart_publish_tools=(GENERATE_CHART,),
    dashboard_publish_tools=(GENERATE_DASHBOARD, ADD_CHART_TO_EXISTING_DASHBOARD),
    list_databases_tools=(LIST_DATABASES,),
    execute_sql_tools=(EXECUTE_SQL,),
    create_virtual_dataset_tools=(CREATE_VIRTUAL_DATASET,),
)


def get_tool_profile(read_only: bool) -> ToolProfile:
    """Return the tool profile for this run.

    `read_only=True` disables the write path (chart/dashboard publishing) and
    makes preview_chart stop at an advisory chart plan; `read_only=False`
    (the default) runs the full report pipeline that persists objects.
    """
    return replace(
        _BASE_PROFILE,
        name="read_only" if read_only else "report",
        report_focus=not read_only,
    )


def build_list_datasets_input(keyword: str, page_size: int) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "page": 1,
        "page_size": page_size,
    }
    keyword = keyword.strip()
    if keyword:
        payload["search"] = keyword
    return payload


def build_list_databases_input(keyword: str, page_size: int = 20) -> dict[str, Any]:
    payload: dict[str, Any] = {"page": 1, "page_size": page_size}
    keyword = (keyword or "").strip()
    if keyword:
        payload["search"] = keyword
    return payload


def build_show_tables_sql(schema_name: str) -> str:
    return f"SHOW TABLES FROM {schema_name}"


def build_describe_table_sql(schema_name: str, table_name: str) -> str:
    return f"DESCRIBE {schema_name}.{table_name}"


def build_execute_sql_input(database_id: int, sql: str, limit: int | None = None, schema_name: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {"database_id": database_id, "sql": sql}
    # SHOW/DESCRIBE and other metadata statements reject a trailing LIMIT
    # (the MCP execute_sql tool auto-appends one when `limit` is present),
    # so limit must be omittable.
    if limit is not None:
        payload["limit"] = limit
    if schema_name:
        payload["schema"] = schema_name
    return payload


def build_distinct_values_sql(column: str, table: str, schema_name: str | None = None, limit: int = 200) -> str:
    """SELECT DISTINCT <col> ... to sample a column's real values via the
    real `execute_sql` tool (used by the filter-resolution step). The column
    and table are quoted with backticks (Doris/MySQL) to tolerate reserved
    words; callers must pass identifiers that already exist in the dataset."""
    qualified = f"{schema_name}.{table}" if schema_name else table
    return (
        f"SELECT DISTINCT `{column}` FROM {qualified} "
        f"WHERE `{column}` IS NOT NULL ORDER BY `{column}` LIMIT {limit}"
    )


def build_create_virtual_dataset_input(database_id: int, dataset_name: str, sql: str) -> dict[str, Any]:
    return {"database_id": database_id, "dataset_name": dataset_name, "sql": sql}


def build_get_dataset_input(selection: DatasetSelection) -> dict[str, Any]:
    if selection.dataset_id is not None:
        identifier: int | str = selection.dataset_id
    elif selection.dataset_uuid:
        identifier = selection.dataset_uuid
    else:
        raise ValueError("DatasetSelection must contain dataset_id or dataset_uuid")
    return {
        "identifier": identifier,
        "select_columns": [
            "id",
            "uuid",
            "table_name",
            "schema",
            "database_id",
            "database_name",
            "description",
            "main_dttm_col",
            "sql",
            "url",
            "columns",
            "metrics",
        ],
        "column_fields": [
            "column_name",
            "type",
            "is_dttm",
            "verbose_name",
            "groupby",
            "filterable",
            "description",
        ],
    }


def build_execute_sql_preview_input(
    plan: SqlPlan,
    selected_tool_name: str,
    dataset_detail: dict[str, Any],
    selection: DatasetSelection,
) -> dict[str, Any]:
    if selected_tool_name == EXECUTE_SQL:
        payload: dict[str, Any] = {
            "database_id": dataset_detail["database_id"],
            "sql": plan.sql,
            "limit": plan.limit,
        }
        if dataset_detail.get("schema"):
            payload["schema"] = dataset_detail["schema"]
        if dataset_detail.get("catalog"):
            payload["catalog"] = dataset_detail["catalog"]
        return payload
    if selected_tool_name == QUERY_DATASET:
        dataset_id = selection.dataset_id or selection.dataset_uuid
        if dataset_id is None:
            raise ValueError("DatasetSelection must contain dataset_id or dataset_uuid")
        payload = {
            "dataset_id": dataset_id,
            "columns": [dataset_detail.get("main_dttm_col")] if dataset_detail.get("main_dttm_col") else [],
            "metrics": ["count"],
            "row_limit": plan.limit,
        }
        return payload
    return {
        "sql": plan.sql,
        "limit": plan.limit,
    }


def build_preview_chart_data_input(selection: DatasetSelection, plan: ChartPlan) -> dict[str, Any]:
    dataset_id = selection.dataset_id or selection.dataset_uuid
    if dataset_id is None:
        raise ValueError("DatasetSelection must contain dataset_id or dataset_uuid")
    payload: dict[str, Any] = {
        "dataset_id": dataset_id,
        "metrics": [plan.metric],
        "columns": plan.group_by,
        "filters": [_to_query_filter(item) for item in plan.filters],
        "row_limit": 1000,
    }
    if plan.time_column:
        payload["time_column"] = plan.time_column
    if plan.time_range:
        payload["time_range"] = plan.time_range
    return payload


def build_local_report_chart_preview_input(selection: DatasetSelection, plan: ChartPlan) -> dict[str, Any]:
    dataset_id = selection.dataset_id or selection.dataset_uuid
    if dataset_id is None:
        raise ValueError("DatasetSelection must contain dataset_id or dataset_uuid")
    return {
        "dataset_id": dataset_id,
        "config": _build_xy_chart_config(plan),
    }


def build_local_report_chart_publish_input(selection: DatasetSelection, plan: ChartPlan) -> dict[str, Any]:
    payload = build_local_report_chart_preview_input(selection, plan)
    payload["save_chart"] = True
    if plan.title:
        payload["chart_name"] = plan.title
    return payload


def build_local_report_dashboard_input(plan: ChartPlan, chart_id: int | str | None) -> dict[str, Any]:
    payload: dict[str, Any] = {"dashboard_title": plan.dashboard_title}
    if chart_id is not None:
        payload["chart_ids"] = [int(chart_id)]
    return payload


def chart_schema_request(viz_type: str) -> dict[str, Any]:
    return {"chart_type": _chart_type_for_viz(viz_type)}


def _build_xy_chart_config(plan: ChartPlan) -> dict[str, Any]:
    metrics = plan.resolved_metrics()
    chart_type = _chart_type_for_viz(plan.viz_type)
    # Table charts have no x/y axes: Superset requires a single `columns` array
    # (dimension columns bare, metric columns carrying `aggregate`). Feeding the
    # xy-shaped `y`/`x`/`kind` here yields `missing_columns` and the chart fails.
    if chart_type == "table":
        columns: list[dict[str, Any]] = [{"name": dim} for dim in plan.group_by]
        columns += [_metric_config(item) for item in metrics]
        table_config: dict[str, Any] = {
            "chart_type": "table",
            "columns": columns,
            "row_limit": 10000,
        }
        if plan.filters:
            table_config["filters"] = [_to_chart_filter(item) for item in plan.filters]
        return table_config
    config: dict[str, Any] = {
        "chart_type": chart_type,
        "kind": _kind_for_viz(plan.viz_type),
        "y": [_metric_config(item) for item in metrics],
        "row_limit": 10000,
    }
    if plan.stacked:
        config["stacked"] = True
    # Decide the x-axis: prefer an explicit time column; otherwise the first
    # group_by. Only drop a group_by entry from the series list if it is the
    # one we actually consumed as the x-axis (previously this always sliced
    # off group_by[0] whenever a time_column existed, silently dropping the
    # real breakdown dimension like chk_modality).
    if plan.time_column:
        x_name = plan.time_column
        series_group_bys = list(plan.group_by)
    elif plan.group_by:
        x_name = plan.group_by[0]
        series_group_bys = plan.group_by[1:]
    else:
        x_name = None
        series_group_bys = []
    if x_name:
        config["x"] = {"name": x_name}
    if series_group_bys:
        config["group_by"] = [{"name": name} for name in series_group_bys]
    if plan.time_range:
        config["time_range"] = plan.time_range
    if plan.filters:
        config["filters"] = [_to_chart_filter(item) for item in plan.filters]
    return config


def _metric_config(metric: ChartMetric) -> dict[str, Any]:
    if metric.saved_metric:
        return {"name": metric.name, "saved_metric": True}
    payload: dict[str, Any] = {"name": metric.name, "aggregate": metric.aggregate}
    if metric.label:
        payload["label"] = metric.label
    return payload


def _chart_type_for_viz(viz_type: str) -> str:
    if viz_type in {"line", "bar", "area", "scatter"}:
        return "xy"
    if viz_type in {"pie", "table", "big_number", "pivot_table", "mixed_timeseries", "handlebars"}:
        return viz_type
    return "xy"


def _kind_for_viz(viz_type: str) -> str:
    if viz_type in {"line", "bar", "area", "scatter"}:
        return viz_type
    return "line"


def _to_query_filter(item: FilterSpec) -> dict[str, Any]:
    return {
        "col": item.field,
        "op": _query_filter_operator(item.operator),
        "val": item.value,
    }


def _to_chart_filter(item: FilterSpec) -> dict[str, Any]:
    return {
        "column": item.field,
        "op": _chart_filter_operator(item.operator),
        "value": item.value,
    }


def _query_filter_operator(operator: str) -> str:
    return {
        "=": "==",
        "in": "IN",
        ">=": ">=",
        "<=": "<=",
        "contains": "LIKE",
    }.get(operator, "==")


def _chart_filter_operator(operator: str) -> str:
    return {
        "=": "=",
        "in": "IN",
        ">=": ">=",
        "<=": "<=",
        "contains": "LIKE",
    }.get(operator, "=")
