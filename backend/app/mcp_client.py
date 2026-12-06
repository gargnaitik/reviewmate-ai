"""MultiServerMCPClient config: the backend's only route to GitHub and other tools.

Day 1 connects the official GitHub MCP server (hosted by GitHub, streamable HTTP).
Two headers limit what the agent can even see:
* X-MCP-Toolsets: only the pull_requests and repos tool groups are exposed;
* X-MCP-Readonly: write tools (comment, merge, push) are not offered at all.
Posting approved comments (Day 3) gets its own write-enabled client, used only
by the poster node, so no reviewer can ever call a write tool.
"""

import asyncio
import json
import logging
import subprocess
from typing import Any

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from app.config import get_settings

log = logging.getLogger("reviewmate.mcp")

_tools: dict[str, BaseTool] | None = None
_lock = asyncio.Lock()


def github_token() -> str:
    token = get_settings().github_token
    if token:
        return token
    try:  # local dev: reuse the GitHub CLI login
        return subprocess.check_output(["gh", "auth", "token"], text=True, timeout=10).strip()
    except (OSError, subprocess.SubprocessError) as e:
        raise RuntimeError("No GitHub token: set GITHUB_TOKEN in backend/.env or run `gh auth login`.") from e


def server_config() -> dict[str, dict]:
    s = get_settings()
    ours = {"headers": {"Authorization": f"Bearer {s.mcp_auth_token}"}} if s.mcp_auth_token else {}
    return {
        "repo_context": {"url": s.repo_context_mcp_url, "transport": "streamable_http", **ours},
        "ci_results": {"url": s.ci_results_mcp_url, "transport": "streamable_http", **ours},
        "github": {
            "url": s.github_mcp_url,
            "transport": "streamable_http",
            "headers": {
                "Authorization": f"Bearer {github_token()}",
                "X-MCP-Toolsets": "pull_requests,repos",
                "X-MCP-Readonly": "true",
            },
        },
    }


async def load_mcp_tools() -> dict[str, BaseTool]:
    """Discover tools from every server once, then reuse them.

    handle_tool_errors=False: by default the adapter turns a tool error into
    normal-looking text output, so a failed call would look like data. We want it raised.
    """
    global _tools
    async with _lock:
        if _tools is None:
            client = MultiServerMCPClient(server_config(), handle_tool_errors=False)
            _tools = {t.name: t for t in await client.get_tools()}
            log.info("loaded MCP tools: %s", sorted(_tools))
    return _tools


def parse_result(result: Any) -> Any:
    """MCP tools return content blocks carrying JSON text. A tool that returns a
    list (ours, via FastMCP) sends one block per item, so several blocks = a list."""

    def load(text: str) -> Any:
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text

    if isinstance(result, list):
        texts = [b.get("text", "") for b in result if isinstance(b, dict) and b.get("type") == "text"]
        if len(texts) == 1:
            return load(texts[0])
        return [load(t) for t in texts]
    if isinstance(result, str):
        return load(result)
    return result


async def call_tool(name: str, args: dict[str, Any]) -> Any:
    tools = await load_mcp_tools()
    if name not in tools:
        raise RuntimeError(f"MCP tool {name!r} not available (have: {sorted(tools)})")
    return parse_result(await tools[name].ainvoke(args))


def reset() -> None:
    global _tools
    _tools = None
