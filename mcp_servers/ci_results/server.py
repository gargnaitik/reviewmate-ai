"""CI results MCP server: what the PR's own CI said about its head commit.

This is the free, safe stand-in for running the PR's tests ourselves: GitHub
Actions already ran them in an isolated runner, so we read the check runs, their
annotations and the failing part of the job log. No PR code runs on our server.

Run alone:  uv run python -m ci_results.server   (port 8012, /mcp)
Needs GITHUB_TOKEN for job logs (GitHub requires auth for logs even on public repos).
"""

import os
import re
from typing import Annotated

import httpx
from pydantic import Field

from common import USER_AGENT, TTLCache, make_server, serve

mcp = make_server(
    "ci_results",
    default_port=8012,
    instructions="Read CI check results, failure annotations and failing log lines for a commit on GitHub.",
)

API = "https://api.github.com"
OWNER_REPO = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
SHA = re.compile(r"^[0-9a-f]{40}$")
TIMESTAMP = re.compile(r"^\d{4}-\d\d-\d\dT[\d:.]+Z ")
FAILURE_LINE = re.compile(r"(FAILED|FAIL\b|Error|error:|ERROR|AssertionError|Traceback|assert |✕|✗|failed|exit code [1-9])")
MAX_FAILED_JOBS = 3
MAX_LOG_LINES = 60
_cache = TTLCache(ttl_s=300)  # only finished results are cached


def _client() -> httpx.AsyncClient:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT, "X-GitHub-Api-Version": "2022-11-28"}
    if token := os.getenv("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    return httpx.AsyncClient(base_url=API, headers=headers, timeout=30, follow_redirects=True)


def log_excerpt(log: str) -> str:
    """Keep the lines that explain a failure (plus one line of context each side), from the end."""
    lines = [TIMESTAMP.sub("", line) for line in log.splitlines()]
    keep: set[int] = set()
    for i, line in enumerate(lines):
        if FAILURE_LINE.search(line):
            keep.update({i - 1, i, i + 1})
    picked = [lines[i] for i in sorted(keep) if 0 <= i < len(lines)]
    if not picked:
        picked = lines[-20:]
    return "\n".join(picked[-MAX_LOG_LINES:])[-4000:]


def overall(runs: list[dict]) -> str:
    if not runs:
        return "none"
    if any(r["status"] != "completed" for r in runs):
        return "pending"
    bad = {"failure", "timed_out", "cancelled", "action_required", "startup_failure"}
    return "failure" if any(r["conclusion"] in bad for r in runs) else "success"


@mcp.tool()
async def get_ci_results(owner: Annotated[str, Field(description="Repository owner")],
                         repo: Annotated[str, Field(description="Repository name")],
                         sha: Annotated[str, Field(description="Full 40-character commit sha (the PR's head sha)")]) -> dict:
    """CI status for a commit: every check run, and for failed GitHub Actions jobs their annotations
    (file, line, message) and the failing lines of the job log."""
    if not (OWNER_REPO.match(owner) and OWNER_REPO.match(repo)) or not SHA.match(sha):
        raise ValueError("invalid owner, repo or sha (sha must be the full 40-character commit sha)")
    if cached := _cache.get((owner, repo, sha)):
        return cached

    async with _client() as c:
        r = await c.get(f"/repos/{owner}/{repo}/commits/{sha}/check-runs", params={"per_page": 100})
        r.raise_for_status()
        runs = r.json().get("check_runs", [])
        checks = [{"name": x["name"], "status": x["status"], "conclusion": x.get("conclusion"),
                   "url": x.get("html_url")} for x in runs]

        failures: list[dict] = []
        failed = [x for x in runs if x.get("conclusion") in {"failure", "timed_out"}][:MAX_FAILED_JOBS]
        for run in failed:
            item: dict = {"name": run["name"], "annotations": [], "log_excerpt": None}
            if run["output"].get("annotations_count"):
                a = await c.get(f"/repos/{owner}/{repo}/check-runs/{run['id']}/annotations")
                if a.is_success:
                    item["annotations"] = [{"path": x["path"], "line": x.get("start_line"), "level": x["annotation_level"],
                                            "message": (x.get("message") or "")[:500]} for x in a.json()[:20]]
            # For GitHub Actions, a check run's id is its job id, so the job log is one call away.
            if (run.get("app") or {}).get("slug") == "github-actions":
                lg = await c.get(f"/repos/{owner}/{repo}/actions/jobs/{run['id']}/logs")
                item["log_excerpt"] = log_excerpt(lg.text) if lg.is_success else f"(log unavailable: HTTP {lg.status_code})"
            failures.append(item)

    result = {"state": overall(runs), "checks": checks, "failures": failures}
    if result["state"] in {"success", "failure", "none"}:
        _cache.set((owner, repo, sha), result)
    return result


if __name__ == "__main__":
    serve({"": mcp}, default_port=8012)
