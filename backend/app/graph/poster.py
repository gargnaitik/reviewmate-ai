"""poster: publish the human-approved comments as one GitHub review.

Runs only after human_approval, only for approved or edited comments, and only
on repos in ALLOWED_REPOS. The review is always event=COMMENT: the bot never
approves or blocks a PR.

GitHub MCP has no "create review with comments" call, so posting is
create pending review -> add each inline comment -> submit. Two safeguards:
* idempotency: the review body carries a hidden marker with the run's
  thread_id. If a review with that marker already exists (an earlier attempt
  submitted, then crashed before checkpointing), nothing is posted again.
* a crash between steps leaves a pending review, which GitHub allows only one
  of per user and PR, so any stale pending review is deleted first.

A failure raises, so the run stops *before* this node is checkpointed as done;
POST /reviews/{id}/continue re-runs just this node.
"""

import logging

from langchain_core.runnables import RunnableConfig

from app.config import get_settings
from app.diff import annotate
from app.graph.approval import format_comment
from app.graph.state import PostedComment, PostResult, ReviewState
from app.mcp_client import call_tool, call_write_tool

log = logging.getLogger("reviewmate.poster")


def marker(thread_id: str) -> str:
    return f"<!-- reviewmate:{thread_id} -->"


def approved_comments(state: ReviewState) -> list[PostedComment]:
    by_id = {f.id: f for f in state.comments}  # cleaned by guard_output
    commentable = {f.path: set(annotate(f.patch or "")[1]) for f in state.files}
    out = []
    for d in state.decisions:
        if d.action == "reject" or d.finding_id not in by_id:
            continue
        f = by_id[d.finding_id]
        body = d.body.strip() if d.action == "edit" and d.body else format_comment(f)
        out.append(PostedComment(finding_id=f.id, path=f.path, line=f.line, body=body,
                                 inline=f.line in commentable.get(f.path, set())))
    return out


def review_body(comments: list[PostedComment], mark: str) -> str:
    n = len(comments)
    out = [f"**ReviewMate AI** · {n} comment{'s' if n != 1 else ''}, each approved by a human before posting."]
    loose = [c for c in comments if not c.inline]
    if loose:  # GitHub rejects inline comments on lines outside the diff
        out.append("\nComments on lines outside this diff:")
        out += [f"\n**`{c.path}:{c.line}`**\n\n{c.body}" for c in loose]
    out.append(f"\n{mark}")
    return "\n".join(out)


async def find_marked_review(pr, mark: str) -> dict | None:
    reviews = await call_tool("pull_request_read", {"method": "get_reviews", "owner": pr.owner,
                                                    "repo": pr.repo, "pullNumber": pr.number}, agent="poster")
    if isinstance(reviews, dict):
        reviews = [reviews]
    return next((r for r in reviews or [] if isinstance(r, dict) and mark in (r.get("body") or "")), None)


async def poster(state: ReviewState, config: RunnableConfig) -> dict:
    pr = state.pr
    if pr is None:
        return {}
    if f"{pr.owner}/{pr.repo}".lower() not in get_settings().allowed_repo_set:
        return {"post_error": f"{pr.owner}/{pr.repo} is not in ALLOWED_REPOS; nothing was posted"}

    comments = approved_comments(state)
    mark = marker(config.get("configurable", {}).get("thread_id", "local"))
    pr_url = f"https://github.com/{pr.owner}/{pr.repo}/pull/{pr.number}"

    if existing := await find_marked_review(pr, mark):
        log.info("review for %s already posted; not posting again", pr_url)
        return {"posted": PostResult(url=existing.get("html_url") or pr_url, comments=comments,
                                     already_posted=True)}

    ref = {"owner": pr.owner, "repo": pr.repo, "pullNumber": pr.number}
    try:
        await call_write_tool("pull_request_review_write", {**ref, "method": "delete_pending"})
    except Exception:  # noqa: BLE001  usually "no pending review", which is fine
        pass

    await call_write_tool("pull_request_review_write", {**ref, "method": "create", "commitID": pr.head_sha})
    try:
        for c in comments:
            if c.inline:
                await call_write_tool("add_comment_to_pending_review", {
                    **ref, "path": c.path, "line": c.line, "side": "RIGHT", "subjectType": "LINE", "body": c.body})
        await call_write_tool("pull_request_review_write", {
            **ref, "method": "submit_pending", "event": "COMMENT", "body": review_body(comments, mark)})
    except Exception:
        try:  # don't leave a half-built pending review behind
            await call_write_tool("pull_request_review_write", {**ref, "method": "delete_pending"})
        except Exception:  # noqa: BLE001
            pass
        raise

    posted = await find_marked_review(pr, mark)
    return {"posted": PostResult(url=(posted or {}).get("html_url") or pr_url, comments=comments)}
