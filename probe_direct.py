#!/usr/bin/env python3
"""直连 JSON-RPC 探测 6 个工具的真实输入 schema + 调用返回。

绕开 MultiServerMCPClient（其完整握手在 APISIX 网关上间歇 502），
改用与 debug_mcp_connect.py 相同的直接 POST 方式：服务无状态，
每个 tools/call 可独立发送，响应为 SSE（event: message\\ndata: {json}）。

目标工具：list_databases / list_datasets / list_charts / list_dashboards
          / get_dataset_info / get_chart_type_schema
"""
from __future__ import annotations

import asyncio
import itertools
import json
import os
from typing import Any

import httpx

from chatbi_demo_agent.config import _load_dotenv  # noqa: E402

URL = os.environ.get("SUPERSET_MCP_URL", "https://superset.example.com/mcp")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_direct_result.json")
_id = itertools.count(1)

HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}


def _parse_sse(text: str) -> Any:
    """从 SSE 响应里取出最后一个 data: JSON。"""
    payload: Any = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            raw = line[len("data:"):].strip()
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                continue
    return payload


def _unwrap(rpc_result: Any) -> Any:
    """把 JSON-RPC result 里的 content[].text（JSON 字符串）解出来。"""
    if not isinstance(rpc_result, dict):
        return rpc_result
    result = rpc_result.get("result", rpc_result)
    # 结构化优先
    if isinstance(result, dict) and "structuredContent" in result:
        return result["structuredContent"]
    content = result.get("content") if isinstance(result, dict) else None
    if isinstance(content, list):
        texts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                t = item.get("text", "")
                try:
                    texts.append(json.loads(t))
                except json.JSONDecodeError:
                    texts.append(t)
        if len(texts) == 1:
            return texts[0]
        return texts
    return result


async def _rpc(client: httpx.AsyncClient, method: str, params: dict[str, Any]) -> Any:
    body = {"jsonrpc": "2.0", "id": next(_id), "method": method, "params": params}
    resp = await client.post(URL, json=body)
    resp.raise_for_status()
    return _parse_sse(resp.text)


async def call_tool(client: httpx.AsyncClient, name: str, arguments: dict[str, Any]) -> Any:
    rpc = await _rpc(client, "tools/call", {"name": name, "arguments": arguments})
    return _unwrap(rpc)


TARGET_TOOLS = [
    "list_databases", "list_datasets", "list_charts",
    "list_dashboards", "get_dataset_info", "get_chart_type_schema",
]


async def main() -> int:
    _load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
    timeout = httpx.Timeout(30.0, read=30.0)

    async with httpx.AsyncClient(headers=HEADERS, timeout=timeout, trust_env=True, follow_redirects=True) as client:
        # 1) 抓 inputSchema：search_tools 返回工具定义（含 inputSchema）
        schema_by_name: dict[str, Any] = {}
        for query in ("list dataset chart dashboard database", "get_dataset_info", "get_chart_type_schema"):
            defs = await call_tool(client, "search_tools", {"query": query})
            items = defs if isinstance(defs, list) else defs.get("tools", []) if isinstance(defs, dict) else []
            for item in items:
                if isinstance(item, dict) and item.get("name") in TARGET_TOOLS:
                    schema_by_name.setdefault(item["name"], item)
        print(f"抓到 schema 的工具：{sorted(schema_by_name)}")

        # 2) 真实调用
        results: dict[str, Any] = {}

        results["list_databases"] = {
            "empty": await call_tool(client, "list_databases", {"request": {}}),
            "search_QA": await call_tool(client, "list_databases", {"request": {"search": "QA", "page": 1, "page_size": 5}}),
        }
        results["list_datasets"] = {
            "empty": await call_tool(client, "list_datasets", {"request": {}}),
            "search_study": await call_tool(client, "list_datasets", {"request": {"search": "study", "page": 1, "page_size": 5}}),
            "select_cols": await call_tool(client, "list_datasets", {"request": {
                "page": 1, "page_size": 5,
                "select_columns": ["id", "table_name", "database_name", "schema", "changed_on"],
                "order_column": "changed_on", "order_direction": "desc"}}),
        }
        results["list_charts"] = {
            "empty": await call_tool(client, "list_charts", {"request": {}}),
            "page_desc": await call_tool(client, "list_charts", {"request": {"page": 1, "page_size": 5, "order_column": "id", "order_direction": "desc"}}),
        }
        results["list_dashboards"] = {
            "empty": await call_tool(client, "list_dashboards", {"request": {}}),
            "page": await call_tool(client, "list_dashboards", {"request": {"page": 1, "page_size": 5}}),
        }
        results["get_dataset_info"] = {
            "id_1": await call_tool(client, "get_dataset_info", {"request": {"identifier": 1}}),
            "missing": await call_tool(client, "get_dataset_info", {"request": {"identifier": 99999}}),
        }
        results["get_chart_type_schema"] = {}
        for ct in ("xy", "pie", "table", "big_number"):
            results["get_chart_type_schema"][ct] = await call_tool(
                client, "get_chart_type_schema", {"chart_type": ct, "include_examples": True})

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"schemas": schema_by_name, "results": results}, f, ensure_ascii=False, indent=2)

    print(f"\n写入 {OUT}\n")
    for name, r in results.items():
        k = next(iter(r))
        print(f"  {name} [{k}]: {str(r[k])[:180]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
