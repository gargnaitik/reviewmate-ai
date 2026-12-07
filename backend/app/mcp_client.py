"""MultiServerMCPClient config: the backend's only route to GitHub and other tools.

Day 1 connects the official GitHub MCP server (hosted by GitHub, streamable HTTP).
Two headers limit what the agent can even see:
* X-MCP-Toolsets: only the pull_requests and repos tool groups are exposed;
* X-MCP-Readonly: write tools (comment, merge, push) are not offered at all.
Posting approved comments gets its own write-enabled client (call_write_tool),
used only by the poster node, so no reviewer can ever call a write tool.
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
_write_tools: dict[str, BaseTool] | None = None
_lock = asyncio.Lock()

# The only write tools the backend ever loads, and only the poster calls them.
WRITE_TOOLS = {"pull_request_review_write", "add_comment_to_pending_review"}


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


# Tool guard: which read tools each agent may call. Anything else is refused
# before it reaches a server, so a prompt-injected reviewer can't wander off
# (and write tools aren't even loaded on this client, see call_write_tool).
AGENT_TOOLS: dict[str, set[str]] = {
    "fetch": {"pull_request_read", "get_ci_results"},
    "reviewer": {"read_file", "find_definitions", "find_references"},
    "poster": {"pull_request_read"},
}
JSON_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def check_args(name: str, schema: Any, args: dict[str, Any]) -> None:
    """Validate arguments against the tool's own JSON schema (as advertised by
    its MCP server): required fields present, no unknown fields, right types."""
    if not isinstance(schema, dict):
        return
    props: dict = schema.get("properties") or {}
    if missing := [k for k in schema.get("required", []) if k not in args]:
        raise ValueError(f"{name}: missing argument(s) {missing}")
    if props and (unknown := [k for k in args if k not in props]):
        raise ValueError(f"{name}: unknown argument(s) {unknown}")
    for k, v in args.items():
        want = JSON_TYPES.get((props.get(k) or {}).get("type"))
        if want and (not isinstance(v, want) or (want is int and isinstance(v, bool))):
            raise ValueError(f"{name}: argument {k!r} should be {props[k]['type']}, got {type(v).__name__}")


async def call_tool(name: str, args: dict[str, Any], *, agent: str) -> Any:
    if name not in AGENT_TOOLS.get(agent, set()):
        raise PermissionError(f"agent {agent!r} may not call {name!r}")
    tools = await load_mcp_tools()
    if name not in tools:
        raise RuntimeError(f"MCP tool {name!r} not available (have: {sorted(tools)})")
    check_args(name, tools[name].args_schema, args)
    return parse_result(await tools[name].ainvoke(args))


async def call_write_tool(name: str, args: dict[str, Any]) -> Any:
    """GitHub write access, for the poster node only. A separate client without
    the read-only header, limited to the pull_requests toolset, and filtered
    down to WRITE_TOOLS so even this client can't merge, push or close."""
    global _write_tools
    if name not in WRITE_TOOLS:
        raise PermissionError(f"write tool {name!r} is not allowed")
    async with _lock:
        if _write_tools is None:
            client = MultiServerMCPClient({"github_write": {
                "url": get_settings().github_mcp_url,
                "transport": "streamable_http",
                "headers": {"Authorization": f"Bearer {github_token()}", "X-MCP-Toolsets": "pull_requests"},
            }}, handle_tool_errors=False)
            _write_tools = {t.name: t for t in await client.get_tools() if t.name in WRITE_TOOLS}
    if name not in _write_tools:
        raise RuntimeError(f"GitHub MCP server did not offer {name!r}")
    return parse_result(await _write_tools[name].ainvoke(args))


def reset() -> None:
    global _tools, _write_tools
    _tools = None
    _write_tools = None
