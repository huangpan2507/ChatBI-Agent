#!/usr/bin/env python3
"""测试 create_virtual_dataset 的权限门控（通过 call_tool 转发）。

目的
----
同事那侧给 gamma 的 Superset 账户开通了"写数据集"能力。本脚本验证：
- 权限已开通 -> create_virtual_dataset 成功，返回 id / dataset_id + 列信息
- 权限未开通 -> 返回 Permission denied: can_write on Dataset

它不依赖 LLM，也不需要 OPENAI_API_KEY，只读 MCP 相关的 .env 配置。

用法
----
    cd ChatBI-Agent
    python test_create_virtual_dataset_perm.py

流程
----
1. 连接 Superset MCP server（streamable_http，走 trust_env 代理）。
2. list_databases 搜到目标库 Doris医保QA，取 database_id。
3. call_tool -> create_virtual_dataset，传该 SQL。
4. 打印原始返回，判定：成功 / 权限拒绝 / 其他错误。
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
from typing import Any

import httpx
from langchain_mcp_adapters.client import MultiServerMCPClient

# 复用项目的 .env 加载与结果归一化，避免重复实现
from chatbi_demo_agent.config import _load_dotenv  # noqa: E402
from chatbi_demo_agent.mcp_adapter import SupersetMcpAdapter  # noqa: E402

# 目标库（同事那侧）与要注册的 SQL。dataset_name 加时间戳避免同名冲突。
TARGET_DB_HINTS = ("QA", "医保QA")
DATASET_NAME = "权限测试_跨表机构模态统计_" + dt.datetime.now().strftime("%m%d%H%M%S")

SQL = """SELECT organ.organ_code AS hospital_code,
       organ.organ_name AS hospital_name,
       organ.organ_level AS hospital_level,
       CASE WHEN organ_level LIKE '%三级%' THEN '三级医院' WHEN organ_level LIKE '%二级%' THEN '二级医院'ELSE '基层医院' END AS hospital_level_ji,
       organ.province_name AS province_name,
       organ.city_name AS city_name,
       organ.area_name AS area_name,
       organ.city_code AS city_id,
       organ.area_code AS area_id,
       organ.longitude AS longitude,
       organ.latitude AS latitude,
       organ.union_code AS union_code,
       organ.union_name AS union_name,
       modality.chk_modality_std AS chk_modality,
       modality.type AS modality_type,
       case when modality.chk_modality_std = 'CT' THEN 'CT'
            when modality.chk_modality_std in ('MRI','MR') THEN 'MR'
            when modality.chk_modality_std = 'DR' THEN 'DR'
       else '其它' end AS modality,
       stat.process_dt,
       stat.study_cnt,
       stat.report_cnt,
       stat.apply_cnt,
       stat.series_cnt,
       stat.image_cnt,
       stat.s3log_image_size,
       stat.s3log_image_cnt
FROM dws.dws_dmc_org_modality_hi stat
INNER JOIN dim.dim_main_medical_organ_da organ
ON stat.organ_code = organ.organ_code
LEFT JOIN dim.dim_modality_std_mapping modality
ON stat.chk_modality = modality.chk_modality"""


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


def _pick_database(databases: list[dict[str, Any]]) -> dict[str, Any] | None:
    for db in databases:
        name = str(db.get("database_name", ""))
        if any(hint in name for hint in TARGET_DB_HINTS):
            return db
    return None


def _verdict(result: dict[str, Any]) -> None:
    """把归一化结果翻译成人话：成功 / 权限拒绝 / 其他错误。"""
    text = json.dumps(result, ensure_ascii=False)

    if "Permission denied" in text or result.get("permission_denied") is True:
        print("\n❌ 权限未开通：仍被拒绝 create_virtual_dataset")
        print("   -> 说明 gamma 账户还没拿到 can_write on Dataset")
        return

    dataset_id = result.get("id") or result.get("dataset_id")
    if dataset_id is not None:
        print(f"\n✅ 权限已开通：虚拟数据集创建成功，id={dataset_id}")
        print("   -> 说明权限门控生效：开通后可写")
        cols = result.get("columns")
        if isinstance(cols, list):
            # 该服务的 columns 可能是字符串数组，也可能是 {column_name} 对象数组
            names = [c.get("column_name") if isinstance(c, dict) else c for c in cols]
            print(f"   列（{len(names)}）：{names}")
        print(f"   请提醒同事这是测试数据集，可删除：{DATASET_NAME}")
        return

    if result.get("error") or result.get("error_type"):
        print("\n⚠️ 调用返回错误（非权限问题，可能是 SQL/schema/库名）：")
        print("   " + text[:800])
        return

    print("\n❓ 未识别的返回，原始内容如下：")
    print("   " + text[:800])


async def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    _load_dotenv(os.path.join(here, ".env"))

    url = os.environ.get("SUPERSET_MCP_URL", "https://superset.example.com/mcp").strip()
    server_name = os.environ.get("SUPERSET_MCP_SERVER_NAME", "superset").strip() or "superset"
    headers_raw = os.environ.get("SUPERSET_MCP_HEADERS_JSON", "{}").strip() or "{}"
    headers = json.loads(headers_raw)

    print(f"MCP URL: {url}")
    print(f"目标库匹配关键字: {TARGET_DB_HINTS}")
    print(f"待创建数据集名: {DATASET_NAME}\n")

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
    tools_by_name = {tool.name: tool for tool in tools}
    print(f"直接暴露的 tools: {sorted(tools_by_name)}")

    if "call_tool" not in tools_by_name:
        print("\n本服务未暴露 call_tool，无法按 call_tool 方式转发；请检查服务模式。")
        return 1

    call_tool = tools_by_name["call_tool"]

    # 1) 发现目标库，拿 database_id
    print("\n[1/2] list_databases 搜索目标库 ...")
    raw = await call_tool.ainvoke(
        {"name": "list_databases", "arguments": {"request": {"page": 1, "page_size": 100}}}
    )
    dbs_result = SupersetMcpAdapter._normalize_result(raw)
    databases = dbs_result.get("databases") or []
    print(f"   共发现 {len(databases)} 个库：{[d.get('database_name') for d in databases]}")

    target = _pick_database(databases)
    if not target:
        print("\n未匹配到 Doris医保QA。请确认同事那侧已挂载该库，或调整 TARGET_DB_HINTS。")
        return 1

    database_id = target.get("id")
    print(f"   命中：{target.get('database_name')} (id={database_id}, backend={target.get('backend')})")

    # 2) 调用 create_virtual_dataset —— 权限测试核心
    print("\n[2/2] call_tool -> create_virtual_dataset ...")
    payload = {"database_id": database_id, "dataset_name": DATASET_NAME, "sql": SQL}
    raw = await call_tool.ainvoke({"name": "create_virtual_dataset", "arguments": {"request": payload}})
    result = SupersetMcpAdapter._normalize_result(raw)

    print("\n--- create_virtual_dataset 原始返回（节选）---")
    print(json.dumps(result, ensure_ascii=False, indent=2)[:1500])

    _verdict(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

