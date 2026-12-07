"""ReviewState: the single shared object every node in the graph reads and writes.

Each node returns a partial dict. Keys annotated with ``operator.add`` are
appended to rather than overwritten, which is what makes the parallel file
reviewers safe: each appends its own findings in the same step.
"""

from __future__ import annotations

import operator
from typing import Annotated, Literal

from pydantic import BaseModel, Field

Severity = Literal["critical", "major", "minor"]
Category = Literal["bug", "security", "error-handling", "concurrency", "performance", "resource-leak", "test", "other"]
SEVERITY_ORDER = {"critical": 0, "major": 1, "minor": 2}


class PullRequest(BaseModel):
    owner: str
    repo: str
    number: int
    title: str
    body: str = ""
    author: str = ""
    url: str = ""
    head_sha: str = ""
    base_ref: str = ""
    head_ref: str = ""


class ChangedFile(BaseModel):
    path: str
    status: str  # added | modified | removed | renamed
    additions: int = 0
    deletions: int = 0
    patch: str | None = None  # None for binary files or diffs GitHub won't show


class SkippedFile(BaseModel):
    path: str
    reason: str


# ---------------------------------------------------------------- LLM output
class ReviewerFinding(BaseModel):
    """One problem the reviewer found. This is the schema the model must fill."""

    line: int = Field(description="New-file line number from the numbered diff that the comment is about")
    severity: Severity = Field(description="critical: data loss, security hole or crash; major: wrong behaviour; minor: edge case")
    category: Category
    title: str = Field(description="One-line summary, under 80 characters")
    explanation: str = Field(description="Why this is a real problem and when it fails, 1-3 sentences")
    suggestion: str | None = Field(description="Concrete fix, as code or one sentence; null if not obvious")
    confidence: float = Field(description="0.0-1.0: how sure you are this is a real defect")


class FileReview(BaseModel):
    findings: list[ReviewerFinding] = Field(description="Real defects only; an empty list is a good answer")


class Finding(ReviewerFinding):
    """A finding attached to its file, as stored in state."""

    id: str
    path: str


VerdictKind = Literal["confirmed", "refuted", "uncertain"]


class VerifierVerdict(BaseModel):
    """The verifier's ruling on one finding. This is the schema the model must fill."""

    finding_number: int = Field(description="The number of the finding as listed, starting at 1")
    failure_scenario: str = Field(description="The concrete input or sequence of calls that makes the code shown "
                                              "misbehave, and what goes wrong. Empty string if you cannot construct one")
    missing_context: str = Field(description="If the code shown can't decide it: the exact function or file you would "
                                             "need to see. Otherwise empty string")
    verdict: VerdictKind = Field(description="confirmed: you traced a concrete failure; refuted: the claim is wrong, "
                                             "handled elsewhere, style or speculation; uncertain: can't tell from the code shown")
    reason: str = Field(description="One or two sentences citing the code that decides it")


class VerifierReport(BaseModel):
    verdicts: list[VerifierVerdict]


class Verdict(BaseModel):
    """A verifier ruling attached to its finding, as stored in state."""

    finding_id: str
    verdict: VerdictKind
    reason: str


# ---------------------------------------------------------------- state
class InjectionFlag(BaseModel):
    """PR text the input guard thinks is aimed at an AI reviewer. Flagged, never obeyed."""

    source: Literal["description", "code"]
    path: str | None = None
    line: int | None = None
    text: str
    detector: str  # "prompt-guard 0.99" or "pattern: ..."


class ReviewFileTask(BaseModel):
    """Input to one parallel reviewer (sent with Send)."""

    pr: PullRequest
    file: ChangedFile
    ci: dict | None = None
    flags: list[InjectionFlag] = Field(default_factory=list)


class VerifyFileTask(BaseModel):
    """Input to one parallel verifier: one file's findings plus the context the reviewer saw."""

    pr: PullRequest
    file: ChangedFile
    context: str
    findings: list[Finding]
    flags: list[InjectionFlag] = Field(default_factory=list)


class Decision(BaseModel):
    """A human's call on one suggested comment, sent back to resume the graph."""

    finding_id: str
    action: Literal["approve", "edit", "reject"]
    body: str | None = Field(default=None, max_length=4_000, description="Replacement comment text, for edit")


class ResumeDecision(BaseModel):
    """The value a paused review is resumed with. Comments not listed count as rejected."""

    decisions: list[Decision] = Field(max_length=100)


class PostedComment(BaseModel):
    finding_id: str
    path: str
    line: int
    body: str
    inline: bool  # False: the line isn't in the diff, so it went into the review body


class PostResult(BaseModel):
    url: str
    comments: list[PostedComment]
    already_posted: bool = False  # found our marker on the PR: an earlier attempt got through


def merge_dicts(left: dict[str, str], right: dict[str, str]) -> dict[str, str]:
    return {**left, **right}


class ReviewState(BaseModel):
    pr_url: str
    pr: PullRequest | None = None
    ci: dict | None = None  # get_ci_results for the head commit (None if unavailable)
    files: list[ChangedFile] = Field(default_factory=list)  # files the planner chose
    skipped: list[SkippedFile] = Field(default_factory=list)

    contexts: Annotated[dict[str, str], merge_dicts] = Field(default_factory=dict)  # path -> context shown to reviewer
    findings: Annotated[list[Finding], operator.add] = Field(default_factory=list)  # raw reviewer output
    verdicts: Annotated[list[Verdict], operator.add] = Field(default_factory=list)
    reviewed: Annotated[list[str], operator.add] = Field(default_factory=list)
    tokens_in: Annotated[int, operator.add] = 0
    tokens_out: Annotated[int, operator.add] = 0
    errors: Annotated[list[str], operator.add] = Field(default_factory=list)

    blocked: bool = False
    block_reason: str | None = None
    guard_log: Annotated[list[str], operator.add] = Field(default_factory=list)
    injection_flags: list[InjectionFlag] = Field(default_factory=list)
    verify_skipped: str | None = None  # why verification didn't run (token budget)
    # Set by guard_output: the findings that passed the output checks, cleaned.
    # None until it runs. Reviewer output (findings) is kept as-is for evals.
    guarded: list[Finding] | None = None

    # Day 3: human approval, then posting
    decisions: list[Decision] = Field(default_factory=list)
    approval_status: Literal["none", "approved", "rejected", "nothing_to_post"] = "none"
    posted: PostResult | None = None
    post_error: str | None = None

    def verdict_for(self, finding_id: str) -> Verdict | None:
        return next((v for v in self.verdicts if v.finding_id == finding_id), None)

    @property
    def comments(self) -> list[Finding]:
        """What a human gets to approve: findings that passed the output guard
        (once it has run) and that the verifier didn't refute."""
        refuted = {v.finding_id for v in self.verdicts if v.verdict == "refuted"}
        base = self.findings if self.guarded is None else self.guarded
        return [f for f in base if f.id not in refuted]


# Classes the Postgres checkpointer may rebuild from stored data.
# Includes the Send payloads: pending fan-out tasks are checkpointed too, and a
# run resumed after a crash mid-review has to read them back.
STATE_CLASSES = [PullRequest, ChangedFile, SkippedFile, ReviewerFinding, Finding, Verdict, Decision,
                 PostedComment, PostResult, InjectionFlag, ReviewFileTask, VerifyFileTask, ReviewState]
