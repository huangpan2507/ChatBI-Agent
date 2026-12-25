from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Dict


def _load_dotenv(path: str) -> None:
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value


_HERE = os.path.dirname(os.path.abspath(__file__))
_load_dotenv(os.path.join(os.path.dirname(_HERE), ".env"))


def _parse_bool(raw: str | None, default: bool) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_headers(raw: str | None) -> Dict[str, str]:
    if not raw:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("SUPERSET_MCP_HEADERS_JSON must be a JSON object")
    return {str(key): str(value) for key, value in data.items()}


@dataclass(frozen=True)
class DemoAgentConfig:
    openai_api_key: str
    openai_model: str
    openai_base_url: str | None
    openai_reasoning_effort: str | None
    openai_use_responses_api: bool | None
    openai_store: bool | None
    superset_mcp_url: str
    superset_mcp_server_name: str = "superset"
    superset_mcp_headers: Dict[str, str] = field(default_factory=dict)
    superset_mcp_trust_env: bool = True
    superset_mcp_timeout: timedelta = timedelta(seconds=30)
    superset_mcp_sse_read_timeout: timedelta = timedelta(minutes=5)
    read_only: bool = False
    auto_publish: bool = False
    preview_limit: int = 100
    request_timeout_seconds: int = 30
    sql_fix_max_attempts: int = 3
    # Second-step filter resolution: when reusing a registered dataset, pull the
    # real DISTINCT values of each filtered column (via execute_sql) and map the
    # user's value onto them (exact / synonym / subsumption) instead of trusting
    # it blindly. Disabled -> filters pass through as-is.
    resolve_filters: bool = True
    distinct_sample_limit: int = 200
    # Explicit binding prevents the imaging templates from guessing a production database.
    imaging_database_id: int | None = None
    imaging_schema: str | None = None
    imaging_dataset_id: int | None = None
    imaging_explore_database_id: int | None = None
    data_agent_release: str | None = None
    data_agent_database: str | None = None

    @classmethod
    def from_env(cls) -> "DemoAgentConfig":
        api_key = os.environ.get("OPENAI_API_KEY", "").strip()
        superset_mcp_url = os.environ.get("SUPERSET_MCP_URL", "").strip()

        return cls(
            openai_api_key=api_key,
            openai_model=os.environ.get("OPENAI_MODEL", "gpt-4.1-mini").strip(),
            openai_base_url=(os.environ.get("OPENAI_BASE_URL") or "").strip() or None,
            openai_reasoning_effort=(os.environ.get("OPENAI_REASONING_EFFORT") or "").strip() or None,
            openai_use_responses_api=_parse_bool(os.environ.get("OPENAI_USE_RESPONSES_API"), default=True)
            if os.environ.get("OPENAI_USE_RESPONSES_API") is not None
            else None,
            openai_store=_parse_bool(os.environ.get("OPENAI_STORE"), default=True)
            if os.environ.get("OPENAI_STORE") is not None
            else None,
            superset_mcp_url=superset_mcp_url,
            superset_mcp_server_name=os.environ.get("SUPERSET_MCP_SERVER_NAME", "superset").strip() or "superset",
            superset_mcp_headers=_parse_headers(os.environ.get("SUPERSET_MCP_HEADERS_JSON")),
            superset_mcp_trust_env=_parse_bool(os.environ.get("SUPERSET_MCP_TRUST_ENV"), default=True),
            superset_mcp_timeout=timedelta(seconds=float(os.environ.get("SUPERSET_MCP_TIMEOUT_SECONDS", "30"))),
            superset_mcp_sse_read_timeout=timedelta(
                seconds=float(os.environ.get("SUPERSET_MCP_SSE_READ_TIMEOUT_SECONDS", str(60 * 5)))
            ),
            read_only=_parse_bool(os.environ.get("DEMO_READ_ONLY"), default=False),
            auto_publish=_parse_bool(os.environ.get("DEMO_AUTO_PUBLISH"), default=False),
            preview_limit=int(os.environ.get("DEMO_PREVIEW_LIMIT", "100")),
            request_timeout_seconds=int(os.environ.get("DEMO_REQUEST_TIMEOUT_SECONDS", "30")),
            sql_fix_max_attempts=int(os.environ.get("DEMO_SQL_FIX_MAX_ATTEMPTS", "3")),
            resolve_filters=_parse_bool(os.environ.get("DEMO_RESOLVE_FILTERS"), default=True),
            distinct_sample_limit=int(os.environ.get("DEMO_DISTINCT_SAMPLE_LIMIT", "200")),
            imaging_database_id=int(os.environ["IMAGING_DATABASE_ID"]) if os.getenv("IMAGING_DATABASE_ID") else None,
            imaging_schema=os.getenv("IMAGING_SCHEMA") or None,
            imaging_dataset_id=int(os.environ["IMAGING_DATASET_ID"]) if os.getenv("IMAGING_DATASET_ID") else None,
            imaging_explore_database_id=int(os.getenv("IMAGING_EXPLORE_DATABASE_ID") or 0) or None,
            data_agent_release=os.getenv("DATA_AGENT_RELEASE") or None,
            data_agent_database=os.getenv("DATA_AGENT_DATABASE") or None,
        )
