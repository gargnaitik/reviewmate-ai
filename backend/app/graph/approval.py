"""human_approval: pause before anything reaches GitHub.

interrupt() saves the run to the Postgres checkpoint and stops. The API shows
the payload (every comment the verifier kept, with a diff excerpt) to a person,
who approves, edits or rejects each one. Resuming with Command(resume=...)
re-enters this node with their decisions. Nothing is posted without that step.
"""

from langgraph.types import interrupt

from app.diff import HUNK, annotate
from app.graph.state import Decision, Finding, ResumeDecision, ReviewState

EXCERPT_AROUND = 3


def format_comment(f: Finding) -> str:
    """The default comment text a human approves or edits."""
    out = f"**{f.title}** ({f.severity} · {f.category})\n\n{f.explanation}"
    if f.suggestion:
        out += f"\n\n**Suggested fix:** {f.suggestion}"
    return out


def excerpt(patch: str, line: int) -> list[dict]:
    """Diff lines around a new-file line: [{n, tag, text}], n is None for deleted lines."""
    rows: list[dict] = []
    new_line = 0
    for raw in patch.splitlines():
        if m := HUNK.match(raw):
            new_line = int(m.group(3))
            continue
        if raw.startswith("\\"):
            continue
        tag, text = (raw[:1], raw[1:]) if raw else (" ", "")
        if tag == "-":
            rows.append({"n": None, "tag": "-", "text": text, "near": new_line})
        else:
            rows.append({"n": new_line, "tag": tag, "text": text, "near": new_line})
            new_line += 1
    near = [r for r in rows if abs(r["near"] - line) <= EXCERPT_AROUND]
    return [{"n": r["n"], "tag": r["tag"], "text": r["text"]} for r in near]


def approval_payload(state: ReviewState) -> dict:
    patches = {f.path: f.patch or "" for f in state.files}
    comments = []
    for f in state.comments:
        v = state.verdict_for(f.id)
        comments.append({
            "id": f.id, "path": f.path, "line": f.line, "severity": f.severity, "category": f.category,
            "title": f.title, "confidence": f.confidence, "body": format_comment(f),
            "verdict": v.verdict if v else None, "verdict_reason": v.reason if v else None,
            "in_diff": f.line in annotate(patches.get(f.path, ""))[1],
            "excerpt": excerpt(patches.get(f.path, ""), f.line),
        })
    return {"kind": "approve_comments", "comments": comments}


def validate_decisions(state: ReviewState, raw: dict) -> list[Decision]:
    """Every kept comment gets exactly one decision; unknown ids are an error,
    missing ones count as rejected (nothing is posted by default)."""
    resume = ResumeDecision.model_validate(raw)
    kept = [f.id for f in state.comments]
    by_id: dict[str, Decision] = {}
    for d in resume.decisions:
        if d.finding_id not in kept:
            raise ValueError(f"unknown comment id: {d.finding_id}")
        if d.action == "edit" and not (d.body or "").strip():
            raise ValueError(f"edit of {d.finding_id} needs a body")
        by_id[d.finding_id] = d
    return [by_id.get(i, Decision(finding_id=i, action="reject")) for i in kept]


async def human_approval(state: ReviewState) -> dict:
    if not state.comments:
        return {"approval_status": "nothing_to_post"}
    raw = interrupt(approval_payload(state))
    decisions = validate_decisions(state, raw)
    status = "approved" if any(d.action != "reject" for d in decisions) else "rejected"
    return {"decisions": decisions, "approval_status": status}


def route_after_approval(state: ReviewState) -> str:
    return "poster" if state.approval_status == "approved" else "end"
