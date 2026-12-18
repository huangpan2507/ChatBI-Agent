#!/usr/bin/env python3
"""抓取 6 个工具的真实输入 schema + 真实调用返回，用于补全文档。

目标工具：list_databases / list_datasets / list_charts / list_dashboards
          / get_dataset_info / get_chart_type_schema

产出：把每个工具的
  - inputSchema（来自 search_tools 的工具定义，判定必选/可选的权威来源）
  - 真实调用返回（归一化后）
写入 probe_list_tools_result.json，并在 stdout 打印摘要。
"""
from __future__ import annotations

import asyncio
import json
import os
from typing import Any

import httpx
from langchain_mcp_adapters.client import MultiServerMCPClient

from chatbi_demo_agent.config import _load_dotenv  # noqa: E402
from chatbi_demo_agent.mcp_adapter import SupersetMcpAdapter  # noqa: E402

TARGET_TOOLS = [
    "list_databases",
    "list_datasets",
    "list_charts",
    "list_dashboards",
    "get_dataset_info",
    "get_chart_type_schema",
]

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_list_tools_result.json")


def _httpx_client_factory(
    headers: dict[str, str] | None = None,
    timeout: httpx.Timeout | None = None,
    auth: httpx.Auth | None = None,
) -> httpx.AsyncClient:
    kwargs: dict[str, Any] = {"follow_redirects": True, "trust_env": True}
    if timeout is not None:
        kwargs["timeout"] = timeout
    if headers is not None:
        kwargs["headers"] = headers
    if auth is not None:
        kwargs["auth"] = auth
    return httpx.AsyncClient(**kwargs)


async def _call(call_tool, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    raw = await call_tool.ainvoke({"name": name, "arguments": arguments})
    return SupersetMcpAdapter._normalize_result(raw)


async def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    _load_dotenv(os.path.join(here, ".env"))

    url = os.environ.get("SUPERSET_MCP_URL", "https://superset.example.com/mcp").strip()
    server_name = os.environ.get("SUPERSET_MCP_SERVER_NAME", "superset").strip() or "superset"
    headers_raw = os.environ.get("SUPERSET_MCP_HEADERS_JSON", "{}").strip() or "{}"
    headers = json.loads(headers_raw)

    client = MultiServerMCPClient(
        {
            server_name: {
                "transport": "streamable_http",
                "url": url,
                "headers": headers,
                "httpx_client_factory": _httpx_client_factory,
            }
        }
    )
    tools = await client.get_tools()
    tools_by_name = {t.name: t for t in tools}
    call_tool = tools_by_name["call_tool"]

    # 1) 抓所有目标工具的 inputSchema（从 search_tools）
    raw_search = await tools_by_name["search_tools"].ainvoke({"query": "list dataset chart dashboard"})
    search_result = SupersetMcpAdapter._normalize_result(raw_search)
    # search_tools 可能再返回一次完整列表，逐个名字查
    schema_by_name: dict[str, Any] = {}
    for item in SupersetMcpAdapter._extract_tool_definitions(search_result):
        name = item.get("name")
        if name in TARGET_TOOLS:
            schema_by_name[name] = item

    # 对漏掉的工具再补一次精确搜索
    for tool_name in TARGET_TOOLS:
        if tool_name not in schema_by_name:
            raw2 = await tools_by_name["search_tools"].ainvoke({"query": tool_name})
            r2 = SupersetMcpAdapter._normalize_result(raw2)
            for item in SupersetMcpAdapter._extract_tool_definitions(r2):
                if item.get("name") == tool_name:
                    schema_by_name[tool_name] = item
                    break

    print(f"找到 inputSchema 的工具：{sorted(schema_by_name)}")

    # 2) 真实调用
    results: dict[str, Any] = {}

    # list_databases：空请求 + page/page_size
    results["list_databases"] = {
        "call_empty": await _call(call_tool, "list_databases", {"request": {}}),
        "call_with_page": await _call(call_tool, "list_databases", {"request": {"page": 1, "page_size": 5}}),
        "call_search": await _call(call_tool, "list_databases", {"request": {"search": "QA", "page": 1, "page_size": 5}}),
    }

    # list_datasets：空 + 搜索
    results["list_datasets"] = {
        "call_empty": await _call(call_tool, "list_datasets", {"request": {}}),
        "call_search": await _call(call_tool, "list_datasets", {"request": {"search": "study", "page": 1, "page_size": 5}}),
        "call_select_cols": await _call(call_tool, "list_datasets", {"request": {
            "page": 1, "page_size": 5,
            "select_columns": ["id", "table_name", "database_name", "schema", "is_virtual", "changed_on"],
            "order_column": "changed_on", "order_direction": "desc"
        }}),
    }

    # list_charts：空 + 按 id 排序（可能 0 条，至少看 schema 响应格式）
    results["list_charts"] = {
        "call_empty": await _call(call_tool, "list_charts", {"request": {}}),
        "call_with_page": await _call(call_tool, "list_charts", {"request": {"page": 1, "page_size": 5, "order_column": "id", "order_direction": "desc"}}),
    }

    # list_dashboards：空
    results["list_dashboards"] = {
        "call_empty": await _call(call_tool, "list_dashboards", {"request": {}}),
        "call_with_page": await _call(call_tool, "list_dashboards", {"request": {"page": 1, "page_size": 5}}),
    }

    # get_dataset_info：用 id=1（dwd_dp_study_info）
    results["get_dataset_info"] = {
        "call_id_1": await _call(call_tool, "get_dataset_info", {"request": {"identifier": 1}}),
        "call_missing": await _call(call_tool, "get_dataset_info", {"request": {"identifier": 99999}}),
    }

    # get_chart_type_schema：不用 request 包装；测试 xy / pie / table / big_number
    results["get_chart_type_schema"] = {}
    for ct in ("xy", "pie", "table", "big_number"):
        raw = await call_tool.ainvoke({
            "name": "get_chart_type_schema",
            "arguments": {"chart_type": ct, "include_examples": True}
        })
        results["get_chart_type_schema"][ct] = SupersetMcpAdapter._normalize_result(raw)

    # 3) 组合输出
    output = {
        "schemas": schema_by_name,
        "results": results,
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"\n结果已写入 {OUT}")
    for name, r in results.items():
        first_key = next(iter(r))
        first_val = r[first_key]
        print(f"  {name}: {str(first_val)[:200]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
