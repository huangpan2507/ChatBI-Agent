from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
from urllib.parse import urlparse

import httpx


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Debug MCP connectivity from Python")
    parser.add_argument("--url", default=os.environ.get("SUPERSET_MCP_URL", "https://superset.example.com/mcp"))
    parser.add_argument("--timeout", type=float, default=15.0)
    parser.add_argument("--trust-env", dest="trust_env", action="store_true")
    parser.add_argument("--no-trust-env", dest="trust_env", action="store_false")
    parser.set_defaults(trust_env=True)
    return parser


def print_proxy_env() -> None:
    print("Proxy env:")
    for key in (
        "http_proxy",
        "https_proxy",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "all_proxy",
        "NO_PROXY",
        "no_proxy",
    ):
        print(f"  {key}={os.environ.get(key, '')}")


def socket_probe(url: str, timeout: float) -> None:
    parsed = urlparse(url)
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if not host:
        raise ValueError(f"Could not parse host from URL: {url}")

    print(f"Socket probe -> {host}:{port} (timeout={timeout}s)")
    with socket.create_connection((host, port), timeout=timeout):
        print("  socket: connected")


async def httpx_post_probe(url: str, timeout: float, trust_env: bool) -> None:
    payload = {
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {
            "name": "search_tools",
            "arguments": {"query": "dashboard"},
        },
    }
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }

    print(f"httpx POST probe -> trust_env={trust_env}, timeout={timeout}s")
    timeout_config = httpx.Timeout(timeout, read=timeout)
    async with httpx.AsyncClient(
        headers=headers,
        timeout=timeout_config,
        trust_env=trust_env,
        follow_redirects=True,
    ) as client:
        response = await client.post(url, json=payload)
        print(f"  status={response.status_code}")
        print(f"  content-type={response.headers.get('content-type', '')}")
        text = response.text[:1000]
        print(f"  body={text}")


async def httpx_stream_probe(url: str, timeout: float, trust_env: bool) -> None:
    payload = {
        "jsonrpc": "2.0",
        "id": 3,
        "method": "tools/call",
        "params": {
            "name": "search_tools",
            "arguments": {"query": "dashboard"},
        },
    }
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }

    print(f"httpx STREAM probe -> trust_env={trust_env}, timeout={timeout}s")
    timeout_config = httpx.Timeout(timeout, read=timeout)
    async with httpx.AsyncClient(
        headers=headers,
        timeout=timeout_config,
        trust_env=trust_env,
        follow_redirects=True,
    ) as client:
        async with client.stream("POST", url, json=payload) as response:
            print(f"  status={response.status_code}")
            print(f"  content-type={response.headers.get('content-type', '')}")
            first_chunk = ""
            async for chunk in response.aiter_text():
                if chunk:
                    first_chunk = chunk[:1000]
                    break
            print(f"  first_chunk={first_chunk}")


async def main() -> int:
    args = build_parser().parse_args()
    print(f"URL: {args.url}")
    print_proxy_env()

    try:
        socket_probe(args.url, args.timeout)
    except Exception as exc:
        print(f"  socket_error={type(exc).__name__}: {exc}")

    try:
        await httpx_post_probe(args.url, args.timeout, args.trust_env)
    except Exception as exc:
        print(f"  post_error={type(exc).__name__}: {exc}")

    try:
        await httpx_stream_probe(args.url, args.timeout, args.trust_env)
    except Exception as exc:
        print(f"  stream_error={type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
