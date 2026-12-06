"""Run both self-written MCP servers in one process:

    /repo_context/mcp   /ci_results/mcp   /health

They stay two separate MCP servers (own tools, own code, each runnable alone via
`python -m <name>.server`). One process on a free tier = one cold start.
"""

from ci_results.server import mcp as ci_results
from common import serve
from repo_context.server import mcp as repo_context

if __name__ == "__main__":
    serve({"repo_context": repo_context, "ci_results": ci_results}, default_port=8010)
