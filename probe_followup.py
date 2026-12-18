#!/usr/bin/env python3
"""补探：用真实 dataset id 测 get_dataset_info，并 dump 各工具输出字段结构。"""
from __future__ import annotations

import asyncio
import json
import os

import httpx

from chatbi_demo_agent.config import _load_dotenv  # noqa: E402
from probe_direct import HEADERS, URL, call_tool  # 复用直连逻辑


async def main() -> int:
    _load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
    timeout = httpx.Timeout(30.0, read=30.0)
    out = {}
    async with httpx.AsyncClient(headers=HEADERS, timeout=timeout, trust_env=True, follow_redirects=True) as client:
        # 找一个真实数据集 id
        ds = await call_tool(client, "list_datasets", {"request": {"page": 1, "page_size": 3}})
        first_id = ds["datasets"][0]["id"]
        print("用真实数据集 id =", first_id, ds["datasets"][0]["table_name"])
        out["real_id"] = first_id
        out["get_dataset_info_real"] = await call_tool(client, "get_dataset_info", {"request": {"identifier": first_id}})
        out["get_dataset_info_missing"] = await call_tool(client, "get_dataset_info", {"request": {"identifier": 99999}})
        out["get_dataset_info_no_identifier"] = await call_tool(client, "get_dataset_info", {"request": {}})

    with open("probe_followup_result.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)

    info = out["get_dataset_info_real"]
    print("\n=== get_dataset_info 顶层字段 ===")
    print(sorted(info.keys()) if isinstance(info, dict) else type(info))
    if isinstance(info, dict):
        cols = info.get("columns", [])
        print(f"columns 数量={len(cols)}，首列={cols[0] if cols else None}")
        print(f"metrics={info.get('metrics')}")
        print(f"is_virtual={info.get('is_virtual')}, database_id={info.get('database_id')}, sql前80={str(info.get('sql'))[:80]}")
    print("\nmissing 返回：", out["get_dataset_info_missing"])
    print("no_identifier 返回：", str(out["get_dataset_info_no_identifier"])[:200])
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
