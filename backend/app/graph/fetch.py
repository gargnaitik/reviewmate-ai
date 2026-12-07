"""fetch_pr: load the PR and its changed files through the GitHub MCP server."""

import re

from app.graph.state import ChangedFile, PullRequest, ReviewState
from app.mcp_client import call_tool

PR_URL = re.compile(r"^https?://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)/?(?:[?#].*)?$")
PAGE_SIZE = 100
MAX_PAGES = 3  # 300 files is far past anything we'd review


def parse_pr_url(url: str) -> tuple[str, str, int]:
    m = PR_URL.match(url.strip())
    if not m:
        raise ValueError(f"Not a GitHub pull request URL: {url!r} (expected https://github.com/owner/repo/pull/123)")
    return m.group(1), m.group(2), int(m.group(3))


async def fetch_pr(state: ReviewState) -> dict:
    try:
        owner, repo, number = parse_pr_url(state.pr_url)
    except ValueError as e:
        return {"blocked": True, "block_reason": str(e)}

    ref = {"owner": owner, "repo": repo, "pullNumber": number}
    meta = await call_tool("pull_request_read", {"method": "get", **ref}, agent="fetch")
    if not isinstance(meta, dict) or "number" not in meta:
        return {"blocked": True, "block_reason": f"Couldn't load that pull request: {str(meta)[:200]}"}

    raw_files: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        batch = await call_tool("pull_request_read", {"method": "get_files", **ref, "page": page, "perPage": PAGE_SIZE},
                                agent="fetch")
        if not isinstance(batch, list):
            break
        raw_files.extend(batch)
        if len(batch) < PAGE_SIZE:
            break

    pr = PullRequest(
        owner=owner,
        repo=repo,
        number=number,
        title=meta.get("title") or "",
        body=meta.get("body") or "",
        author=(meta.get("user") or {}).get("login", ""),
        url=meta.get("html_url") or state.pr_url,
        head_sha=(meta.get("head") or {}).get("sha", ""),
        base_ref=(meta.get("base") or {}).get("ref", ""),
        head_ref=(meta.get("head") or {}).get("ref", ""),
    )
    files = [
        ChangedFile(
            path=f["filename"],
            status=f.get("status", "modified"),
            additions=f.get("additions", 0),
            deletions=f.get("deletions", 0),
            patch=f.get("patch"),
        )
        for f in raw_files
    ]
    # CI is extra context, never a reason to fail the review.
    update: dict = {"pr": pr, "files": files}
    if pr.head_sha:
        try:
            update["ci"] = await call_tool("get_ci_results", {"owner": owner, "repo": repo, "sha": pr.head_sha},
                                            agent="fetch")
        except Exception as e:  # noqa: BLE001
            update["errors"] = [f"CI results unavailable ({type(e).__name__})"]
    return update
