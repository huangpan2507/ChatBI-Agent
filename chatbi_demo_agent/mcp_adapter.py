from __future__ import annotations

import json
from typing import Any

import httpx
from langchain_mcp_adapters.client import MultiServerMCPClient

from .config import DemoAgentConfig
from .models import ToolTrace


class SupersetMcpAdapter:
    SEARCHES = ({}, {"query": "dataset sql chart dashboard"})

    def __init__(
        self,
        server_name: str,
        client: MultiServerMCPClient,
        tools_by_name: dict[str, Any],
        discovered_tool_names: set[str] | None = None,
        flat_tools: set[str] | None = None,
    ) -> None:
        self._server_name = server_name
        self._client = client
        self._tools_by_name = tools_by_name
        self._discovered_tool_names = discovered_tool_names or set()
        self._flat_tools = flat_tools or set()
        self.search_results = []

    @property
    def discovery(self) -> dict[str, Any]:
        gateway = {"search_tools", "call_tool"} <= self._tools_by_name.keys()
        return {"mode": "gateway" if gateway else "direct",
                "tools/list": sorted(self._tools_by_name),
                "search_tools": [r["input"] for r in self.search_results] if gateway else [],
                "available": sorted(self._available_tool_names())}

    @classmethod
    async def create(cls, config: DemoAgentConfig, *, searches=None) -> "SupersetMcpAdapter":
        def _httpx_client_factory(
            headers: dict[str, str] | None = None,
            timeout: httpx.Timeout | None = None,
            auth: httpx.Auth | None = None,
        ) -> httpx.AsyncClient:
            kwargs: dict[str, Any] = {
                "follow_redirects": True,
                "trust_env": config.superset_mcp_trust_env,
            }
            if timeout is not None:
                kwargs["timeout"] = timeout
            if headers is not None:
                kwargs["headers"] = headers
            if auth is not None:
                kwargs["auth"] = auth
            return httpx.AsyncClient(**kwargs)

        client = MultiServerMCPClient(
            {
                config.superset_mcp_server_name: {
                    "transport": "streamable_http",
                    "url": config.superset_mcp_url,
                    "headers": config.superset_mcp_headers,
                    "timeout": config.superset_mcp_timeout,
                    "sse_read_timeout": config.superset_mcp_sse_read_timeout,
                    "httpx_client_factory": _httpx_client_factory,
                }
            }
        )
        tools = await client.get_tools()
        tools_by_name = {tool.name: tool for tool in tools}
        discovered_tool_names: set[str] = set()
        flat_tools: set[str] = set()
        results = []
        if "search_tools" in tools_by_name and "call_tool" in tools_by_name:
            for payload in searches or cls.SEARCHES:
                raw_result = await tools_by_name["search_tools"].ainvoke(payload)
                definitions = cls._normalize_result(raw_result)
                found = cls._extract_tool_definitions(definitions)
                results.append({"input": payload, "output": [i["name"] for i in found]})
                for item in found:
                    name = item.get("name")
                    if isinstance(name, str):
                        discovered_tool_names.add(name)
                        props = (item.get("inputSchema") or {}).get("properties", {})
                        if props and "request" not in props:
                            flat_tools.add(name)
        adapter = cls(config.superset_mcp_server_name, client, tools_by_name, discovered_tool_names, flat_tools)
        adapter.search_results = results
        return adapter

    def has_any_tool(self, tool_names: tuple[str, ...]) -> bool:
        return (
            any(tool_name in self._tools_by_name or tool_name in self._discovered_tool_names for tool_name in tool_names)
            or "call_tool" in self._tools_by_name
        )

    def first_available_tool_name(self, tool_names: tuple[str, ...]) -> str:
        return self._first_available_tool(tool_names)

    async def invoke_first_available(self, tool_names: tuple[str, ...], payload: dict[str, Any]) -> tuple[dict[str, Any], ToolTrace]:
        tool_name = self._first_available_tool(tool_names)
        return await self._invoke(tool_name, payload)

    async def _invoke(self, tool_name: str, payload: dict[str, Any]) -> tuple[dict[str, Any], ToolTrace]:
        if tool_name in self._tools_by_name:
            tool = self._tools_by_name[tool_name]
            wrapped = "request" in getattr(tool, "args", {}) and "request" not in payload
            raw_result = await tool.ainvoke({"request": payload} if wrapped else payload)
        elif "call_tool" in self._tools_by_name:
            arguments = payload if tool_name in self._flat_tools else {"request": payload}
            raw_result = await self._tools_by_name["call_tool"].ainvoke(
                {"name": tool_name, "arguments": arguments}
            )
        else:
            available = ", ".join(sorted(self._available_tool_names()))
            raise KeyError(f"Tool '{tool_name}' is not available. Known tools: {available}")

        normalized = self._normalize_result(raw_result)
        trace = ToolTrace(
            tool_name=tool_name,
            payload=payload,
            response_excerpt=str(normalized)[:500],
        )
        return normalized, trace

    def _first_available_tool(self, tool_names: tuple[str, ...]) -> str:
        available_tool_names = self._available_tool_names()
        for tool_name in tool_names:
            if tool_name in available_tool_names:
                return tool_name
        if "call_tool" in self._tools_by_name and tool_names:
            return tool_names[0]
        available = ", ".join(sorted(available_tool_names))
        expected = ", ".join(tool_names)
        raise KeyError(f"None of the expected MCP tools were found. Expected one of: {expected}. Available tools: {available}")

    def _available_tool_names(self) -> set[str]:
        return set(self._tools_by_name) | set(self._discovered_tool_names)

    @staticmethod
    def _extract_tool_definitions(definitions: dict[str, Any]) -> list[dict[str, Any]]:
        candidates = []
        for key in ("tools", "items", "content"):
            value = definitions.get(key)
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, dict) and isinstance(item.get("name"), str):
                        candidates.append(item)
                    elif isinstance(item, list):
                        for nested in item:
                            if isinstance(nested, dict) and isinstance(nested.get("name"), str):
                                candidates.append(nested)
        return candidates

    @classmethod
    def _normalize_result(cls, raw_result: Any) -> dict[str, Any]:
        if isinstance(raw_result, dict):
            return raw_result
        structured_content = getattr(raw_result, "structured_content", None)
        if isinstance(structured_content, dict):
            return structured_content
        content = getattr(raw_result, "content", None)
        if content is not None:
            return cls._normalize_result(content)
        if isinstance(raw_result, list):
            parsed_items: list[Any] = []
            text_chunks: list[str] = []
            for item in raw_result:
                if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                    text = item["text"].strip()
                    text_chunks.append(text)
                    try:
                        parsed_items.append(json.loads(text))
                    except json.JSONDecodeError:
                        parsed_items.append(text)
                else:
                    parsed_items.append(item)
            if len(parsed_items) == 1:
                parsed = parsed_items[0]
                if isinstance(parsed, dict):
                    return parsed
                if isinstance(parsed, list):
                    return {"tools": parsed}
                return {"content": text_chunks[0] if text_chunks else str(parsed)}
            return {"items": parsed_items, "content": text_chunks}
        if isinstance(raw_result, str):
            stripped = raw_result.strip()
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                return {"content": raw_result}
            if isinstance(parsed, dict):
                return parsed
            if isinstance(parsed, list):
                return {"items": parsed}
            return {"value": parsed}
        return {"raw": str(raw_result)}
