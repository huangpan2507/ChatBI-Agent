from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class FilterSpec(BaseModel):
    field: str = Field(description="Dataset field name")
    operator: Literal["=", "in", "between", ">=", "<=", "contains"] = "="
    value: Any
    requires_validation: bool = True


class FilterResolution(BaseModel):
    """LLM classification of how a user-supplied filter value relates to the
    column's real distinct values. Drives value normalization / IN-expansion.

    - exact:       equals one real value (case/space differences) -> values=[that value]
    - synonym:     a one-to-one alias/near-form of one real value -> values=[that value]
    - subsumption: an umbrella category whose members are several real values
                   (e.g. "CT" covers "CT平扫"/"CT增强") -> values=[all members]
    - none:        no confident correspondence -> values=[]
    Every entry in `values` MUST be copied verbatim from the sampled real
    values (no rewriting/inventing).
    """

    match_type: Literal["exact", "synonym", "subsumption", "none"] = "none"
    values: list[str] = Field(default_factory=list)
    confidence: Literal["high", "low"] = "low"
    reason: str = ""


class UserIntent(BaseModel):
    original_request: str
    goal: str
    dataset_keyword: str
    # Whether this is a report / data-query / BI request at all. When false the
    # workflow declines early instead of forcing a nonsensical report plan onto
    # e.g. "帮我写封邮件".
    is_report_request: bool = True
    non_report_reason: str = ""
    mode: Literal["existing_dataset", "custom_sql"] = "existing_dataset"
    database_keyword: str = ""
    schema_name: str | None = None
    source_tables: list[str] = Field(default_factory=list)
    metrics: list[str] = Field(default_factory=list)
    dimensions: list[str] = Field(default_factory=list)
    filters: list[FilterSpec] = Field(default_factory=list)
    time_column: str | None = None
    time_range: str | None = None
    visualization: str = "line"
    publish_requested: bool = False


class DatabaseSummary(BaseModel):
    id: int | None = None
    name: str
    backend: str | None = None


class DatabaseSelection(BaseModel):
    database_id: int
    reason: str = ""


class TableSelection(BaseModel):
    tables: list[str] = Field(default_factory=list)
    reason: str = ""


class DatasetSummary(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: int | None = None
    uuid: str | None = None
    name: str
    table_name: str | None = None
    schema_name: str | None = Field(default=None, alias="schema", serialization_alias="schema")
    description: str | None = None


class DatasetSelection(BaseModel):
    dataset_id: int | None = None
    dataset_uuid: str | None = None
    reason: str
    # False when no candidate is both semantically relevant AND able to satisfy
    # the request's scope (e.g. a required time window). The workflow then
    # downgrades to building a fresh virtual dataset instead of forcing a pick.
    is_suitable: bool = True


class SqlPlan(BaseModel):
    sql: str
    title: str
    limit: int = 100
    reason: str


class VirtualDatasetPlan(BaseModel):
    """Plan for a custom-SQL virtual dataset over unregistered raw tables."""

    dataset_name: str
    sql: str
    reason: str = ""


class ChartMetric(BaseModel):
    """A single Y-axis metric. `name` is a column; `aggregate` the SQL function."""

    name: str
    aggregate: str = "SUM"
    label: str | None = None
    saved_metric: bool = False


class ChartPlan(BaseModel):
    title: str
    viz_type: str = "line"
    # Multi-metric support: keep `metric` for backward-compat, add `metrics`.
    metric: str = ""
    metrics: list[ChartMetric] = Field(default_factory=list)
    group_by: list[str] = Field(default_factory=list)
    filters: list[FilterSpec] = Field(default_factory=list)
    time_column: str | None = None
    time_range: str | None = None
    stacked: bool = False
    dashboard_title: str = "ChatBI Demo Dashboard"

    def resolved_metrics(self) -> list[ChartMetric]:
        """Return metrics list, falling back to the legacy single `metric`."""
        if self.metrics:
            return self.metrics
        if self.metric:
            return [_metric_from_string(self.metric)]
        return []


def _metric_from_string(metric: str) -> ChartMetric:
    normalized = metric.strip()
    if normalized == "count":
        return ChartMetric(name="count", saved_metric=True, label="count")
    upper = normalized.upper()
    for aggregate in ("SUM", "COUNT_DISTINCT", "COUNT", "AVG", "MIN", "MAX", "STDDEV", "VAR", "MEDIAN", "PERCENTILE"):
        prefix = f"{aggregate}("
        if upper.startswith(prefix) and normalized.endswith(")"):
            column_name = normalized[len(prefix) : -1].strip()
            return ChartMetric(name=column_name, aggregate=aggregate, label=normalized)
    return ChartMetric(name=normalized, aggregate="SUM", label=normalized)


class PublishArtifacts(BaseModel):
    explore_url: str | None = None
    dashboard_id: int | str | None = None
    dashboard_url: str | None = None
    chart_id: int | str | None = None
    chart_url: str | None = None


class ToolTrace(BaseModel):
    tool_name: str
    payload: dict[str, Any]
    response_excerpt: str


class DemoAgentResult(BaseModel):
    flow_mode: str
    route: Literal["knowledge", "query", "reasoning", "report", "explore"] | None = None
    steps: list[dict[str, Any]] = Field(default_factory=list)
    # Machine-readable status for --json consumers. final_message stays the
    # human-facing (friendly, Chinese) text.
    outcome: str = "success"  # success | no_data | not_a_report | error
    dataset: DatasetSummary | None = None
    sql_plan: SqlPlan | None = None
    sql_preview: dict[str, Any] = Field(default_factory=dict)
    chart_plan: ChartPlan | None = None
    chart_preview: dict[str, Any] = Field(default_factory=dict)
    publish_result: PublishArtifacts | None = None
    tool_traces: list[ToolTrace] = Field(default_factory=list)
    final_message: str
