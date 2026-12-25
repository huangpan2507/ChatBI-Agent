from __future__ import annotations

import json
import re
import time
from typing import Any, TypeVar, TypedDict

from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from .config import DemoAgentConfig
from .imaging_routes import ImagingRun, Request, classify, ontology
from .imaging_model import ImagingPlanner
from .mcp_adapter import SupersetMcpAdapter
from .models import (
    ChartPlan,
    DatabaseSelection,
    DatabaseSummary,
    DatasetSelection,
    DatasetSummary,
    DemoAgentResult,
    FilterResolution,
    FilterSpec,
    PublishArtifacts,
    SqlPlan,
    TableSelection,
    ToolTrace,
    UserIntent,
    VirtualDatasetPlan,
)
from .tool_contract import (
    build_create_virtual_dataset_input,
    build_describe_table_sql,
    build_distinct_values_sql,
    build_execute_sql_input,
    build_execute_sql_preview_input,
    build_get_dataset_input,
    build_list_databases_input,
    build_local_report_chart_preview_input,
    build_local_report_chart_publish_input,
    build_local_report_dashboard_input,
    build_list_datasets_input,
    build_preview_chart_data_input,
    build_show_tables_sql,
    chart_schema_request,
    get_tool_profile,
)


class WorkflowState(TypedDict, total=False):
    user_request: str
    explore: bool
    evidence_view: str | None
    imaging_request: Request
    planner: ImagingPlanner
    route: str
    steps: list[dict[str, Any]]
    adapter: SupersetMcpAdapter
    tool_profile: str
    intent: UserIntent
    dataset_candidates: list[DatasetSummary]
    selection: DatasetSelection
    dataset_detail: dict[str, Any]
    database_id: int
    schema_tables: list[str]
    table_schemas: dict[str, Any]
    virtual_dataset_plan: VirtualDatasetPlan
    sql_fix_attempts: list[str]
    resolved_filters: list[FilterSpec]
    filter_clarifications: list[dict[str, Any]]
    sql_plan: SqlPlan
    sql_preview: dict[str, Any]
    chart_plan: ChartPlan
    chart_preview: dict[str, Any]
    publish_result: PublishArtifacts | None
    tool_traces: list[ToolTrace]
    final_message: str
    stop_reason: str | None
    outcome: str
    scalar_value: Any


ModelT = TypeVar("ModelT", bound=BaseModel)


class DemoAgentWorkflow:
    def __init__(self, config: DemoAgentConfig) -> None:
        self._config = config
        self._tool_profile = get_tool_profile(config.read_only)
        self._llm = ChatOpenAI(
            model=config.openai_model,
            api_key=config.openai_api_key,
            base_url=config.openai_base_url,
            reasoning_effort=config.openai_reasoning_effort,
            use_responses_api=config.openai_use_responses_api,
            store=config.openai_store,
            temperature=0,
        ) if config.openai_api_key else None

    async def run(self, user_request: str, *, explore: bool = False, evidence_view: str | None = None) -> DemoAgentResult:
        graph = self._build_graph().compile()
        state = await graph.ainvoke(
            {
                "user_request": user_request,
                "explore": explore,
                "evidence_view": evidence_view,
                "tool_profile": self._tool_profile.name,
                "tool_traces": [],
            }
        )
        return DemoAgentResult(
            flow_mode=self._tool_profile.name,
            route=state.get("route"),
            steps=state.get("steps", []),
            dataset=self._result_dataset(state),
            sql_plan=state.get("sql_plan"),
            sql_preview=state.get("sql_preview", {}),
            chart_plan=state.get("chart_plan"),
            chart_preview=state.get("chart_preview", {}),
            publish_result=state.get("publish_result"),
            tool_traces=state.get("tool_traces", []),
            final_message=state["final_message"],
            outcome=state.get("outcome", "success"),
        )

    def _build_graph(self) -> StateGraph:
        graph = StateGraph(WorkflowState)
        graph.add_node("route_request", self._route_request)
        routes = ("knowledge", "query", "reasoning", "report")
        for route in routes:
            graph.add_node(route, self._imaging_task)
            graph.add_edge(route, END)
        graph.add_node("parse_request", self._parse_request)
        graph.add_node("discover_datasets", self._discover_datasets)
        graph.add_node("choose_dataset", self._choose_dataset)
        # Reuse path only: resolve user filter values against the dataset's real
        # DISTINCT values before generating SQL.
        graph.add_node("resolve_filters", self._resolve_filters)
        graph.add_node("preview_sql", self._preview_sql)
        # Custom-SQL branch (unregistered raw tables).
        graph.add_node("build_virtual_dataset", self._build_virtual_dataset)
        graph.add_node("preview_chart", self._preview_chart)
        graph.add_node("publish_assets", self._publish_assets)
        graph.add_node("finalize", self._finalize)

        graph.add_edge(START, "route_request")
        graph.add_conditional_edges("route_request", self._after_routing,
                                    {key: key for key in (*routes, "parse_request", END)})
        # Route by mode: custom_sql skips dataset discovery and builds a virtual dataset.
        graph.add_conditional_edges(
            "parse_request",
            self._route_after_parse,
            {
                "build_virtual_dataset": "build_virtual_dataset",
                "discover_datasets": "discover_datasets",
                "finalize": "finalize",
            },
        )
        graph.add_edge("discover_datasets", "choose_dataset")
        # choose_dataset either reuses a suitable registered dataset (straight to
        # SQL preview), or (when none fits / none exist) downgrades to building a
        # fresh virtual dataset.
        graph.add_conditional_edges(
            "choose_dataset",
            self._route_after_choose,
            {"resolve_filters": "resolve_filters", "build_virtual_dataset": "build_virtual_dataset"},
        )
        # resolve_filters may stop early (needs_clarification) to ask the user to
        # pick among real values; otherwise it proceeds to SQL preview.
        graph.add_conditional_edges(
            "resolve_filters",
            self._route_after_resolve_filters,
            {"preview_sql": "preview_sql", "finalize": "finalize"},
        )
        # preview_sql may detect a zero-row result (no_data) and route to
        # finalize for a friendly explanation instead of charting empty data.
        graph.add_conditional_edges(
            "preview_sql",
            self._route_after_preview_sql,
            {"preview_chart": "preview_chart", "finalize": "finalize"},
        )
        # Virtual dataset path: after building, jump straight to chart preview.
        graph.add_conditional_edges(
            "build_virtual_dataset",
            self._route_after_virtual_dataset,
            {"preview_chart": "preview_chart", "finalize": "finalize"},
        )
        graph.add_conditional_edges("preview_chart", self._route_after_preview, {"publish_assets": "publish_assets", "finalize": "finalize"})
        graph.add_edge("publish_assets", "finalize")
        graph.add_edge("finalize", END)
        return graph

    async def _route_request(self, state: WorkflowState) -> WorkflowState:
        if state.get("evidence_view"):
            from data_agent.evidence import answer
            return answer(state["user_request"], self._config.data_agent_release, state["evidence_view"])
        if state.get("explore"):
            from .imaging_explore import explore
            return await explore(state["user_request"], self._config, self._invoke_json_model)
        if self._config.data_agent_database:
            from data_agent.live import run
            return await run(state["user_request"], self._config, self._invoke_json_model)
        if self._llm is not None and self._config.imaging_database_id is not None:
            planner = ImagingPlanner(ontology(), self._invoke_json_model)
            try:
                intent = await planner.intent(state["user_request"])
            except ValueError as exc:
                return {"outcome": "error", "steps": planner.steps, "final_message": str(exc)}
            if intent.route != "generic":
                request = Request(intent.route, tuple(intent.metrics), intent.hospital, intent.dashboard,
                                  intent.chart, intent.clarify)
                return {"imaging_request": request, "planner": planner, "steps": planner.steps}
            if not self._config.superset_mcp_url:
                return {"outcome": "error", "steps": planner.steps, "final_message": "请配置 SUPERSET_MCP_URL。"}
            return {"adapter": await SupersetMcpAdapter.create(self._config), "steps": planner.steps}
        request = classify(state["user_request"])
        if request is not None:
            return {"imaging_request": request}
        if self._llm is None or not self._config.superset_mcp_url:
            return {"outcome": "needs_clarification",
                    "final_message": "此问题超出已配置的医保口径。通用 BI 查询需要 OPENAI_API_KEY 和 SUPERSET_MCP_URL。"}
        return {"adapter": await SupersetMcpAdapter.create(self._config)}

    def _after_routing(self, state: WorkflowState) -> str:
        if "final_message" in state:
            return END
        request = state.get("imaging_request")
        return request.route if request else "parse_request"

    async def _imaging_task(self, state: WorkflowState) -> WorkflowState:
        task = ImagingRun(self._config, state["imaging_request"], state["user_request"], state.get("planner"))
        return await task.run()

    def _route_after_parse(self, state: WorkflowState) -> str:
        if state.get("stop_reason"):
            return "finalize"  # not_a_report early-exit
        if state["intent"].mode == "custom_sql":
            return "build_virtual_dataset"
        return "discover_datasets"

    def _route_after_virtual_dataset(self, state: WorkflowState) -> str:
        if state.get("stop_reason"):
            return "finalize"
        return "preview_chart"

    def _route_after_preview_sql(self, state: WorkflowState) -> str:
        if state.get("stop_reason"):
            return "finalize"  # no_data: friendly empty-result message
        return "preview_chart"

    async def _parse_request(self, state: WorkflowState) -> WorkflowState:
        prompt = f"""
你是一个 ChatBI demo agent。请把用户需求解析成结构化意图。

要求：
- is_report_request 判定（最先做）：
  - 先判断该请求是否属于"报表 / 数据查询 / BI 出图"范畴（统计、汇总、趋势、对比、看板等）。
  - 若明显不是（如写邮件、写代码、翻译、闲聊、通用问答、常识解释等）→ is_report_request=false，
    并用一句中文在 non_report_reason 里点明它其实是什么类型的请求（如"这是一个写作请求"）。
  - 若是 → is_report_request=true，non_report_reason 留空，照常解析下面其余字段。
- mode 判定：
  - 如果用户明确指定了数据库(如"连上 PRD 数据库")、或要查的是原始表/需要 JOIN/需要自定义 SQL，设为 "custom_sql"
  - 如果只是模糊地基于已有数据集出报表，设为 "existing_dataset"
- database_keyword：custom_sql 模式下，从用户话里提取数据库名关键词(如 "PRD"、"QA")，用于 list_databases 搜索
- schema_name：如果用户话里能推断出 schema(如医保影像数仓常用 "dwd")就填，否则留空
- source_tables：如果用户点名了表就填，否则留空(后续由探查步骤发现)
- metrics：把用户要的度量拆成列表(如 ["检查单数量","报告单数量"])
- dimensions：分组维度(如 ["检查模态"])
- dataset_keyword 尽量短，用于 existing_dataset 模式的 list_datasets
- filters 只保留用户明确说出的过滤条件
- publish_requested 只有在用户明确要求创建 dashboard/chart 时才为 true
- original_request 保留原文
- 你在做报表类需求解析，不要把任务理解成通用问答

用户原文：
{state["user_request"]}
""".strip()
        intent = await self._invoke_json_model(UserIntent, prompt)
        if not intent.is_report_request:
            # Out-of-scope request (email/code/chit-chat). Stop early and let
            # finalize turn it into a friendly Chinese decline.
            return {"intent": intent, "stop_reason": "not_a_report"}
        return {"intent": intent}

    async def _build_virtual_dataset(self, state: WorkflowState) -> WorkflowState:
        """Custom-SQL path: discover DB, explore raw tables, author SQL with a
        fix-loop, then register a virtual dataset the chart steps can use."""
        adapter = state["adapter"]
        intent = state["intent"]
        traces = list(state.get("tool_traces", []))

        # --- 1. list_databases + choose the target DB -----------------------
        db_payload = build_list_databases_input(intent.database_keyword, page_size=20)
        db_response, db_trace = await adapter.invoke_first_available(
            self._tool_profile.list_databases_tools, db_payload
        )
        traces.append(db_trace)
        databases = [
            DatabaseSummary(id=item.get("id"), name=item.get("database_name") or item.get("name") or "", backend=item.get("backend"))
            for item in db_response.get("databases", [])
        ]
        if not databases:
            return {"tool_traces": traces, "stop_reason": "no_databases"}

        if len(databases) == 1:
            db_selection = DatabaseSelection(database_id=databases[0].id, reason="Only one database")
        else:
            # database_keyword may be empty when we arrive here via the
            # existing_dataset downgrade (user never named a DB). Feed the full
            # request semantics so the LLM can infer the right DB from meaning
            # (e.g. a production 医保影像检查 report -> the PRD Doris库), not
            # just a keyword.
            keyword_hint = intent.database_keyword or "（用户未点名数据库，请根据下面的需求语义推断最合适的库）"
            prompt = f"""
从候选数据库里选出最符合用户意图的一个。用户想连的库关键词："{keyword_hint}"。

用户完整需求（据此按语义推断该连哪个库）：
{self._to_pretty_json(intent.model_dump())}

候选数据库（含名称/后端类型）：
{self._to_pretty_json([d.model_dump() for d in databases])}

判断提示：库名常含环境标识（如 PRD=生产、QA=测试）；报表类需求默认优先生产库，除非用户明确要测试库。
""".strip()
            db_selection = await self._invoke_json_model(DatabaseSelection, prompt)
        database_id = db_selection.database_id

        # --- 2. explore schema: SHOW TABLES + DESCRIBE candidate tables ------
        schema_name = intent.schema_name or "dwd"
        tables_sql = build_show_tables_sql(schema_name)
        tables_resp, tables_trace = await adapter.invoke_first_available(
            self._tool_profile.execute_sql_tools,
            build_execute_sql_input(database_id, tables_sql),
        )
        traces.append(tables_trace)
        table_names = self._extract_scalar_column(tables_resp)

        # Let the LLM pick which raw tables matter (or honor explicit ones).
        if intent.source_tables:
            chosen_tables = intent.source_tables
        else:
            prompt = f"""
用户需求：{self._to_pretty_json(intent.model_dump())}

schema "{schema_name}" 下的表清单：
{self._to_pretty_json(table_names)}

请选出实现该需求最少必要的表(通常 1-2 张，检查单主表 + 报告单表)。
""".strip()
            table_selection = await self._invoke_json_model(TableSelection, prompt)
            chosen_tables = table_selection.tables or table_names[:2]

        # DESCRIBE each chosen table so the SQL author sees real columns/types.
        table_schemas: dict[str, Any] = {}
        for table in chosen_tables:
            # The LLM may return a table name already prefixed with the schema
            # (e.g. "dwd.dwd_dp_study_info"); build_describe_table_sql prepends
            # the schema again, yielding "DESCRIBE dwd.dwd.xxx" -> "Unknown
            # catalog 'dwd'". Strip any existing prefix to the bare table name.
            bare = str(table).rsplit(".", 1)[-1]
            desc_resp, desc_trace = await adapter.invoke_first_available(
                self._tool_profile.execute_sql_tools,
                build_execute_sql_input(database_id, build_describe_table_sql(schema_name, bare)),
            )
            traces.append(desc_trace)
            table_schemas[bare] = desc_resp.get("rows", desc_resp)

        # --- 3. author SQL, run it, and fix on failure (the key new loop) ----
        vds_plan, sql_preview, fix_traces, stop, fix_clarifications = await self._author_sql_with_fixloop(
            adapter, database_id, schema_name, intent, table_schemas
        )
        traces.extend(fix_traces)
        if stop:
            out: WorkflowState = {"tool_traces": traces, "stop_reason": stop, "sql_preview": sql_preview}
            if fix_clarifications:
                out["filter_clarifications"] = fix_clarifications
            return out

        # A read-only preview must not register a virtual dataset.
        if self._config.read_only:
            return {
                "sql_plan": SqlPlan(sql=vds_plan.sql, title=vds_plan.dataset_name,
                                    limit=self._config.preview_limit, reason=vds_plan.reason),
                "sql_preview": sql_preview, "tool_traces": traces,
                "dataset_detail": {"table_name": vds_plan.dataset_name,
                                   "columns": sql_preview.get("columns", [])},
            }

        # --- 4. create the virtual dataset ----------------------------------
        # Append a short unique suffix so re-runs don't collide on dataset name.
        unique_name = f"{vds_plan.dataset_name}_{int(time.time()) % 100000}"
        vds_resp, vds_trace = await adapter.invoke_first_available(
            self._tool_profile.create_virtual_dataset_tools,
            build_create_virtual_dataset_input(database_id, unique_name, vds_plan.sql),
        )
        traces.append(vds_trace)
        dataset_id = vds_resp.get("id") or vds_resp.get("dataset_id")
        if dataset_id is None:
            return {"tool_traces": traces, "stop_reason": "virtual_dataset_failed", "sql_preview": vds_resp}
        vds_plan.dataset_name = unique_name

        selection = DatasetSelection(dataset_id=dataset_id, reason="Created virtual dataset from custom SQL")
        dataset_detail = {
            "id": dataset_id,
            "database_id": database_id,
            "schema": schema_name,
            "table_name": vds_plan.dataset_name,
            "columns": vds_resp.get("columns", []),
            "sql": vds_plan.sql,
        }
        return {
            "selection": selection,
            "dataset_detail": dataset_detail,
            "sql_plan": SqlPlan(sql=vds_plan.sql, title=vds_plan.dataset_name, limit=self._config.preview_limit, reason=vds_plan.reason),
            "sql_preview": sql_preview,
            "tool_traces": traces,
        }

    async def _author_sql_with_fixloop(
        self,
        adapter: SupersetMcpAdapter,
        database_id: int,
        schema_name: str,
        intent: UserIntent,
        table_schemas: dict[str, Any],
    ) -> tuple[VirtualDatasetPlan | None, dict[str, Any], list[ToolTrace], str | None, list[dict[str, Any]]]:
        """Author SQL, execute it, and on failure/empty feed the error back to
        the LLM to rewrite — up to N attempts.

        On empty result the loop now diagnoses whether any equality filter
        value is a false-negative (user wrote '核磁' but data has 'MR').
        It samples DISTINCT values for each categorical equality filter,
        classifies the mismatch (synonym / subsumption / none), and either:
          - rewrites with corrected values (consuming one attempt), or
          - collects clarifications and stops (stop="needs_clarification"), or
          - confirms data is truly absent (stop="no_data").

        Returns a 5th element: filter_clarifications (non-empty only when
        stop == "needs_clarification")."""
        traces: list[ToolTrace] = []
        last_error = ""
        last_sql = ""
        aligned_fields: set[str] = set()           # fields already value-aligned
        distinct_cache: dict[tuple[str, str], list[str]] = {}  # (table, col) -> values
        no_clarifications: list[dict[str, Any]] = []

        for attempt in range(self._config.sql_fix_max_attempts):
            prompt = f"""
你要为 Superset 生成一段只读 SQL，用于建虚拟数据集(会被 SUM 聚合出图)。

用户意图：
{self._to_pretty_json(intent.model_dump())}

schema：{schema_name}
可用表结构(列名/类型)：
{self._to_pretty_json(table_schemas)}

产出要求：
- dataset_name：简短中文名
- sql：只读 SELECT。列必须真实存在于上面表结构里。
- 【硬性约束1·列名】所有输出列别名必须是纯 ASCII 的 snake_case 英文名，禁止中文/空格/特殊字符。
  Superset 的图表 ColumnRef 只接受 ^[a-zA-Z0-9_] 开头的列名，中文别名会导致建图报 validation_system_error。
  推荐固定用这几个别名：stat_date(日期)、chk_modality(模态)、study_cnt(检查单量)、report_cnt(报告单量)。
- 【硬性约束2·日期列必须是格式化字符串】凡是要当 X 轴/时间维度的日期列，
  必须用 DATE_FORMAT(<日期表达式>, '%Y-%m-%d') 输出成 ISO 字符串，例如：
    DATE_FORMAT(s.business_date, '%Y-%m-%d') AS stat_date
  绝对不要输出真正的 DATE/DATETIME 类型列作为 X 轴。原因：Superset 若识别到 temporal 列，
  会套用 smart_date 自适应格式，导致坐标轴出现 "Fri 10"、"Jul 12" 这种时对时错的混乱标签；
  而 ISO 字符串会被原样、稳定地渲染为 2026-07-09，且字典序==时间序，排序依然正确。
  注意：WHERE 里的日期比较仍用原始日期表达式(如 STR_TO_DATE / business_date)，
  只在 SELECT 的输出列和对应 GROUP BY 上用 DATE_FORMAT。
- 关键约束(基于医保影像数仓经验，请务必遵守)：
  * 若要按"检查模态"分组，模态列在检查单主表里通常叫 chk_modality
  * 报告单表里的模态列可能是空的或拼写不同，若报告表模态不可靠，请 JOIN 检查单表按 link_id 取 chk_modality
  * 时间列若名字像 rpt_dt 但值异常，请优先用 business_date 这类稳定列
  * 近七天：用 DATE_SUB(CURDATE(), INTERVAL 6 DAY)
  * 输出列规整为：stat_date(DATE_FORMAT 字符串), chk_modality, study_cnt, report_cnt
- reason：简述口径选择
{f'上一次 SQL 执行失败或结果异常，请修正。上次 SQL：{last_sql}；错误/现象：{last_error}' if last_error else ''}
""".strip()
            plan = await self._invoke_json_model(VirtualDatasetPlan, prompt)
            last_sql = plan.sql
            resp, trace = await adapter.invoke_first_available(
                self._tool_profile.execute_sql_tools,
                build_execute_sql_input(database_id, plan.sql, limit=self._config.preview_limit, schema_name=schema_name),
            )
            traces.append(trace)
            status, reason = self._classify_sql_result(resp)
            if status == "ok":
                fmt_ok, fmt_reason = self._date_column_is_formatted(plan.sql)
                if fmt_ok:
                    return plan, resp, traces, None, no_clarifications
                last_error = fmt_reason
                continue
            if status == "empty":
                # --- reactive false-negative diagnosis ---
                # Before giving up, sample each equality filter's column to
                # check whether any value is missing from the real data.
                # A missing value indicates a user spelling mismatch (false
                # negative), not genuinely absent data — and is fixable.
                culprits: list[tuple[FilterSpec, str, str, FilterResolution]] = []
                clarifications: list[dict[str, Any]] = []
                eq_filters = [
                    s for s in intent.filters
                    if s.operator in {"=", "in"} and s.field not in aligned_fields
                ]
                for spec in eq_filters:
                    resolved = await self._resolve_filter_column_in_schema(
                        spec.field, table_schemas
                    )
                    if resolved is None:
                        continue
                    col_name, tbl_name, col_type = resolved
                    if self._is_date_column_type(col_type):
                        continue  # time-window → genuine empty, not a spelling issue
                    cache_key = (tbl_name, col_name)
                    if cache_key not in distinct_cache:
                        vals, dt = await self._sample_distinct_values(
                            adapter, database_id, schema_name, tbl_name, col_name
                        )
                        if dt:
                            traces.append(dt)
                        distinct_cache[cache_key] = vals
                    distinct_vals = distinct_cache[cache_key]
                    if not distinct_vals:
                        continue  # can't sample → treat as non-culprit, fail-open
                    requested = [str(v) for v in (spec.value if isinstance(spec.value, list) else [spec.value])]
                    if all(r in distinct_vals for r in requested):
                        continue  # value exists in real data → not this filter's fault
                    resolution = await self._classify_filter_value(spec, distinct_vals)
                    if resolution.match_type in {"exact", "synonym", "subsumption"} and resolution.values:
                        culprits.append((spec, col_name, tbl_name, resolution))
                    else:
                        clarifications.append({
                            "field": spec.field,
                            "requested": spec.value,
                            "candidates": distinct_vals[:20],
                        })
                if culprits:
                    # Mark fields as aligned so we won't re-diagnose on the next
                    # attempt (monotonic: once a field's value is fixed it won't
                    # be flagged again, preventing infinite re-alignment loops).
                    for spec, _, _, _ in culprits:
                        aligned_fields.add(spec.field)
                    hints: list[str] = []
                    for spec, col_name, _, res in culprits:
                        if res.match_type in {"exact", "synonym"}:
                            hints.append(
                                f"过滤列 '{col_name}'：你写的 '{spec.value}' "
                                f"在数据里找不到——应改为真实值 '{res.values[0]}'"
                            )
                        else:
                            hints.append(
                                f"过滤列 '{col_name}'：你写的 '{spec.value}' "
                                f"是一个类别，应展开为 IN {res.values}"
                            )
                    last_error = (
                        "SQL 跑出 0 行。经采样，以下过滤列的值与数据库真实值不符，请用真实值重写：\n"
                        + "\n".join(hints)
                    )
                    continue  # consume one attempt; prompt now carries the real-value hint
                if clarifications:
                    # Values not found and can't be mapped → ask the user to pick
                    return None, resp, traces, "needs_clarification", clarifications
                # No fixable culprit and no clarification needed → truly no data
                return None, resp, traces, "no_data", no_clarifications
            last_error = reason  # status == "error" → SQL is broken, rewrite

        return None, {"error": last_error, "last_sql": last_sql}, traces, "sql_fix_exhausted", no_clarifications

    @staticmethod
    def _extract_chart_ref(resp: dict[str, Any]) -> tuple[int | str | None, str | None]:
        """generate_chart nests the created chart under `chart`; fall back to
        top-level keys for other tool variants."""
        chart = resp.get("chart") if isinstance(resp.get("chart"), dict) else None
        if chart:
            return chart.get("id") or chart.get("chart_id"), chart.get("url") or chart.get("chart_url")
        chart_id = resp.get("id") or resp.get("chart_id")
        chart_url = resp.get("url") or resp.get("chart_url") or resp.get("explore_url")
        return chart_id, chart_url

    # Aliases we treat as "this is the time/x-axis column and must render as a
    # stable ISO string". Kept narrow on purpose so genuine numeric/text
    # columns are never forced through DATE_FORMAT.
    _DATE_ALIAS_RE = re.compile(r"\bAS\s+(stat_date|biz_date|business_date|dt|day|date)\b", re.IGNORECASE)

    @classmethod
    def _date_column_is_formatted(cls, sql: str) -> tuple[bool, str]:
        """Ensure any date-like output column is produced via DATE_FORMAT(...) so
        Superset renders it as a verbatim ISO string instead of a temporal axis.

        Deterministic and server-independent: inspects the authored SQL. Returns
        (ok, reason_for_rewrite)."""
        match = cls._DATE_ALIAS_RE.search(sql or "")
        if not match:
            # No recognised date alias -> nothing to enforce.
            return True, ""
        alias = match.group(1)
        # Walk backwards from the match position to find the start of the
        # current select-item expression.  We must track parenthesis depth so
        # that commas *inside* function arguments (e.g. the comma inside
        # DATE_FORMAT(expr, '%Y-%m-%d')) don't break the scan.
        before = sql[: match.start()]
        depth = 0
        item_start = 0
        for i in range(len(before) - 1, -1, -1):
            c = before[i]
            if c == ")":
                depth += 1
            elif c == "(":
                depth -= 1
            elif c == "," and depth == 0:
                item_start = i + 1
                break
        last_item = before[item_start:]
        if "DATE_FORMAT" in last_item.upper():
            return True, ""
        return (
            False,
            (
                f"日期输出列 '{alias}' 未用 DATE_FORMAT 格式化。请把它改写成 "
                f"DATE_FORMAT(<日期表达式>, '%Y-%m-%d') AS {alias}，"
                "否则 Superset 会当作 temporal 列套用 smart_date 导致坐标轴日期格式错乱。"
                "WHERE 里的日期比较保持原样，只格式化 SELECT 输出列与对应 GROUP BY。"
            ),
        )

    @staticmethod
    def _chart_columns_non_ascii(plan: ChartPlan) -> bool:
        """True if any chart column ref (metric name / group_by / time_column)
        contains a non-ASCII character. Such refs violate Superset's ColumnRef
        ASCII regex and aren't real dataset columns -> generate_chart fails."""
        refs: list[str] = list(plan.group_by)
        if plan.time_column:
            refs.append(plan.time_column)
        for metric in plan.resolved_metrics():
            if not metric.saved_metric and metric.name:
                refs.append(metric.name)
        return any(not ref.isascii() for ref in refs if ref)

    @staticmethod
    def _dataset_real_columns(dataset_detail: dict[str, Any]) -> list[str]:
        """Extract real column names from a dataset detail payload. Handles the
        common shapes: a list of dicts with `column_name`/`name`, or a list of
        plain strings."""
        columns = dataset_detail.get("columns") or []
        names: list[str] = []
        for col in columns:
            if isinstance(col, dict):
                name = col.get("column_name") or col.get("name")
                if name:
                    names.append(str(name))
            elif col:
                names.append(str(col))
        return names

    @staticmethod
    def _classify_sql_result(resp: dict[str, Any]) -> tuple[str, str]:
        """Three-state classifier for an execute_sql response:
          - "ok":    query succeeded and returned rows
          - "empty": query succeeded but returned zero rows (the data simply
                     does not exist for the requested conditions — NOT an error,
                     and must not trigger the SQL fix-loop)
          - "error": execution failed (bad SQL / missing column / etc.) — this
                     is the only case the fix-loop should try to rewrite
        Returns (status, reason)."""
        if resp.get("success") is False or resp.get("error"):
            return "error", str(resp.get("error") or "execution failed")
        rows = resp.get("rows")
        if rows is None:
            # Some tools nest rows under statements[].data.rows; accept if present.
            if resp.get("row_count"):
                return "ok", ""
            return "error", "no rows field in response"
        if isinstance(rows, list) and len(rows) == 0:
            return "empty", "query returned zero rows"
        return "ok", ""

    @staticmethod
    def _sql_preview_rows(resp: dict[str, Any]) -> list[Any]:
        """Extract result rows from a preview response, tolerating both the
        top-level `rows` shape and the nested statements[].data.rows shape."""
        rows = resp.get("rows")
        if isinstance(rows, list):
            return rows
        statements = resp.get("statements")
        if isinstance(statements, list) and statements:
            data = statements[-1].get("data") if isinstance(statements[-1], dict) else None
            if isinstance(data, dict) and isinstance(data.get("rows"), list):
                return data["rows"]
        return []

    def _extract_scalar_answer(self, state: WorkflowState) -> tuple[bool, Any]:
        """A single-row, single-value, no-dimension result is a scalar question
        ("2009年检查单数量?") — answer it directly instead of charting a lone
        number. Returns (is_scalar, value)."""
        intent = state.get("intent")
        if intent is not None and intent.dimensions:
            return False, None
        rows = self._sql_preview_rows(state.get("sql_preview", {}))
        if len(rows) != 1:
            return False, None
        row = rows[0]
        if not isinstance(row, dict) or len(row) != 1:
            return False, None
        return True, next(iter(row.values()))

    @staticmethod
    def _is_empty_scalar(value: Any) -> bool:
        return value is None or str(value).strip() in {"", "0", "0.0"}

    @staticmethod
    def _extract_scalar_column(resp: dict[str, Any]) -> list[str]:
        rows = resp.get("rows") or []
        values: list[str] = []
        for row in rows:
            if isinstance(row, dict) and row:
                values.append(str(next(iter(row.values()))))
            else:
                values.append(str(row))
        return values

    @staticmethod
    def _is_date_column_type(col_type: str) -> bool:
        """A column whose SQL type is date/time-like. Used to skip DISTINCT
        sampling in the custom_sql empty-diagnosis: 'does this value exist' is
        meaningless for a date column, and an empty time window is genuinely
        'no data', never a spelling mismatch."""
        t = (col_type or "").lower()
        return any(k in t for k in ("date", "time", "timestamp"))

    async def _resolve_filter_column_in_schema(
        self, field: str, table_schemas: dict[str, Any]
    ) -> tuple[str, str, str] | None:
        """Map a user filter field ('模态') onto a real column across the
        custom_sql JOIN tables. Returns (column_name, table_name, column_type)
        or None. Deterministic (case-insensitive column-name hit) first, LLM
        fallback second. DESCRIBE rows have no verbose_name, so NL fields like
        '模态' usually resolve via the LLM."""
        columns: list[dict[str, str]] = []
        for tbl, rows in table_schemas.items():
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                name = row.get("Field") or row.get("column_name") or row.get("name")
                if name:
                    typ = row.get("Type") or row.get("type") or ""
                    columns.append({"table": str(tbl), "name": str(name), "type": str(typ)})
        if not columns:
            return None
        low = field.strip().lower()
        for c in columns:
            if c["name"].lower() == low:
                return c["name"], c["table"], c["type"]
        prompt = f"""
把用户口中的字段名对应到 SQL 所查表的**真实列名**。

用户说的字段：{field}

各表真实列（table=表名，name=列名，type=类型）：
{self._to_pretty_json(columns)}

只输出 JSON：{{"table": "<表名>", "column": "<列名>"}}。
若确实没有对应的列，输出 {{"table": "", "column": ""}}。table/column 必须原样取自上面。
""".strip()
        try:
            raw = await self._llm.ainvoke(prompt)
            payload = self._extract_json_payload(self._message_text(raw.content))
            if isinstance(payload, dict):
                col, tbl = str(payload.get("column", "")).strip(), str(payload.get("table", "")).strip()
                for c in columns:
                    if c["name"] == col and c["table"] == tbl:
                        return c["name"], c["table"], c["type"]
        except Exception:
            pass
        return None

    async def _discover_datasets(self, state: WorkflowState) -> WorkflowState:
        # Pull the full registered-dataset list without a literal `search`
        # filter. The old approach fed dataset_keyword ("检查信息") into
        # list_datasets' substring search, which reliably missed (English table
        # names / differently-worded virtual tables) and then fell back to
        # "grab the most recent 10" — a lottery that, because list_datasets
        # sorts by changed_on desc, structurally pushed the stable physical
        # dataset (dwd_dp_study_info) out of the candidates whenever recent
        # leftover virtual tables existed. Instead pull a large page and let the
        # downstream LLM do *semantic* matching in _choose_dataset.
        payload = build_list_datasets_input("", page_size=100)
        response, trace = await state["adapter"].invoke_first_available(self._tool_profile.list_datasets_tools, payload)
        traces = state.get("tool_traces", []) + [trace]
        datasets = [
            DatasetSummary(
                id=item.get("id"),
                uuid=item.get("uuid"),
                name=item.get("name") or item.get("dataset_name") or item.get("table_name") or "unknown_dataset",
                table_name=item.get("table_name"),
                schema_name=item.get("schema"),
                description=item.get("description"),
            )
            for item in response.get("datasets", [])
        ]
        # Empty environment (no registered datasets at all) is no longer a dead
        # end: downgrade to building a fresh virtual dataset instead of stopping.
        return {
            "dataset_candidates": datasets,
            "tool_traces": traces,
        }

    async def _choose_dataset(self, state: WorkflowState) -> WorkflowState:
        candidates = state["dataset_candidates"]
        intent = state["intent"]
        # Empty candidate list -> nothing to reuse, downgrade to build.
        if not candidates:
            return {
                "selection": DatasetSelection(is_suitable=False, reason="No registered datasets to reuse"),
                "tool_traces": state.get("tool_traces", []),
            }

        # Semantic match + suitability check. Unlike before, the LLM is allowed
        # to say "none of these fit" (is_suitable=false) instead of being forced
        # to pick. It must judge BOTH: (a) semantic relevance to the request,
        # and (b) whether the candidate's definition already satisfies the
        # requested scope — crucially the time window.
        has_time_window = bool(intent.time_range) or bool(intent.time_column)
        prompt = f"""
从候选数据集里判断有没有一个**既语义相关、口径又满足需求**的数据集。

用户需求：
{self._to_pretty_json(intent.model_dump())}

候选数据集（Superset 已注册，实体/虚拟都在内）：
{self._to_pretty_json([item.model_dump() for item in candidates])}

判断规则：
1. 语义相关：数据集的名字/表名/字段/描述要能对上用户想查的主题
   （例如"检查信息/检查模态/检查单"可语义命中检查信息主表 dwd_dp_study_info）。
2. 口径满足（关键，从严）：
   - 用户需求是否带时间窗（time_range/time_column）：{"是" if has_time_window else "否"}
   - 若带时间窗：
     * 候选是**物理全表**（如 dwd_dp_study_info，无内建时间过滤）→ 时间窗只能靠图表层，不可靠，判 is_suitable=false。
     * 候选是**虚拟表**（其底层 SQL 已 bake 了某个窗口）→ 除非能**明确确认**它 baked 的窗口正好等于用户要的窗口，否则判 is_suitable=false。名字里的"近七天""近半月"等与用户要的窗口不一致时，一律 false。
   - 不确定就判 is_suitable=false（降级现建总能给出正确答案）。
3. 只有当既语义相关、口径又确认满足时，才 is_suitable=true 并给出 dataset_id。
   否则 is_suitable=false，dataset_id 留空。

输出 DatasetSelection：is_suitable、dataset_id（合适时才填）、reason（简述判断依据）。
""".strip()
        selection = await self._invoke_json_model(DatasetSelection, prompt)

        # Single candidate is NOT auto-accepted anymore — it still must pass the
        # suitability check above, otherwise we'd reuse a wrong-scope dataset.
        if not selection.is_suitable or (selection.dataset_id is None and selection.dataset_uuid is None):
            selection.is_suitable = False
            return {
                "selection": selection,
                "tool_traces": state.get("tool_traces", []),
            }

        payload = build_get_dataset_input(selection)
        response, trace = await state["adapter"].invoke_first_available(self._tool_profile.get_dataset_tools, payload)
        return {
            "selection": selection,
            "dataset_detail": response.get("dataset", response),
            "tool_traces": state.get("tool_traces", []) + [trace],
        }

    async def _resolve_filters(self, state: WorkflowState) -> WorkflowState:
        """Second-step filter resolution (reuse path only).

        For each exact-match filter the user gave, pull the column's REAL
        distinct values via execute_sql and let the LLM map the user's value
        onto them:
          - exact / synonym  -> normalize to the one real value ('=')
          - subsumption      -> expand '=' into IN(all member values)
          - none (confident) -> the value genuinely isn't in the data; stop and
                                 ask the user to pick from real candidates
                                 (needs_clarification), instead of silently
                                 dropping the filter and changing their scope.
        Everything here is best-effort and fail-open: if the switch is off, the
        column can't be sampled, or anything errors, the original filters pass
        through untouched — we never block or silently drop.
        """
        intent = state["intent"]
        filters = list(intent.filters)
        if not self._config.resolve_filters or not filters:
            return {}

        dataset_detail = state.get("dataset_detail", {})
        database_id = dataset_detail.get("database_id")
        if database_id is None:
            return {}  # can't sample without a db id -> pass through

        schema_name = dataset_detail.get("schema")
        table_name = dataset_detail.get("table_name")
        traces = list(state.get("tool_traces", []))
        resolved: list[FilterSpec] = []
        clarifications: list[dict[str, Any]] = []

        for spec in filters:
            # Only exact-match filters ('='/'in') have a "does this value exist"
            # question. Range/contains pass through unchanged.
            if spec.operator not in {"=", "in"}:
                resolved.append(spec)
                continue

            # parse_request emits the filter field in the user's own words
            # ('模态'), not the real column name ('chk_modality'). Map it first,
            # otherwise we'd sample the wrong (or a non-existent) column.
            column = await self._resolve_field_column(spec.field, dataset_detail)
            if column is None:
                resolved.append(spec)  # can't map field -> pass through
                continue

            distinct_values, trace = await self._sample_distinct_values(
                state["adapter"], database_id, schema_name, table_name, column
            )
            if trace is not None:
                traces.append(trace)
            if not distinct_values:
                resolved.append(spec)  # couldn't sample -> pass through
                continue

            # Already an exact hit? Keep the value, but pin the real column name.
            requested = [str(v) for v in (spec.value if isinstance(spec.value, list) else [spec.value])]
            if all(r in distinct_values for r in requested):
                resolved.append(FilterSpec(field=column, operator=spec.operator, value=spec.value))
                continue

            resolution = await self._classify_filter_value(spec, distinct_values)
            if resolution.match_type in {"exact", "synonym"} and resolution.values:
                resolved.append(FilterSpec(field=column, operator="=", value=resolution.values[0]))
            elif resolution.match_type == "subsumption" and resolution.values:
                resolved.append(FilterSpec(field=column, operator="in", value=list(resolution.values)))
            else:
                # No confident correspondence -> ask, don't guess/drop.
                clarifications.append(
                    {"field": spec.field, "requested": spec.value, "candidates": distinct_values[:20]}
                )

        out: WorkflowState = {"resolved_filters": resolved, "tool_traces": traces}
        if clarifications:
            out["filter_clarifications"] = clarifications
            out["stop_reason"] = "needs_clarification"
        return out

    async def _resolve_field_column(self, field: str, dataset_detail: dict[str, Any]) -> str | None:
        """Map the user's filter field (often natural language like '模态') to a
        real dataset column ('chk_modality').

        Deterministic first: exact / case-insensitive match against real column
        names and their verbose_name. LLM fallback only when that misses. Returns
        None if nothing maps confidently -> caller passes the filter through
        untouched (fail-open)."""
        columns = self._dataset_column_info(dataset_detail)
        if not columns:
            return None
        names = [c["name"] for c in columns]
        # 1. deterministic: exact column-name hit (the custom_sql / ASCII case).
        if field in names:
            return field
        low = field.strip().lower()
        for c in columns:
            if c["name"].lower() == low or (c.get("verbose_name") or "").strip().lower() == low:
                return c["name"]
        # 2. LLM fallback: same capability preview_sql already relies on, but
        #    pinned to return exactly one real column name (or empty).
        prompt = f"""
把用户口中的字段名对应到数据集的**真实列名**。

用户说的字段：{field}

数据集真实列（name = 真实列名，verbose = 中文名，仅供理解）：
{self._to_pretty_json(columns)}

只输出一个 JSON：{{"column": "<真实列名>"}}。
若确实没有能对应的列，输出 {{"column": ""}}。column 必须原样取自上面的 name。
""".strip()
        try:
            raw = await self._llm.ainvoke(prompt)
            payload = self._extract_json_payload(self._message_text(raw.content))
            col = str(payload.get("column", "")).strip() if isinstance(payload, dict) else ""
            return col if col in names else None
        except Exception:
            return None

    @staticmethod
    def _dataset_column_info(dataset_detail: dict[str, Any]) -> list[dict[str, str]]:
        """Real columns as [{name, verbose_name}] for field mapping."""
        out: list[dict[str, str]] = []
        for col in dataset_detail.get("columns") or []:
            if isinstance(col, dict):
                name = col.get("column_name") or col.get("name")
                if name:
                    out.append({"name": str(name), "verbose_name": str(col.get("verbose_name") or "")})
            elif col:
                out.append({"name": str(col), "verbose_name": ""})
        return out

    async def _sample_distinct_values(
        self,
        adapter: SupersetMcpAdapter,
        database_id: int,
        schema_name: str | None,
        table_name: str | None,
        column: str,
    ) -> tuple[list[str], ToolTrace | None]:
        """Pull real DISTINCT values for one column via execute_sql. Fail-open:
        returns ([], None-or-trace) on any problem so the caller passes through."""
        if not table_name:
            return [], None
        sql = build_distinct_values_sql(
            column=column, table=table_name, schema_name=schema_name, limit=self._config.distinct_sample_limit
        )
        try:
            response, trace = await adapter.invoke_first_available(
                self._tool_profile.execute_sql_tools,
                build_execute_sql_input(database_id, sql, schema_name=schema_name),
            )
        except Exception:
            return [], None
        status, _ = self._classify_sql_result(response)
        if status == "error":
            return [], trace
        return self._extract_scalar_column(response), trace

    async def _classify_filter_value(self, spec: FilterSpec, distinct_values: list[str]) -> FilterResolution:
        prompt = f"""
用户给了一个过滤条件，请判断它和该列**真实存在的值**是什么关系，用于把它归一/展开成正确的查询条件。

过滤字段：{spec.field}
用户给的值：{self._to_pretty_json(spec.value)}

该列真实存在的值（采样，最多若干个，全部来自数据库）：
{self._to_pretty_json(distinct_values)}

请输出 FilterResolution：
- match_type：
  * exact —— 用户值就等于某个真实值（仅大小写/空格差异）
  * synonym —— 用户值是某**一个**真实值的同义/近形写法（如“华东区”↔“华东”、“上海市”↔“上海”），一对一
  * subsumption —— 用户值是一个**上位类别**，涵盖**多个**真实值（如“CT”涵盖“CT平扫/CT增强”）；此时 values 要列出**全部**属于该类别的真实值
  * none —— 在真实值里找不到有把握的对应
- values：从上面“真实存在的值”里**原样照抄**（禁止改写/发明）。exact/synonym 给一个；subsumption 给多个；none 给空列表。
- confidence：high / low
- reason：一句话依据
""".strip()
        try:
            return await self._invoke_json_model(FilterResolution, prompt)
        except Exception:
            return FilterResolution(match_type="none", values=[], confidence="low", reason="classify failed")

    async def _preview_sql(self, state: WorkflowState) -> WorkflowState:
        valid_filters = self._filters_for_plan(state)
        prompt = f"""
你要为一个 Superset MCP demo 生成 SQL 预览计划。

用户意图：
{self._to_pretty_json(state["intent"].model_dump())}

数据集详情：
{self._to_pretty_json(state["dataset_detail"])}

可用过滤条件：
{self._to_pretty_json([item.model_dump() for item in valid_filters])}

要求：
- 生成只读 SQL
- limit 使用 {self._config.preview_limit}
- reason 简洁说明为什么这样写
""".strip()
        sql_plan = await self._invoke_json_model(SqlPlan, prompt)
        if sql_plan.limit <= 0:
            sql_plan.limit = self._config.preview_limit

        selected_sql_tool = state["adapter"].first_available_tool_name(self._tool_profile.sql_preview_tools)
        payload = build_execute_sql_preview_input(sql_plan, selected_sql_tool, state["dataset_detail"], state["selection"])
        response, trace = await state["adapter"].invoke_first_available(self._tool_profile.sql_preview_tools, payload)
        result: WorkflowState = {
            "sql_plan": sql_plan,
            "sql_preview": response,
            "tool_traces": state.get("tool_traces", []) + [trace],
        }
        # A syntactically fine query that returns 0 rows is "the data simply
        # isn't there", not a failure. Stop here and let finalize explain it
        # kindly instead of building an empty chart downstream.
        status, _ = self._classify_sql_result(response)
        if status == "empty":
            result["stop_reason"] = "no_data"
        return result

    async def _preview_chart(self, state: WorkflowState) -> WorkflowState:
        # Scalar question ("2009年检查单数量?") — a single value with no
        # breakdown dimension. Charting a lone number is meaningless (and, when
        # the value is 0, misleading), so answer it directly in finalize.
        is_scalar, scalar_value = self._extract_scalar_answer(state)
        if is_scalar:
            return {"scalar_value": scalar_value, "stop_reason": "scalar_answer"}

        valid_filters = self._filters_for_plan(state)
        prompt = f"""
你要基于 SQL 预览结果，为 Superset MCP demo 生成图表预览计划。

用户意图：
{self._to_pretty_json(state["intent"].model_dump())}

数据集详情：
{self._to_pretty_json(state["dataset_detail"])}

SQL 预览返回：
{self._to_pretty_json(state["sql_preview"])}

要求：
- viz_type：按用户要求选(如 line/area/bar)。用户说折线就用 line，说面积就用 area
- metrics：用户要几个度量就给几个(支持多指标)。每个 metric 形如
  {{"name":"<SQL预览结果里的度量列名>","aggregate":"SUM","label":"<中文标签>"}}
  例如用户要"检查单量+报告单量"，就给两个 metric，对应 SQL 预览里的两列
- time_column：日期列(如 stat_date/business_date)。没有可靠时间列就留空
- group_by：分组维度列(如 chk_modality)
- stacked：面积图/需要看累积占比时可设 true，普通趋势对比设 false
- 【硬性约束·列名来源】图表建在"数据集详情"描述的那个数据集上，所以
  metrics.name、group_by、time_column 里填的列名**必须是「数据集详情」里 columns 的真实列名**
  （即该数据集实际存在的物理/虚拟列，如 chk_modality / study_cnt / stat_date）。
  这些列名都是 ASCII snake_case。绝对不要使用 SQL 预览结果里的中文别名（如 检查模态/检查单数量）——
  Superset 的 ColumnRef 只接受 ^[a-zA-Z0-9_] 的 ASCII 列名，中文列名会导致 validation_system_error；
  且中文别名不是该数据集存在的列，建图必然失败。中文只放到 metric 的 label 里。
- SQL 预览结果仅用于理解数据形态与量级，不作为列名来源。
- 如果当前是最小远程模式，也要给出 chart_plan，但允许只做报表建议
""".strip()
        chart_plan = await self._invoke_json_model(ChartPlan, prompt)
        # Deterministic guard (Bug② hardening): chart column refs must be ASCII
        # and belong to the dataset's real columns. A soft prompt is not enough
        # — the LLM occasionally emits Chinese aliases from the preview SQL,
        # which both violate Superset's ColumnRef ASCII regex and aren't real
        # columns of the dataset the chart is built on. Re-ask once, pinning the
        # dataset's actual column names, if any referenced column is non-ASCII.
        if self._chart_columns_non_ascii(chart_plan):
            real_columns = self._dataset_real_columns(state.get("dataset_detail", {}))
            repair_prompt = (
                prompt
                + "\n\n上一次输出的列名包含非 ASCII 字符（中文），会导致建图失败。"
                + f"\n该数据集的真实列名只有这些（必须从中选取 metrics.name/group_by/time_column）：\n{self._to_pretty_json(real_columns)}"
                + "\n请只用上面的 ASCII 列名重新输出，中文只能出现在 metric 的 label。"
            )
            chart_plan = await self._invoke_json_model(ChartPlan, repair_prompt)
        # Chart-level filters must reference REAL, ASCII dataset columns. The LLM
        # frequently emits a pseudo time filter like
        # {field:"登录时间"/"时间范围", operator:"between", value:"近7天"} — a
        # non-existent column with a Chinese value — which Superset's ColumnRef /
        # validation pipeline rejects with validation_system_error, killing
        # generate_chart. The time window is already scoped in SQL (virtual
        # dataset WHERE for custom_sql, preview_sql WHERE for existing_dataset),
        # so such filters are redundant anyway. Keep only filters whose field is
        # an actual ASCII column of the dataset.
        real_cols = set(self._dataset_real_columns(state.get("dataset_detail", {})))
        chart_plan.filters = [
            f for f in valid_filters
            if f.field and f.field.isascii() and (not real_cols or f.field in real_cols)
        ]
        # A chart-level time_range is likewise always redundant and the LLM
        # reliably emits non-standard Chinese values ("近七天") that fail
        # validation. Clear unconditionally for both modes.
        chart_plan.time_range = None

        tool_traces = list(state.get("tool_traces", []))
        if not self._tool_profile.report_focus:
            return {
                "chart_plan": chart_plan,
                "chart_preview": {
                    "mode": "sql_only_report_recommendation",
                    "note": "Minimal remote profile stops at dataset + SQL preview. Chart plan is advisory only.",
                },
            }

        if state["adapter"].has_any_tool(self._tool_profile.chart_schema_tools):
            schema_response, schema_trace = await state["adapter"].invoke_first_available(
                self._tool_profile.chart_schema_tools,
                chart_schema_request(chart_plan.viz_type),
            )
            tool_traces.append(schema_trace)
            chart_preview_context = {"chart_type_schema": schema_response}
        else:
            chart_preview_context = {}

        if state["adapter"].has_any_tool(self._tool_profile.chart_preview_tools):
            preview_payload = build_local_report_chart_preview_input(state["selection"], chart_plan)
            response, trace = await state["adapter"].invoke_first_available(self._tool_profile.chart_preview_tools, preview_payload)
            tool_traces.append(trace)
            chart_preview = response
        else:
            response = build_preview_chart_data_input(state["selection"], chart_plan)
            chart_preview = {
                "mode": "local_report_fallback",
                "note": "No dedicated chart preview tool detected, returning derived report preview payload",
                "payload": response,
            }
        chart_preview.update(chart_preview_context)
        return {
            "chart_plan": chart_plan,
            "chart_preview": chart_preview,
            "tool_traces": tool_traces,
        }

    async def _publish_assets(self, state: WorkflowState) -> WorkflowState:
        if not self._tool_profile.report_focus:
            return {
                "publish_result": PublishArtifacts(),
            }

        chart_plan = state["chart_plan"]
        tool_traces = list(state.get("tool_traces", []))
        publish_result = PublishArtifacts()

        if state["adapter"].has_any_tool(self._tool_profile.chart_preview_tools):
            explore_payload = build_local_report_chart_preview_input(state["selection"], chart_plan)
            explore_response, explore_trace = await state["adapter"].invoke_first_available(self._tool_profile.chart_preview_tools, explore_payload)
            tool_traces.append(explore_trace)
            publish_result.explore_url = (
                explore_response.get("url")
                or explore_response.get("explore_url")
                or explore_response.get("preview_url")
            )

        chart_id: int | str | None = None
        if state["adapter"].has_any_tool(self._tool_profile.chart_publish_tools):
            chart_payload = build_local_report_chart_publish_input(state["selection"], chart_plan)
            # generate_chart occasionally returns a transient server error
            # (validation_system_error / cache_status=error). Retry a few times
            # since the same payload succeeds on a later attempt.
            chart_response: dict[str, Any] = {}
            for _ in range(self._config.sql_fix_max_attempts):
                chart_response, chart_trace = await state["adapter"].invoke_first_available(
                    self._tool_profile.chart_publish_tools, chart_payload
                )
                tool_traces.append(chart_trace)
                if chart_response.get("success") is not False and not chart_response.get("error"):
                    break
            chart_id, chart_url = self._extract_chart_ref(chart_response)
            publish_result.chart_id = chart_id
            publish_result.chart_url = chart_url

        if state["adapter"].has_any_tool(self._tool_profile.dashboard_publish_tools):
            dashboard_payload = build_local_report_dashboard_input(chart_plan, chart_id=chart_id)
            dashboard_response, dashboard_trace = await state["adapter"].invoke_first_available(
                self._tool_profile.dashboard_publish_tools,
                dashboard_payload,
            )
            tool_traces.append(dashboard_trace)
            dash = dashboard_response.get("dashboard") if isinstance(dashboard_response.get("dashboard"), dict) else dashboard_response
            publish_result.dashboard_id = dash.get("id") or dash.get("dashboard_id")
            publish_result.dashboard_url = dash.get("url") or dash.get("dashboard_url")
        return {
            "publish_result": publish_result,
            "tool_traces": tool_traces,
        }

    # Fallback English diagnostics, used only if the friendly LLM rewrite fails.
    _STOP_MESSAGES = {
        "not_a_report": "The request is not a report/data query, so no report was produced.",
        "no_data": "The query ran successfully but matched zero rows.",
        "no_datasets": "No datasets are available in the current Superset environment, so the demo cannot continue.",
        "no_databases": "list_databases returned nothing; cannot locate the target database for custom SQL.",
        "sql_fix_exhausted": "SQL author fix-loop exhausted all attempts without a valid result.",
        "virtual_dataset_failed": "create_virtual_dataset did not return a dataset id.",
    }

    # Soft outcomes are normal, non-error situations; the rest are real failures.
    _OUTCOME = {"not_a_report": "not_a_report", "no_data": "no_data", "needs_clarification": "needs_clarification"}

    async def _finalize(self, state: WorkflowState) -> WorkflowState:
        stop = state.get("stop_reason")
        if stop == "scalar_answer":
            # Deterministic template — the number must not be paraphrased by an
            # LLM. An empty/zero scalar is treated as "no matching data".
            value = state.get("scalar_value")
            intent = state.get("intent")
            goal = (intent.goal if intent and intent.goal else "查询结果")
            if self._is_empty_scalar(value):
                message = f"按你的条件查询，{goal}为 0——没有符合条件的记录。可能是该口径或时间范围内暂无数据，可以换个时间范围或分类再试。"
                return {"final_message": message, "outcome": "no_data"}
            return {"final_message": f"查询完成，{goal}为 {value}。", "outcome": "success"}
        if stop == "needs_clarification":
            # A filter value has no confident match in the real data. List the
            # actual candidate values so the user can pick — deterministically,
            # NOT via the LLM (real values must not be paraphrased/invented).
            return {"final_message": self._clarification_message(state), "outcome": "needs_clarification"}
        if stop:
            outcome = self._OUTCOME.get(stop, "error")
            friendly = await self._friendly_stop_message(state, stop, outcome)
            return {"final_message": friendly, "outcome": outcome}

        dataset = self._result_dataset(state)
        lines = [
            f"Flow mode: {self._tool_profile.name}",
            f"Mode: {state['intent'].mode}",
            f"Selected dataset: {dataset.name if dataset else state.get('dataset_detail', {}).get('table_name', 'n/a')}",
            f"SQL preview title: {state['sql_plan'].title}",
            f"Chart preview title: {state['chart_plan'].title}",
        ]
        if state.get("publish_result"):
            publish = state["publish_result"]
            if publish.explore_url:
                lines.append(f"Explore URL: {publish.explore_url}")
            lines.append(f"Dashboard ID: {publish.dashboard_id}")
            lines.append(f"Chart ID: {publish.chart_id}")
        else:
            lines.append("Publish step skipped; preview-only mode is active.")
        return {"final_message": "\n".join(lines)}

    def _clarification_message(self, state: WorkflowState) -> str:
        """Deterministic Chinese prompt asking the user to pick a real value.

        Real candidate values are listed verbatim (never through the LLM) so we
        don't paraphrase or invent data values."""
        lines = ["你给的部分筛选条件在数据里没有找到完全对应的值，帮我确认一下："]
        for item in state.get("filter_clarifications", []):
            field = item.get("field", "")
            requested = item.get("requested", "")
            candidates = [str(c) for c in item.get("candidates", []) if str(c).strip()]
            shown = "、".join(candidates[:10]) if candidates else "（该列暂无可用取值样本）"
            lines.append(f"- “{field}”你填的是「{requested}」，数据里实际有这些值：{shown}。请问你要哪一个（或哪几个）？")
        lines.append("回复具体的值后我再帮你出报表。")
        return "\n".join(lines)

    async def _friendly_stop_message(self, state: WorkflowState, stop: str, outcome: str) -> str:
        """Turn an internal stop_reason into a customer-facing Chinese message.

        soft outcomes (no_data / not_a_report) use a calm, guiding tone; hard
        failures apologise and suggest a next step. Never leak English jargon,
        stop_reason codes, raw SQL or stack traces. Falls back to the English
        diagnostic only if the LLM call itself fails."""
        intent = state.get("intent")
        user_request = state.get("user_request", "")
        non_report_reason = intent.non_report_reason if intent else ""
        # A compact, non-technical summary of what was attempted — no raw SQL.
        attempted: dict[str, Any] = {}
        if intent is not None:
            attempted = {
                "目标": intent.goal,
                "度量": intent.metrics,
                "维度": intent.dimensions,
                "时间范围": intent.time_range,
                "过滤条件": [f.model_dump() for f in intent.filters],
            }
        is_soft = outcome in {"no_data", "not_a_report"}
        situation = {
            "not_a_report": "用户的请求不属于报表/数据查询/BI 出图范畴。",
            "no_data": "按用户的口径去查，SQL 执行成功但没有任何符合条件的数据（0 行）。",
            "no_datasets": "当前 Superset 环境里没有任何可用数据集。",
            "no_databases": "找不到用户想连的目标数据库。",
            "sql_fix_exhausted": "多次尝试改写查询后仍无法得到有效结果。",
            "virtual_dataset_failed": "创建数据集这一步没有成功返回。",
        }.get(stop, "处理过程中提前终止了。")
        tone = (
            "语气平和、像同事间自然对话，不要道歉（这不是错误，只是如实说明情况）。"
            if is_soft
            else "语气礼貌、简短致歉，并给出可行的下一步建议。"
        )
        prompt = f"""
你是一个 ChatBI 助手。现在要把一个"没能产出报表"的情况，用**面向普通业务用户的中文**说清楚。

用户原始请求：
{user_request}

情况说明（内部）：{situation}
{f'补充：{non_report_reason}' if non_report_reason else ''}
用户想要的口径（内部，供你理解，不要原样罗列技术字段）：
{self._to_pretty_json(attempted)}

写作要求：
- 用自然、口语化的中文，直接可以发给用户。
- {tone}
- 如果是"没查到数据"：明确告诉用户是"按这个条件确实没有查到记录"，而不是系统故障；并给 1-2 条具体的调整建议（如换时间范围、换分类、放宽过滤）。
- 如果是"不是报表类请求"：友好说明这个助手专注于数据报表/图表，并举例它能做什么（如"按检查模态统计近一个月检查单量"）。
- 如果是其他失败：简短说明没能完成，给出 1-2 条用户可尝试的下一步。
- 【禁止】出现任何英文技术术语、内部代号、SQL 语句、字段名、栈信息、工具名。
- 只输出这段要发给用户的话本身，不要额外解释。
""".strip()
        try:
            response = await self._llm.ainvoke(prompt)
            text = self._message_text(response.content).strip()
            if text:
                return text
        except Exception:
            pass
        # Fallback: never crash finalize on a messaging failure.
        return self._STOP_MESSAGES.get(stop, f"提前结束：{stop}")

    def _route_after_preview(self, state: WorkflowState) -> str:
        if state.get("stop_reason"):
            return "finalize"  # scalar_answer (or any early stop) → answer directly
        if self._tool_profile.report_focus and (self._config.auto_publish or state["intent"].publish_requested):
            return "publish_assets"
        return "finalize"

    def _route_after_choose(self, state: WorkflowState) -> str:
        # Reuse path when a suitable registered dataset was found (via the
        # filter-resolution step, then SQL preview); otherwise downgrade to the
        # build-virtual-dataset chain.
        selection = state.get("selection")
        if selection is not None and selection.is_suitable:
            return "resolve_filters"
        return "build_virtual_dataset"

    def _route_after_resolve_filters(self, state: WorkflowState) -> str:
        # An unresolved filter (a value that maps to no real column value)
        # stops the run and asks the user to pick from real candidates, instead
        # of silently dropping the filter and quietly widening the scope.
        if state.get("stop_reason"):
            return "finalize"  # needs_clarification
        return "preview_sql"

    def _selected_dataset_summary(self, state: WorkflowState) -> DatasetSummary | None:
        selection = state["selection"]
        # custom_sql path skips discover_datasets, so dataset_candidates is
        # never set there — treat a missing/empty list as "not a registered
        # pick" and fall through to None (finalize uses dataset_detail).
        for item in state.get("dataset_candidates", []):
            if selection.dataset_id is not None and item.id == selection.dataset_id:
                return item
            if selection.dataset_uuid and item.uuid == selection.dataset_uuid:
                return item
        # Not among the registered candidates -> this is the downgrade path
        # where a fresh virtual dataset was built. Return None so _finalize
        # falls back to dataset_detail.table_name (the newly built dataset).
        return None

    def _result_dataset(self, state: WorkflowState) -> DatasetSummary | None:
        candidates = state.get("dataset_candidates", [])
        selection = state.get("selection")
        if "selection" not in state:
            return candidates[0] if candidates else None
        # Reuse path with a real registered pick: resolve it from candidates.
        if selection is not None and selection.is_suitable and selection.dataset_id is not None:
            return self._selected_dataset_summary(state)
        # Downgrade path (built a virtual dataset): let _finalize use
        # dataset_detail.table_name instead of an unrelated candidate.
        return None

    def _filters_for_plan(self, state: WorkflowState) -> list[FilterSpec]:
        # Prefer the second-step resolved filters (real values normalized /
        # IN-expanded by _resolve_filters) when present; otherwise fall back to
        # the raw intent filters. The old distinct-value *validation* that
        # silently dropped unmatched filters is gone — resolution never drops a
        # filter: it either maps it onto real values or stops to ask the user.
        resolved = state.get("resolved_filters")
        if resolved is not None:
            return list(resolved)
        return list(state["intent"].filters)

    @staticmethod
    def _to_pretty_json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, indent=2, default=str)

    async def _invoke_json_model(self, schema: type[ModelT], prompt: str, *,
                                 steps: list | None = None, label: str = "") -> ModelT:
        schema_json = json.dumps(schema.model_json_schema(), ensure_ascii=False, indent=2)
        errors: list[str] = []
        for attempt in range(3):
            message = "\n\n".join(part for part in [
                prompt,
                "只返回一个 JSON 对象，不要使用 Markdown 代码块，不要添加额外说明。",
                f"JSON schema:\n{schema_json}",
                "上一次输出为空或不合法；这一次请只输出一个合法 JSON 对象。" if attempt else "",
            ] if part)
            output = {}
            if steps is not None:
                steps.append({"step": "LLM · " + label + (f"（重试 {attempt}）" if attempt else ""),
                              "input": {"model": self._config.openai_model, "prompt": message}, "output": output})
            try:
                response = await self._llm.ainvoke(message)
            except Exception as exc:
                if steps is None:
                    raise
                output["error"] = type(exc).__name__
                raise ValueError(f"模型调用失败（{type(exc).__name__}），已停止本次任务。") from exc
            raw_text = self._message_text(response.content)
            if steps is not None:
                meta = getattr(response, "response_metadata", {}) or {}
                output.update(response=raw_text, model=meta.get("model_name") or self._config.openai_model,
                              usage=getattr(response, "usage_metadata", None) or {})
            if not raw_text.strip():
                output["error"] = "empty response"
                errors.append("empty response")
                continue
            try:
                payload = self._coerce_schema_payload(
                    schema,
                    self._extract_json_payload(raw_text),
                )
                return schema.model_validate(payload)
            except Exception as exc:
                output["error"] = type(exc).__name__
                errors.append(f"{type(exc).__name__}: {exc}")
        if steps is not None:
            raise ValueError(f"{label}未能返回符合约定的 JSON，已停止本次任务。")
        raise ValueError(f"Failed to parse {schema.__name__} after retries: {' | '.join(errors)}")

    @staticmethod
    def _message_text(content: Any) -> str:
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            parts: list[str] = []
            for block in content:
                if isinstance(block, dict):
                    text = block.get("text")
                    if text:
                        parts.append(str(text))
                    elif block.get("type") == "output_text":
                        parts.append(json.dumps(block, ensure_ascii=False))
                else:
                    parts.append(str(block))
            return "\n".join(part for part in parts if part).strip()
        return str(content)

    @staticmethod
    def _extract_json_payload(text: str) -> Any:
        stripped = text.strip()
        if stripped.startswith("```"):
            lines = stripped.splitlines()
            if len(lines) >= 3:
                stripped = "\n".join(lines[1:-1]).strip()
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            start = stripped.find("{")
            end = stripped.rfind("}")
            if start == -1 or end == -1 or end <= start:
                raise ValueError(f"LLM did not return JSON: {text}")
            return json.loads(stripped[start : end + 1])

    @staticmethod
    def _coerce_schema_payload(schema: type[ModelT], payload: Any) -> Any:
        if isinstance(payload, dict):
            schema_fields = set(schema.model_fields)
            if schema_fields.issubset(payload.keys()):
                return payload
            aliases = {schema.__name__.lower(), schema.__name__.removesuffix("Plan").lower(), "intent"}
            matching_values = [value for key, value in payload.items() if key.lower() in aliases]
            if len(matching_values) == 1:
                return matching_values[0]
        return payload
