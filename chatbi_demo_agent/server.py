"""FastAPI web shell around the existing DemoAgentWorkflow.

Design note: this module is a thin transport layer only. It does NOT touch the
workflow / models / tool_contract / mcp_adapter logic — it imports run() as-is,
turns the request into an HTTP call and the DemoAgentResult into JSON, and does
one presentation-layer fixup: rewriting Superset's container-internal URLs
(http://0.0.0.0:8080 ...) into a browser-reachable public base so links in the
UI are clickable. See SUPERSET_PUBLIC_BASE_URL below.
"""

from __future__ import annotations

import logging
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import DemoAgentConfig
from .workflow import DemoAgentWorkflow
from data_agent.evidence import View

_HERE = Path(__file__).resolve().parent
_STATIC_DIR = _HERE / "static"

# Superset (running in a container) hands back explore/chart/dashboard URLs
# rooted at its internal address, e.g. http://0.0.0.0:8080/explore/?slice_id=5.
# That host is unreachable from a browser. SUPERSET_PUBLIC_BASE_URL is the
# outward-facing Superset origin (login URL host), e.g. https://superset.example.com.
# We rewrite the internal origin(s) to it so the UI links open.
_INTERNAL_ORIGINS = [
    "http://0.0.0.0:8080",
    "https://0.0.0.0:8080",
    "http://127.0.0.1:8080",
    "http://localhost:8080",
]


def _public_base_url() -> str:
    return (os.environ.get("SUPERSET_PUBLIC_BASE_URL") or "").strip().rstrip("/")


def _normalize_path(path_and_query: str) -> str:
    """Fix the URL *path* for this Superset deployment.

    The MCP server returns explore links rooted at `/explore/?slice_id=...`,
    but this instance serves the SPA under a `/superset` prefix — so a bare
    `/explore/...` 404s while `/superset/explore/...` opens (verified against
    the live instance). Dashboard links already come back prefixed as
    `/superset/dashboard/<id>/`, so we only prepend the prefix when it's
    missing to avoid doubling it up (`/superset/superset/...`).
    """
    if path_and_query.startswith("/explore"):
        return "/superset" + path_and_query
    return path_and_query


def _rewrite_url(value: Any, public_base: str) -> Any:
    """Rewrite a single Superset internal URL to the browser-reachable origin,
    and normalize its path for this deployment. Non-str / non-matching values
    pass through untouched."""
    if not public_base or not isinstance(value, str):
        return value
    # The local MCP and the frontend dev server both use root-mounted Explore.
    for origin in ("http://localhost:8888", "http://localhost:9001"):
        if value.startswith(origin + "/"):
            return public_base + value[len(origin):]
    for origin in _INTERNAL_ORIGINS:
        if value.startswith(origin):
            return public_base + _normalize_path(value[len(origin):])
    return value


def _rewrite_urls_deep(obj: Any, public_base: str) -> Any:
    """Walk the serialized result and rewrite any string that looks like a
    Superset internal URL. Kept generic so it also catches URLs embedded in
    chart_preview / tool_traces, not just the publish_result fields."""
    if not public_base:
        return obj
    if isinstance(obj, dict):
        return {key: _rewrite_urls_deep(val, public_base) for key, val in obj.items()}
    if isinstance(obj, list):
        return [_rewrite_urls_deep(item, public_base) for item in obj]
    return _rewrite_url(obj, public_base)


class ChatRequest(BaseModel):
    request: str
    read_only: bool = False
    explore: bool = False
    evidence_view: View | None = None


app = FastAPI(title="ChatBI Demo Agent", description="Web shell for the Superset MCP demo agent")
logger = logging.getLogger(__name__)


def _root_exception(exc: BaseException) -> BaseException:
    """Unwrap AnyIO/asyncio ExceptionGroup errors to the actionable cause."""
    if isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        return _root_exception(exc.exceptions[0])
    return exc


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "live_imaging": bool(os.getenv("DATA_AGENT_DATABASE")),
        "superset_public_base_url": _public_base_url() or None,
    }


@app.post("/api/chat")
async def chat(payload: ChatRequest) -> JSONResponse:
    request_text = payload.request.strip()
    if not request_text:
        return JSONResponse(status_code=400, content={"error": "request is empty"})

    try:
        config = DemoAgentConfig.from_env()
    except ValueError as exc:
        # Missing OPENAI_API_KEY / SUPERSET_MCP_URL etc. — a config problem, not
        # a user error. Surface it clearly instead of a 500 stack trace.
        return JSONResponse(status_code=500, content={"error": f"配置错误: {exc}"})

    if payload.explore and payload.evidence_view:
        return JSONResponse(status_code=400, content={"error": "探索和证据回放不能同时使用"})
    if payload.read_only or payload.explore or payload.evidence_view:
        config = replace(config, read_only=True)

    workflow = DemoAgentWorkflow(config)
    try:
        if payload.evidence_view:
            result = await workflow.run(request_text, evidence_view=payload.evidence_view)
        elif payload.explore:
            result = await workflow.run(request_text, explore=True)
        else:
            result = await workflow.run(request_text)
    except Exception as exc:  # noqa: BLE001 - demo: never leak a raw 500 to the UI
        root = _root_exception(exc)
        logger.exception("chat request failed: %s", root)
        return JSONResponse(
            status_code=500,
            content={"error": "处理请求时出错，请稍后重试。", "detail": f"{type(root).__name__}: {root}"},
        )

    body = result.model_dump(by_alias=True)
    body = _rewrite_urls_deep(body, _public_base_url())
    return JSONResponse(content=body)


# Serve the single-page UI at the root. Mounted last so /api/* wins.
if _STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(_STATIC_DIR), html=True), name="static")
