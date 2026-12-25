"""医保影像云的模型和离线路径，共用取数、规则和展示。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from . import tool_contract as tools
from .config import DemoAgentConfig
from .imaging_model import ImagingPlanner, KEYS, check_summary, paired
from .mcp_adapter import SupersetMcpAdapter
from .models import ChartMetric, ChartPlan, DatasetSelection, PublishArtifacts, SqlPlan


@lru_cache(maxsize=1)
def ontology():
    from .imaging import ImagingOntology
    return ImagingOntology()


@dataclass(frozen=True)
class Request:
    route: str
    metrics: tuple[str, ...] = ()
    hospital: str | None = None
    dashboard: str | None = None
    chart: bool = False
    clarify: str | None = None


def classify(question: str) -> Request | None:
    """先匹配有审核口径的主题。未覆盖的通用 BI 问题沿用现有模型工作流。"""
    text = re.sub(r"\s+", "", question)
    existing = re.fullmatch(r"(?:请|帮我|请帮我)?(?:打开|查看|调出)(?:已有的?)?[《「“]?(.+?)(?:看板|仪表盘)[》」”]?[。？?]?", text)
    if existing:
        return Request("report", dashboard=existing[1])
    if not re.search(r"退费|冲退|原缴费|(?:按|各|每家|各家)医院(?:做个)?关联率对比图", text):
        return None
    rate = "关联率" in text or "匹配率" in text
    reasoning = bool(re.search("为什么|原因|哪一笔|哪笔|对应哪|漏传|排查|诊断|未匹配|缺口", text))
    definition = bool(re.search("怎么算|怎么计算|如何计算|口径|含义|定义|什么是|是什么意思|分子|分母", text))
    if not (rate or reasoning or re.search("笔数|几笔|多少笔", text)):
        return None
    if rate:
        metrics = tuple(k for k, word in (("original", "原缴费"), ("reversal", "冲退")) if word in text)
        metrics = metrics or ("original", "reversal")
    else:
        metrics = ("reversal",) if reasoning else ("count",)
    if definition and not reasoning:
        return Request("knowledge", metrics)
    chart = bool(re.search("图表|柱状图|对比图|画图|做成图|报表|看板|可视化|出图|绘图|展示", text))
    route = "reasoning" if reasoning else "report" if chart else "query"
    if re.search("近[一二三四五六七八九十百两0-9]+|昨天|今天|周|季度|年|月|[0-9]日|[0-9]{4}[-/]|趋势|科室|按天", text):
        return Request(route, clarify="当前退费口径针对整批数据，尚未绑定时间或科室字段。请明确是否查询整批。")
    hospital = None
    scope = re.sub(r"医院(?:漏传|未上传)", "", text)
    if "医院" in scope and not re.search("各(?:家)?医院|每家医院|全部医院|所有医院|按医院", scope):
        start = re.split(r"为什么|请问|帮我|查询|统计|请查|看看|分析|排查|对比|一下|展示|[，,：:、]", scope.split("医院", 1)[0])[-1]
        if scope.count("医院") != 1 or not start:
            return Request(route, clarify="请指定一家医院的全称，或按各医院查询。")
        hospital = start + "医院"
    elif "医院" not in scope:
        short = re.match(r"(?:为什么|请问|查询|统计|帮我查一下)?([\u4e00-\u9fff]{2,12}?)(?:有几笔退费|有多少笔退费|的(?:原缴费|本次冲退|退费)关联率)", scope)
        if short and short[1] not in ("全部", "所有", "各院", "全市"):
            hospital = short[1]
    if reasoning and (not hospital or "reversal" not in metrics):
        return Request(route, clarify="当前诊断支持一家医院的本次冲退关联缺口，请给出医院全称和本次冲退口径。")
    return Request(route, metrics, hospital, chart=chart)


def _display_text(value: str) -> str:
    # Superset 包装了来自数据库的文本。仅用作展示或比较，不能作为 SQL 或指令执行。
    return value.removeprefix("<UNTRUSTED-CONTENT>").removesuffix("</UNTRUSTED-CONTENT>").strip()


def _describe_row(row, metrics):
    parts = []
    for metric in metrics:
        if metric == "count":
            parts.append(f"退费 {row['refund_count']} 笔")
        else:
            name = "原缴费" if metric == "original" else "本次冲退"
            value = row[metric + "_pct"]
            rate = "无退费，关联率无定义" if value is None else f"{float(value):.2f}%"
            parts.append(f"{name}关联率 {rate}（{row[metric + '_matched']}/{row['refund_count']}）")
    return row["organ_name"] + " " + "，".join(parts)


class ImagingRun:
    """一个请求内共享取数结果和工具轨迹。推理和展示按需使用同一份结果。"""

    def __init__(self, config: DemoAgentConfig, request: Request, question: str, planner: ImagingPlanner | None = None):
        self.config = config
        self.request = request
        self.traces = []
        self.planner = planner
        self.question = question
        self.steps = planner.steps if planner else []
        self.state = {"route": request.route, "steps": self.steps, "tool_traces": self.traces}
        self.record("选择任务与范围", question, vars(request))

    def record(self, name, inputs, outputs):
        self.steps.append({"step": name, "input": inputs, "output": outputs})

    def finish(self, message: str, outcome="success"):
        return {**self.state, "final_message": message, "outcome": outcome}

    async def call(self, name: str, payload: dict) -> dict:
        response, trace = await self.adapter.invoke_first_available((name,), payload)
        self.traces.append(trace)
        if response.get("error") or response.get("error_type") or response.get("success") is False:
            self.record(name, payload, response)
            raise ValueError(f"{name} 调用失败，请检查权限、请求参数和工具轨迹。")
        return response

    async def select(self, sql: str, label: str) -> list[dict]:
        payload = tools.build_execute_sql_input(self.config.imaging_database_id, sql,
                                                limit=self.config.preview_limit + 1,
                                                schema_name=self.config.imaging_schema)
        result = await self.call(tools.EXECUTE_SQL, payload)
        rows = result.get("rows")
        if rows is None and len(result.get("statements") or []) == 1:
            rows = (result["statements"][0].get("data") or {}).get("rows")
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("execute_sql 未返回可核查的明细行。")
        self.record(label + " · execute_sql", payload, rows)
        if (len(rows) > self.config.preview_limit or result.get("truncated")
                or int(result.get("row_count") or 0) > len(rows)):
            raise ValueError("查询超出可核查的行数，请缩小范围。")
        return rows

    async def run(self):
        try:
            return await self.execute()
        except ValueError as exc:
            return self.finish(str(exc), "error")

    async def execute(self):
        req = self.request
        if req.clarify:
            return self.finish(req.clarify, "needs_clarification")
        if req.metrics:
            details = [ontology().describe(m) for m in req.metrics]
            self.record("Semantica 读取本体并匹配业务口径", req.metrics, details)
            if req.route == "knowledge":
                if self.planner:
                    return self.finish(await self.planner.answer(self.question, details))
                return self.finish("\n".join(item["definition"] for item in details))
            if self.config.imaging_database_id is None:
                return self.finish("请配置已授权的 IMAGING_DATABASE_ID，避免自动选择错误的医保库。", "error")
        if not self.config.superset_mcp_url:
            return self.finish("请配置 SUPERSET_MCP_URL。", "error")
        if self.planner and not req.dashboard:
            await self.planner.plan(req)
        self.adapter = await SupersetMcpAdapter.create(self.config)
        self.record("发现 Superset MCP 工具", self.config.superset_mcp_server_name, self.adapter.discovery)
        if req.dashboard:
            return await self.open_dashboard(req.dashboard)
        if self.planner:
            sql = await self.planner.sql("summary", {"hospital": req.hospital} if req.hospital else {})
        else:
            sql = ontology().rate_sql(req.hospital)
        rows = await self.select(sql, "按机构、系统和结算号去重")
        self.state.update(sql_plan=SqlPlan(sql=sql, title="各院退费关联", reason="按结算粒度匹配"),
                          sql_preview={"rows": rows})
        if not rows:
            return self.finish("没有匹配的机构或记录，请核实医院全称。", "no_data")
        if req.hospital and len(rows) != 1:
            return self.finish("匹配到同名机构，请按机构代码进一步核实。", "needs_clarification")
        if self.planner:
            check_summary(rows, req)
        message = "\n".join(_describe_row(row, req.metrics) for row in rows)
        if req.route == "reasoning":
            message += "\n" + await self.explain(rows[0])
        if req.chart:
            message += "\n" + await self.report(rows)
        return self.finish(message)

    async def explain(self, row):
        missing = int(row["refund_count"]) - int(row["reversal_matched"])
        if not missing:
            return "本批次未发现未关联的本次冲退，无法据此认定漏传。"
        sql = (await self.planner.sql("gaps", {"hospital": row["organ_name"]}) if self.planner
               else ontology().gap_sql(row["organ_name"]))
        gaps = await self.select(sql, "定位未关联的冲退")
        if len(gaps) != missing or any(gap["organ_code"] != row["organ_code"] for gap in gaps):
            raise ValueError("汇总与缺口明细不一致，请重新核对同一时点的数据。")
        messages = []
        for gap in gaps:
            sql = (await self.planner.sql("evidence", {k: gap[k] for k in KEYS}) if self.planner
                   else ontology().evidence_sql(gap))
            try:
                evidence = await self.select(sql, "核对原费用行、申请和检查")
                if self.planner:
                    evidence = [dict(line, pair_ok=int(paired(line))) for line in evidence]
                    self.record("按明细键、项目、单价、数量和金额对账", gap,
                                [{"line": r["reversal_line"], "pair_ok": r["pair_ok"]} for r in evidence])
            except ValueError as exc:
                self.record("无法核对源端明细", gap, str(exc))
                evidence = []
            diagnosis = ontology().diagnose(gap, evidence)
            self.record("Semantica 推导与证据", gap, diagnosis)
            messages.append(diagnosis["message"])
        return "\n".join(messages)

    async def open_dashboard(self, keyword):
        # 优先保留完整标题。若模型把对象类型也放进关键词，再尝试去掉类型后缀。
        for term in dict.fromkeys((keyword, re.sub(r"(看板|仪表盘)$", "", keyword))):
            if not term:
                continue
            payload = {"search": term, "page": 1, "page_size": 20}
            result = await self.call(tools.LIST_DASHBOARDS, payload)
            items = result.get("dashboards") or []
            self.record("list_dashboards", payload, [{"id": d["id"], "title": d.get("dashboard_title")} for d in items])
            if items:
                break
        if not items:
            return self.finish("未找到可访问的看板。", "no_data")
        if len(items) != 1 or result.get("has_next"):
            return self.finish("命中多个看板，请补充完整名称。", "needs_clarification")
        payload = {"identifier": items[0]["id"]}
        result = await self.call(tools.GET_DASHBOARD_INFO, payload)
        info = result.get("dashboard") or result
        url = info.get("url") or items[0].get("url")
        self.record("get_dashboard_info", payload, {"url": url})
        if not url:
            raise ValueError("看板详情未返回可访问链接。")
        self.state["publish_result"] = PublishArtifacts(dashboard_id=payload["identifier"], dashboard_url=url)
        title = _display_text(info.get("dashboard_title") or keyword)
        return self.finish(f"已找到看板「{title}」。")

    async def report(self, rows):
        req = self.request
        fields = {"original": ("original_pct", "原缴费关联率"), "reversal": ("reversal_pct", "本次冲退关联率"),
                  "count": ("refund_count", "退费笔数")}
        metrics = [ChartMetric(name=fields[m][0], aggregate="MAX", label=fields[m][1]) for m in req.metrics]
        title = "各医院" + "、".join(m.label for m in metrics)
        plan = ChartPlan(title=title, viz_type="bar", group_by=["organ_name"], metrics=metrics)
        self.state.update(chart_plan=plan, chart_preview={"imaging_rows": rows})
        self.record("生成对比图", {"dimension": "organ_name"}, {"hospitals": len(rows)})
        dataset = self.config.imaging_dataset_id
        if not dataset or self.config.read_only or req.hospital or len({r["organ_name"] for r in rows}) < len(rows):
            return "已用本次查询结果生成本地预览。"
        selection = DatasetSelection(dataset_id=dataset, reason="配置的关联率数据集")
        payload = tools.build_get_dataset_input(selection)
        payload["select_columns"].append("is_virtual")
        info = await self.call(tools.GET_DATASET_INFO, payload)
        detail = info.get("dataset") or info
        columns = {c["column_name"] for c in detail.get("columns", [])}
        sql = _display_text(detail.get("sql") or "").rstrip(";")
        same_query = None
        if not self.planner and (sql or detail.get("is_virtual")):
            same_query = sql.split() == self.state["sql_plan"].sql.split()
        self.record("get_dataset_info", payload, {"database_id": detail.get("database_id"), "columns": sorted(columns),
                                                 "virtual_sql_matches": same_query})
        if same_query is False:
            raise ValueError("已登记的虚拟数据集与当前关联率 SQL 不一致，已停止生成链接。")
        if (detail.get("database_id") != self.config.imaging_database_id
                or not {"organ_name", *(m.name for m in metrics)} <= columns):
            raise ValueError("报表数据集与已绑定的医保库或字段不一致，已停止生成链接。")
        if self.planner:
            fields = sorted(rows[0])
            if not set(fields) <= columns:
                raise ValueError("已登记数据集缺少用于核对的结果字段。")
            payload = {"dataset_id": dataset, "columns": fields, "row_limit": self.config.preview_limit + 1}
            result = await self.call(tools.QUERY_DATASET, payload)
            data = result.get("data") or []
            matches = sorted(data, key=lambda r: r["organ_code"]) == sorted(rows, key=lambda r: r["organ_code"])
            self.record("query_dataset", payload, {"rows": data, "matches_model_query": matches})
            if not matches:
                raise ValueError("已登记数据集与模型查询结果不同，已停止生成链接。")
        schema = tools.chart_schema_request(plan.viz_type)
        spec = await self.call(tools.GET_CHART_TYPE_SCHEMA, schema)
        self.record("get_chart_type_schema", schema, {"chart_type": spec.get("chart_type"),
                                                     "fields": sorted(spec.get("schema", {}).get("properties", {}))})
        if spec.get("chart_type") != schema["chart_type"] or not spec.get("schema"):
            raise ValueError("未能确认 Superset 的图表参数，已停止生成链接。")
        payload = tools.build_local_report_chart_preview_input(selection, plan)
        payload["config"].update(show_value=True, y_axis={"title": "退费笔数" if "count" in req.metrics else "关联率（%）"})
        preview = await self.call(tools.GENERATE_EXPLORE_LINK, payload)
        url = preview.get("url") or preview.get("explore_url")
        self.record("generate_explore_link", payload, {"url": url})
        if not url:
            raise ValueError("未能从 Superset 获得图表预览链接。")
        self.state["publish_result"] = PublishArtifacts(explore_url=url)
        return "已生成可在 Superset 打开的图表预览，未保存新看板。"
