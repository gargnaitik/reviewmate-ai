"""Repo context MCP server: lets reviewers see code beyond the diff.

A diff shows 3 lines around each change; most real bugs need the whole function,
or the definition of something the change calls. Tools work on the PR's head
commit (exact sha), checked out shallowly and cached.

Run alone:  uv run python -m repo_context.server   (port 8011, /mcp)
"""

from typing import Annotated

from pydantic import Field

from common import make_server, serve
from repo_context import repo as rc

mcp = make_server(
    "repo_context",
    default_port=8011,
    instructions="Read files and search code (definitions, references) at an exact commit of a GitHub repository.",
)

Owner = Annotated[str, Field(description="Repository owner, e.g. 'pallets'")]
Repo = Annotated[str, Field(description="Repository name, e.g. 'click'")]
Sha = Annotated[str, Field(description="Full 40-character commit sha (the PR's head sha)")]
MAX_SPAN = 400


@mcp.tool()
async def read_file(owner: Owner, repo: Repo, sha: Sha,
                    path: Annotated[str, Field(description="File path relative to the repo root")],
                    start_line: Annotated[int, Field(ge=1)] = 1,
                    end_line: Annotated[int, Field(ge=1)] = 200) -> dict:
    """Read a line range of a file at a commit, with line numbers. At most 400 lines per call."""
    root = await rc.checkout(owner, repo, sha)
    p = rc.safe_path(root, path)
    if not p.is_file():
        raise ValueError(f"no such file at this commit: {path}")
    lines = rc.read_lines(p)
    end = min(end_line, start_line + MAX_SPAN - 1, len(lines))
    return {"path": path, "start_line": start_line, "end_line": end, "total_lines": len(lines),
            "code": rc.number(lines[start_line - 1:end], start_line)}


@mcp.tool()
async def find_definitions(owner: Owner, repo: Repo, sha: Sha,
                           symbol: Annotated[str, Field(description="Identifier: function, class, constant or variable name")],
                           max_results: Annotated[int, Field(ge=1, le=10)] = 5) -> list[dict]:
    """Find where a symbol is defined (Python, JS/TS, Go and other C-like languages); returns each definition's code."""
    root = await rc.checkout(owner, repo, sha)
    return rc.find_definitions(root, symbol, max_results)


@mcp.tool()
async def find_references(owner: Owner, repo: Repo, sha: Sha,
                          symbol: Annotated[str, Field(description="Identifier to search for as a whole word")],
                          max_results: Annotated[int, Field(ge=1, le=50)] = 20) -> list[dict]:
    """Find lines that use a symbol (whole-word match) across the repository's code files."""
    root = await rc.checkout(owner, repo, sha)
    return rc.find_references(root, symbol, max_results)


if __name__ == "__main__":
    serve({"": mcp}, default_port=8011)
