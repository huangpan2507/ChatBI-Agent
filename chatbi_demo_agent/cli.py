from __future__ import annotations

import argparse
import asyncio
import json
from dataclasses import replace

from .config import DemoAgentConfig
from .workflow import DemoAgentWorkflow
from data_agent.evidence import VIEWS


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Preview-first ChatBI demo agent for a remote Superset MCP service")
    parser.add_argument("request", help="Natural-language BI request")
    parser.add_argument("--json", action="store_true", help="Print the full structured result as JSON")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--explore", action="store_true", help="Run read-only ontology exploration")
    mode.add_argument("--evidence-view", choices=VIEWS, help="Read a validated Data Agent teaching snapshot")
    parser.add_argument(
        "--read-only",
        action="store_true",
        help="Override DEMO_READ_ONLY for this run: stop at SQL + advisory chart plan, write nothing to Superset",
    )
    return parser


async def _run(args: argparse.Namespace) -> int:
    config = DemoAgentConfig.from_env()
    if args.read_only or args.explore or args.evidence_view:
        config = replace(config, read_only=True)
    workflow = DemoAgentWorkflow(config)
    if args.evidence_view:
        result = await workflow.run(args.request, evidence_view=args.evidence_view)
    elif args.explore:
        result = await workflow.run(args.request, explore=True)
    else:
        result = await workflow.run(args.request)
    if args.json:
        print(json.dumps(result.model_dump(by_alias=True), ensure_ascii=False, indent=2))
    else:
        print(result.final_message)
        if result.route == "report" and result.publish_result:
            print(result.publish_result.dashboard_url or result.publish_result.explore_url)
    return 0


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    raise SystemExit(asyncio.run(_run(args)))
