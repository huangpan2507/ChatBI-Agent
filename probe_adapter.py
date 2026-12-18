"""Focused probe: call generate_chart through the project's OWN adapter
(the langchain-mcp-adapters transport), bypassing the LLM, and print the
FULL untruncated response. This isolates whether the earlier failure was a
transport-layer difference or a transient server error.

Usage:
    .venv/bin/python probe_adapter.py <dataset_id>
"""
from __future__ import annotations

import asyncio
import json
import sys

from chatbi_demo_agent.config import DemoAgentConfig
from chatbi_demo_agent.mcp_adapter import SupersetMcpAdapter
from chatbi_demo_agent.tool_contract import GENERATE_CHART


async def main() -> int:
    dataset_id = int(sys.argv[1]) if len(sys.argv) > 1 else 9
    config = DemoAgentConfig.from_env()
    adapter = await SupersetMcpAdapter.create(config)

    # Exact payload shape the workflow's publish step produces.
    payload = {
        "dataset_id": dataset_id,
        "chart_name": "probe_近七天检查模态趋势",
        "config": {
            "chart_type": "xy",
            "kind": "line",
            "y": [
                {"name": "study_cnt", "aggregate": "SUM", "label": "检查单数量"},
                {"name": "report_cnt", "aggregate": "SUM", "label": "报告单数量"},
            ],
            "row_limit": 10000,
            "x": {"name": "stat_date"},
            "group_by": [{"name": "chk_modality"}],
        },
        "save_chart": True,
    }

    resp, trace = await adapter.invoke_first_available((GENERATE_CHART,), payload)
    print("=== FULL normalized response ===")
    print(json.dumps(resp, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
