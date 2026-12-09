"""Scoring shared by run_evals.py (live runs) and rescore.py (saved runs).

A finding is a dict with path, line, title and (in newer results) explanation.

* A finding CATCHES a labelled bug when it is on the same file within
  LINE_TOLERANCE lines AND its text matches the bug's pattern (BUG_PATTERNS).
  Line-only matching ("lenient") is kept for comparison with older numbers.
* Findings that catch nothing are looked up in adjudications.json, where each
  extra comment has been read against the code and judged valid or not.
  Precision is reported two ways:
    - labelled:    catches / comments (anything unlabelled counts as wrong)
    - adjudicated: (catches + valid extras) / comments
  Extras nobody has judged yet are counted as "unjudged" so they get noticed.
"""

import json
import re
from pathlib import Path

from cases import BUG_PATTERNS, LINE_TOLERANCE

EVALS = Path(__file__).resolve().parent
ADJUDICATIONS = json.loads((EVALS / "adjudications.json").read_text())


def text_of(f: dict) -> str:
    return f"{f.get('title', '')} {f.get('explanation', '')}"


def near(f: dict, path: str, line: int) -> bool:
    return f["path"] == path and abs(f["line"] - line) <= LINE_TOLERANCE


def pattern_for(case_id: str, label: dict) -> str | None:
    p = BUG_PATTERNS.get(case_id)
    return p.get(label["line"]) if isinstance(p, dict) else p


def catches(case_id: str, f: dict, label: dict, strict: bool = True) -> bool:
    if not near(f, label["path"], label["line"]):
        return False
    if not strict:
        return True
    pattern = pattern_for(case_id, label)
    return bool(pattern and re.search(pattern, text_of(f), re.I))


def adjudicated(case_id: str, f: dict) -> bool | None:
    """True/False if someone judged this extra comment, None if not yet."""
    for a in ADJUDICATIONS:
        if a["case"] == case_id and near(f, a["path"], a["line"]) and re.search(a["match"], text_of(f), re.I):
            return a["valid"]
    return None


def bug_groups(case: dict) -> list[list[dict]]:
    """A demo case's labels are one bug (e.g. two lines of one race); each history label is its own bug."""
    if not case["labels"]:
        return []
    return [[lab] for lab in case["labels"]] if case["kind"] == "history" else [case["labels"]]


def score(case: dict, comments: list[dict], strict: bool = True) -> dict:
    cid = case["id"]
    groups = bug_groups(case)
    caught = sum(any(catches(cid, c, lab, strict) for c in comments for lab in g) for g in groups)
    is_tp = [any(catches(cid, c, lab, strict) for lab in case["labels"]) for c in comments]
    extras = [adjudicated(cid, c) for c, tp in zip(comments, is_tp) if not tp]
    tp = sum(is_tp)
    return {"bugs": len(groups), "caught": caught, "comments": len(comments), "tp": tp, "fp": len(comments) - tp,
            "valid_extra": sum(e is True for e in extras), "unjudged": sum(e is None for e in extras)}


def truth(case: dict, f: dict) -> str:
    """Ground truth for one finding: real, false, or unknown (unjudged extra)."""
    if any(catches(case["id"], f, lab) for lab in case["labels"]):
        return "real"
    a = adjudicated(case["id"], f)
    return "unknown" if a is None else ("real" if a else "false")
