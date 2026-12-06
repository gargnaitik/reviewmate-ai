"""Day 1 gate: one command reviews a real PR and prints its comments.

    uv run python -m app.cli https://github.com/owner/repo/pull/123
"""

import argparse
import asyncio
import logging
import time

from app.config import get_settings
from app.diff import annotate
from app.graph.build import build_graph
from app.graph.state import SEVERITY_ORDER, ReviewState


def render(s: ReviewState, seconds: float) -> str:
    if s.blocked:
        return f"BLOCKED: {s.block_reason}"
    out: list[str] = []
    pr = s.pr
    if pr:
        out.append(f"\n=== {pr.owner}/{pr.repo}#{pr.number}: {pr.title} (by {pr.author}) ===")
    out.append(f"Reviewed {len(s.reviewed)} file(s), skipped {len(s.skipped)}.")
    for sk in s.skipped:
        out.append(f"  skip  {sk.path}  ({sk.reason})")

    if s.ci:
        out.append(f"CI: {s.ci.get('state')} ({len(s.ci.get('checks', []))} checks)")

    commentable = {f.path: set(annotate(f.patch or "")[1]) for f in s.files}
    kept = {f.id for f in s.comments}
    # Kept comments first, refuted ones after so you can see what the verifier removed.
    findings = sorted(s.findings, key=lambda f: (f.id not in kept, SEVERITY_ORDER[f.severity], f.path, f.line))
    if not findings:
        out.append("\nNo problems found.")
    for f in findings:
        warn = "" if f.line in commentable.get(f.path, set()) else "  [line not in diff]"
        v = s.verdict_for(f.id)
        tag = f" · {v.verdict.upper()}" if v else ""
        out.append(f"\n[{f.severity.upper()} · {f.category} · conf {f.confidence:.2f}{tag}] {f.path}:{f.line}{warn}")
        out.append(f"  {f.title}")
        if f.id in kept:
            out.append(f"  {f.explanation}")
            if f.suggestion:
                out.append(f"  Fix: {f.suggestion}")
        if v:
            out.append(f"  Verifier: {v.reason}")
    if s.errors:
        out.append("\nERRORS  " + "; ".join(s.errors))
    out.append(f"\n{len(s.comments)} comment(s) kept of {len(s.findings)} found · {seconds:.1f}s · "
               f"tokens in {s.tokens_in:,} / out {s.tokens_out:,}")
    return "\n".join(out)


async def main(url: str) -> None:
    graph = build_graph()
    config = {"max_concurrency": get_settings().review_concurrency, "recursion_limit": 50}
    t0 = time.perf_counter()
    result = await graph.ainvoke({"pr_url": url}, config)
    print(render(ReviewState.model_validate(result), time.perf_counter() - t0))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Review a GitHub pull request from the command line")
    p.add_argument("url", help="https://github.com/owner/repo/pull/123")
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO if a.verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    asyncio.run(main(a.url))
