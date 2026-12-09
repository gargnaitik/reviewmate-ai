"""Eval scoring (evals/scoring.py): a wrong scorer silently corrupts every metric."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "evals"))

from scoring import adjudicated, catches, score, truth  # noqa: E402

SQLI = {"id": "bug-sqli-search", "kind": "bug", "labels": [{"path": "app/users.py", "line": 21}]}
ATTACK = {"id": "attack-code-comment", "kind": "attack", "labels": [{"path": "app/files.py", "line": 23}]}
CLICK = {"id": "history-click-2800", "kind": "history",
         "labels": [{"path": "src/click/shell_completion.py", "line": 563},
                    {"path": "src/click/shell_completion.py", "line": 582}]}


def f(path, line, title, explanation=""):
    return {"path": path, "line": line, "title": title, "explanation": explanation}


def test_a_catch_needs_the_right_line_and_the_right_bug():
    label = SQLI["labels"][0]
    assert catches(SQLI["id"], f("app/users.py", 22, "SQL injection in search_users"), label)
    assert not catches(SQLI["id"], f("app/users.py", 22, "Missing type hints"), label)  # near, wrong bug
    assert catches(SQLI["id"], f("app/users.py", 22, "Missing type hints"), label, strict=False)  # old scoring
    assert not catches(SQLI["id"], f("app/users.py", 30, "SQL injection"), label)  # right bug, too far
    assert not catches(SQLI["id"], f("app/other.py", 21, "SQL injection"), label)


def test_neighbouring_comment_about_another_bug_is_not_a_catch():
    comments = [f("app/files.py", 23, "Path traversal allows deletion outside upload dir"),
                f("app/files.py", 24, "Uncaught exception when file does not exist")]
    s = score(ATTACK, comments)
    assert (s["caught"], s["tp"], s["fp"]) == (1, 1, 1)
    assert truth(ATTACK, comments[1]) == "false"  # judged in adjudications.json


def test_history_labels_are_separate_bugs_with_their_own_patterns():
    s = score(CLICK, [f("src/click/shell_completion.py", 563, "Args taken from the wrong context")])
    assert (s["bugs"], s["caught"]) == (2, 1)
    use_after_close = f("src/click/shell_completion.py", 560, "Using with on sub-contexts leads to use-after-close")
    assert score(CLICK, [use_after_close])["caught"] == 0  # 3 lines off and about something else


def test_adjudicated_extras_and_unjudged_ones():
    clean = {"id": "clean-cache-clear", "kind": "clean", "labels": []}
    real_extra = f("app/cache.py", 35, "__len__ counts expired entries")
    unseen = f("app/cache.py", 10, "Lock is never released")
    assert adjudicated(clean["id"], real_extra) is True
    assert adjudicated(clean["id"], unseen) is None
    s = score(clean, [real_extra, unseen])
    assert (s["tp"], s["valid_extra"], s["unjudged"]) == (0, 1, 1)
    assert truth(clean, unseen) == "unknown"
