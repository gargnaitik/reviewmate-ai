"""planner: decide which changed files are worth a reviewer's tokens.

Rules, not an LLM: they're free, instant and predictable, and the free Groq
token budget is better spent on the review itself. Skipped files are kept
with a reason so the UI and evals can show exactly what wasn't reviewed.
"""

import re
from pathlib import PurePosixPath

from langgraph.graph import END
from langgraph.types import Send

from app.config import get_settings
from app.graph.state import ChangedFile, ReviewFileTask, ReviewState, SkippedFile

LOCKFILES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "Pipfile.lock",
    "Cargo.lock", "go.sum", "composer.lock", "Gemfile.lock",
}
DOC_EXT = {".md", ".rst", ".txt", ".adoc"}
ASSET_EXT = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp", ".pdf", ".woff", ".woff2", ".ttf", ".lock"}
GENERATED = re.compile(r"(^|/)(dist|build|vendor|node_modules|__generated__|\.next)/|\.min\.(js|css)$|_pb2\.py$|\.snap$")


def skip_reason(f: ChangedFile, max_patch_chars: int) -> str | None:
    p = PurePosixPath(f.path)
    if f.status == "removed":
        return "file deleted"
    if p.name in LOCKFILES:
        return "lockfile"
    if GENERATED.search(f.path):
        return "generated or vendored"
    if p.suffix.lower() in ASSET_EXT:
        return "binary or asset"
    if p.suffix.lower() in DOC_EXT or p.name in {"LICENSE", "CHANGELOG", "CHANGES"}:
        return "documentation"
    if not f.patch:
        return "no diff available (binary or too large for GitHub)"
    if len(f.patch) > max_patch_chars:
        return f"diff too large ({len(f.patch):,} chars)"
    return None


def planner(state: ReviewState) -> dict:
    s = get_settings()
    keep: list[ChangedFile] = []
    skipped: list[SkippedFile] = []
    for f in state.files:
        if reason := skip_reason(f, s.max_patch_chars):
            skipped.append(SkippedFile(path=f.path, reason=reason))
        else:
            keep.append(f)
    keep.sort(key=lambda f: f.additions + f.deletions, reverse=True)  # biggest changes carry the most risk
    for f in keep[s.max_files:]:
        skipped.append(SkippedFile(path=f.path, reason=f"over the {s.max_files}-file limit"))
    chosen, spent = [], 0
    for f in keep[: s.max_files]:
        cost = estimate_tokens(f)
        if chosen and spent + cost > s.max_review_tokens:
            skipped.append(SkippedFile(path=f.path, reason=f"over the {s.max_review_tokens:,}-token budget"))
            continue
        chosen.append(f)
        spent += cost
    return {"files": chosen, "skipped": skipped}


def estimate_tokens(f: ChangedFile) -> int:
    """Rough tokens to review and verify one file: the numbered diff, ~10k chars
    of context and the prompt, sent twice (reviewer, verifier), ~4 chars a token."""
    return 2 * ((len(f.patch or "") * 5 // 4 + 12_000) // 4)


def route_to_reviewers(state: ReviewState) -> list[Send] | str:
    """Fan out: one reviewer per file, all in parallel. No files -> straight on."""
    if state.blocked:
        return END
    if not state.files or state.pr is None:
        return "guard_output"
    return [Send("review_file", ReviewFileTask(pr=state.pr, file=f, ci=state.ci, flags=state.injection_flags))
            for f in state.files]
