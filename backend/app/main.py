"""ReviewMate API.

    POST /reviews                 start a review of a PR URL; returns its id at once (202)
    POST /reviews/auto            same, for the GitHub Action: token-protected, one review per commit
    GET  /reviews/{id}            status, progress, comments to approve, result (poll this)
    POST /reviews/{id}/resume     approve / edit / reject each suggested comment
    POST /reviews/{id}/continue   pick up a run that was cut off (restart, failed post)
    GET  /reviews/{id}/questions  the Q&A about one suggested comment (?comment_id=)
    POST /reviews/{id}/questions  ask about one suggested comment (read-only, rate-limited)
    GET  /health

A review takes 15-60s, so runs happen in background tasks. The source of truth
for every review is its Postgres checkpoint, not this process's memory, which
is why a review paused for approval survives a restart.
"""

import asyncio
import hmac
import logging
import re
import uuid
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from langgraph.types import Command
from pydantic import BaseModel, Field

from app.checkpointer import postgres_checkpointer
from app.config import get_settings
from app.explain import Thread, ThreadStore
from app.explain import answer as explain_answer
from app.graph.approval import validate_decisions
from app.graph.build import build_graph
from app.graph.fetch import parse_pr_url
from app.graph.state import ResumeDecision, ReviewState
from app.ratelimit import RateLimiter, client_ip

log = logging.getLogger("reviewmate.api")

Status = Literal["running", "awaiting_approval", "posted", "rejected", "no_comments",
                 "blocked", "failed", "stalled"]

STAGES = {"fetch_pr": "Reading the pull request", "guard_input": "Checking input", "planner": "Planning",
          "review_file": "Reviewing files", "collect_reviews": "Reviewing files",
          "verify_file": "Verifying findings", "guard_output": "Checking output",
          "human_approval": "Waiting for approval", "poster": "Posting to GitHub"}


class CreateReview(BaseModel):
    pr_url: str = Field(min_length=20, max_length=300, examples=["https://github.com/owner/repo/pull/1"])


class AutoReview(BaseModel):
    pr_url: str = Field(min_length=20, max_length=300)
    head_sha: str = Field(pattern=r"^[0-9a-f]{40}$", description="The commit the Action was triggered for")


# Review ids for the Action are derived from PR + commit, so a re-run (or a
# duplicate webhook) for the same commit finds the existing review.
AUTO_NAMESPACE = uuid.UUID("5d3c7a52-6a64-4c1f-9f0e-1b7f3c2a9e41")


def auto_review_id(owner: str, repo: str, number: int, sha: str) -> str:
    return str(uuid.uuid5(AUTO_NAMESPACE, f"{owner}/{repo}#{number}@{sha}".lower()))


class ReviewView(BaseModel):
    id: str
    status: Status
    stage: str | None = None
    error: str | None = None
    approval: dict[str, Any] | None = None  # the interrupt payload, when awaiting approval
    review: dict[str, Any] | None = None


class Runner:
    """Tracks background runs in *this* process. Only used to say "running" and to
    stop double-starts; everything durable is in the checkpoint."""

    def __init__(self) -> None:
        self.tasks: dict[str, asyncio.Task] = {}
        self.failures: dict[str, str] = {}
        self.locks: dict[str, asyncio.Lock] = {}

    def lock(self, rid: str) -> asyncio.Lock:
        return self.locks.setdefault(rid, asyncio.Lock())

    def is_running(self, rid: str) -> bool:
        t = self.tasks.get(rid)
        return t is not None and not t.done()

    def start(self, rid: str, coro) -> None:
        self.failures.pop(rid, None)

        async def run() -> None:
            try:
                await coro
            except Exception as e:  # noqa: BLE001
                log.exception("run %s failed", rid)
                self.failures[rid] = f"{type(e).__name__}: {e}"[:500]

        self.tasks[rid] = asyncio.create_task(run())


def config_for(rid: str) -> dict:
    # run_name/metadata show up in LangSmith, so a trace can be found by review id
    return {"configurable": {"thread_id": rid, "enforce_allowlist": True}, "recursion_limit": 60,
            "run_name": "review", "metadata": {"thread_id": rid}, "tags": ["api"]}


@asynccontextmanager
async def lifespan(app: FastAPI):
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    s = get_settings()
    async with postgres_checkpointer(s.database_url) as saver:
        app.state.graph = build_graph(checkpointer=saver, approval=True)
        app.state.runner = Runner()
        app.state.limiter = RateLimiter(s.reviews_per_ip, s.reviews_window_s, s.reviews_per_day)
        app.state.ask_limiter = RateLimiter(s.questions_per_ip, s.questions_window_s, s.questions_per_day,
                                            what="questions")
        app.state.threads = ThreadStore()
        yield
        for t in app.state.runner.tasks.values():
            t.cancel()


app = FastAPI(title="ReviewMate AI", version="0.3.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in get_settings().cors_origins.split(",") if o.strip()],
                   allow_methods=["GET", "POST"], allow_headers=["Content-Type"])


def summarize(state: ReviewState) -> dict[str, Any]:
    """What the UI needs; leaves out bulky fields (patches, contexts)."""
    pr = state.pr
    verdicts = {k: sum(v.verdict == k for v in state.verdicts) for k in ("confirmed", "uncertain", "refuted")}
    return {
        "pr_url": state.pr_url,
        "pr": pr.model_dump(include={"owner", "repo", "number", "title", "author", "head_sha"}) if pr else None,
        "files": [f.path for f in state.files],
        "reviewed": state.reviewed,
        "skipped": [s.model_dump() for s in state.skipped],
        "ci_state": (state.ci or {}).get("state"),
        "findings": len(state.findings),
        "comments": len(state.comments),
        "verdicts": verdicts,
        "tokens": state.tokens_in + state.tokens_out,
        "decisions": [d.model_dump() for d in state.decisions],
        "posted": state.posted.model_dump() if state.posted else None,
        "errors": state.errors,
        "guard_log": state.guard_log,
        "injection_flags": [f.model_dump() for f in state.injection_flags],
        "verify_skipped": state.verify_skipped,
    }


async def load(rid: str) -> tuple[Status, ReviewView, ReviewState | None]:
    graph, runner = app.state.graph, app.state.runner
    snap = await graph.aget_state(config_for(rid))
    if not snap.values:
        if runner.is_running(rid):
            return "running", ReviewView(id=rid, status="running", stage=STAGES["fetch_pr"]), None
        raise HTTPException(404, "review not found")

    state = ReviewState.model_validate(snap.values)
    stage = STAGES.get(snap.next[0]) if snap.next else None
    approval = None
    if runner.is_running(rid):
        status: Status = "running"
    elif snap.interrupts:
        status, approval = "awaiting_approval", snap.interrupts[0].value
    elif snap.next:  # work left but nobody running it: crashed, or the server restarted mid-run
        status = "failed" if rid in runner.failures else "stalled"
    elif state.blocked:
        status = "blocked"
    elif state.posted:
        status = "posted"
    elif state.approval_status == "rejected":
        status = "rejected"
    elif state.approval_status == "nothing_to_post":
        status = "no_comments"
    else:
        status = "failed"

    err = runner.failures.get(rid) or state.post_error
    if status == "blocked":
        err = state.block_reason
    return status, ReviewView(id=rid, status=status, stage=stage if status == "running" else None,
                              error=err, approval=approval, review=summarize(state)), state


@app.post("/reviews", status_code=202, response_model=ReviewView)
async def create_review(body: CreateReview, request: Request) -> ReviewView:
    try:
        owner, repo, _ = parse_pr_url(body.pr_url)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    allowed = get_settings().allowed_repo_set
    if allowed and f"{owner}/{repo}".lower() not in allowed:
        raise HTTPException(403, f"{owner}/{repo} isn't enabled on this demo. Allowed: {', '.join(sorted(allowed))}")
    app.state.limiter.check(client_ip(request))
    rid = str(uuid.uuid4())
    app.state.runner.start(rid, app.state.graph.ainvoke({"pr_url": body.pr_url.strip()}, config_for(rid)))
    return ReviewView(id=rid, status="running", stage=STAGES["fetch_pr"])


@app.post("/reviews/auto", status_code=202, response_model=ReviewView)
async def auto_review(body: AutoReview, response: Response, authorization: str = Header(default="")) -> ReviewView:
    """Called by the ReviewMate GitHub Action when a PR is opened or updated.
    Starts (or returns) the review for that commit; a person still approves
    every comment in the UI before anything is posted."""
    expected = get_settings().action_token
    if not expected:
        raise HTTPException(503, "Automatic reviews are not enabled on this server (ACTION_TOKEN unset).")
    token = re.sub(r"(?i)^bearer\s+", "", authorization.strip())
    if not hmac.compare_digest(token.encode(), expected.encode()):
        raise HTTPException(401, "Bad or missing token.")
    try:
        owner, repo, number = parse_pr_url(body.pr_url)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    allowed = get_settings().allowed_repo_set
    if f"{owner}/{repo}".lower() not in allowed:
        raise HTTPException(403, f"{owner}/{repo} isn't in ALLOWED_REPOS.")

    rid = auto_review_id(owner, repo, number, body.head_sha)
    runner = app.state.runner
    async with runner.lock(rid):
        try:
            _, view, _ = await load(rid)
            response.status_code = 200  # already started for this commit
            return view
        except HTTPException as e:
            if e.status_code != 404:
                raise
        app.state.limiter.check_day()
        runner.start(rid, app.state.graph.ainvoke({"pr_url": body.pr_url.strip()}, config_for(rid)))
    return ReviewView(id=rid, status="running", stage=STAGES["fetch_pr"])


@app.get("/reviews/{rid}", response_model=ReviewView)
async def get_review(rid: str) -> ReviewView:
    return (await load(rid))[1]


@app.post("/reviews/{rid}/resume", status_code=202, response_model=ReviewView)
async def resume_review(rid: str, decision: ResumeDecision) -> ReviewView:
    runner = app.state.runner
    # The lock + status check is what stops a double-click from resuming (and posting) twice.
    async with runner.lock(rid):
        status, view, state = await load(rid)
        if status != "awaiting_approval" or state is None:
            raise HTTPException(409, f"review is {status}, not awaiting approval")
        try:
            validate_decisions(state, decision.model_dump())  # clean 422 now instead of a failed run
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
        runner.start(rid, app.state.graph.ainvoke(Command(resume=decision.model_dump(mode="json")), config_for(rid)))
    return ReviewView(id=rid, status="running", stage=STAGES["poster"], review=view.review)


@app.post("/reviews/{rid}/continue", status_code=202, response_model=ReviewView)
async def continue_review(rid: str) -> ReviewView:
    """Durable execution: a run cut off mid-way restarts from its last checkpoint,
    re-running only the unfinished steps (the poster is idempotent)."""
    runner = app.state.runner
    async with runner.lock(rid):
        status, view, _ = await load(rid)
        if status not in ("stalled", "failed"):
            raise HTTPException(409, f"review is {status}; nothing to continue")
        runner.start(rid, app.state.graph.ainvoke(None, config_for(rid)))
    return ReviewView(id=rid, status="running", review=view.review)


class Question(BaseModel):
    comment_id: str = Field(min_length=1, max_length=300)
    question: str = Field(min_length=2, max_length=500)


async def comment_for(rid: str, cid: str):
    status, _, state = await load(rid)
    if state is None or status == "running":
        raise HTTPException(409, "The review is still running; ask once its comments are ready.")
    f = next((c for c in state.comments if c.id == cid), None)
    if f is None:
        raise HTTPException(404, "No such comment in this review.")
    return state, f


def thread_view(rid: str, cid: str) -> Thread:
    turns = app.state.threads.get(rid, cid)
    return Thread(comment_id=cid, turns=turns, remaining=max(0, get_settings().questions_per_comment - len(turns)))


@app.get("/reviews/{rid}/questions", response_model=Thread)
async def get_questions(rid: str, comment_id: str) -> Thread:
    await comment_for(rid, comment_id)
    return thread_view(rid, comment_id)


@app.post("/reviews/{rid}/questions", response_model=Thread)
async def ask_question(rid: str, body: Question, request: Request) -> Thread:
    """Ask about one suggested comment. Read-only: nothing is posted or changed."""
    state, f = await comment_for(rid, body.comment_id)
    async with app.state.runner.lock(f"{rid}|questions|{f.id}"):  # so two quick asks can't pass the cap
        history = app.state.threads.get(rid, f.id)
        cap = get_settings().questions_per_comment
        if len(history) >= cap:
            raise HTTPException(429, f"That's the limit of {cap} questions for this comment.")
        app.state.ask_limiter.check(client_ip(request))
        try:
            turn = await explain_answer(state, f, body.question.strip(), history)
        except Exception as e:  # noqa: BLE001
            log.warning("question about %s/%s failed: %s", rid, f.id, str(e)[:200])
            raise HTTPException(502, "Couldn't get an answer right now; try again in a minute.") from e
        app.state.threads.add(rid, f.id, turn)
    return thread_view(rid, f.id)


@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}
