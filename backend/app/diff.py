"""Unified-diff helpers.

GitHub gives each changed file a `patch` (unified diff hunks). A review comment
must point at a line of the *new* file that appears in the diff (an added or
context line), so we number every line by its new-file line number and show the
model exactly those numbers. Deleted lines get no number: they can't be cited.
"""

import re

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def annotate(patch: str) -> tuple[str, list[int], list[int]]:
    """Return (patch with new-file line numbers, commentable lines, added lines).

        @@ -10,3 +10,4 @@ def f():
          10   x = 1
          11 + y = 2
             - z = 3
    """
    out: list[str] = []
    commentable: list[int] = []
    added: list[int] = []
    new_line = 0
    for raw in patch.splitlines():
        if m := HUNK.match(raw):
            new_line = int(m.group(3))
            out.append(raw)
            continue
        if raw.startswith("\\"):  # "\ No newline at end of file"
            continue
        tag, text = (raw[:1], raw[1:]) if raw else (" ", "")
        if tag == "-":
            out.append(f"{'':>5} - {text}")
        elif tag in ("+", " "):
            out.append(f"{new_line:>5} {tag} {text}")
            commentable.append(new_line)
            if tag == "+":
                added.append(new_line)
            new_line += 1
    return "\n".join(out), commentable, added
