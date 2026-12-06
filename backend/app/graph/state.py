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


# ---------------------------------------------------------------- state
class ReviewFileTask(BaseModel):
    """Input to one parallel reviewer (sent with Send)."""

    pr: PullRequest
    file: ChangedFile


class ReviewState(BaseModel):
    pr_url: str
    pr: PullRequest | None = None
    files: list[ChangedFile] = Field(default_factory=list)  # files the planner chose
    skipped: list[SkippedFile] = Field(default_factory=list)

    findings: Annotated[list[Finding], operator.add] = Field(default_factory=list)
    reviewed: Annotated[list[str], operator.add] = Field(default_factory=list)
    tokens_in: Annotated[int, operator.add] = 0
    tokens_out: Annotated[int, operator.add] = 0
    errors: Annotated[list[str], operator.add] = Field(default_factory=list)

    blocked: bool = False
    block_reason: str | None = None
    guard_log: Annotated[list[str], operator.add] = Field(default_factory=list)


# Classes the Postgres checkpointer may rebuild from stored data (Day 3).
STATE_CLASSES = [PullRequest, ChangedFile, SkippedFile, ReviewerFinding, Finding, ReviewState]
