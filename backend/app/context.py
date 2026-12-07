"""Gather code context for one changed file, through the repo_context MCP server.

Deterministic retrieval, not a tool-calling agent loop: one LLM call per file
instead of several, which matters on Groq's free tokens-per-minute budget, and
the same PR always gets the same context (reproducible evals).

What a reviewer gets beyond the diff:
1. the code around each hunk (whole functions, not GitHub's 3 lines of context);
2. definitions of functions the change calls but doesn't define;
3. module-level constants (UPPER_CASE) used by the change or by those
   definitions, one hop: a definition that reads DISCOUNTS is half a story
   without DISCOUNTS;
4. CI failures that mention this file.
"""

import keyword
import logging
import re
from typing import Any

from app.diff import HUNK
from app.graph.state import ChangedFile, PullRequest
from app.mcp_client import call_tool

log = logging.getLogger("reviewmate.context")

AROUND = 30  # lines of code shown above and below each hunk
MAX_SURROUNDING_LINES = 250
MAX_SYMBOLS = 4
MAX_CONSTANTS = 3
ASSIGNED = re.compile(r"^[+ ]?([A-Z][A-Z0-9_]{2,})\s*(?::[^=]+)?=[^=]", re.M)
CONSTANT = re.compile(r"\b([A-Z][A-Z0-9_]{2,})\b")
MAX_CHARS = 9_000
CALL = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]{2,})\s*\(")
DEFINES = re.compile(r"\b(?:def|class|function|func)\s+([A-Za-z_][A-Za-z0-9_]*)")
COMMON = set(keyword.kwlist) | {
    "print", "len", "range", "str", "int", "float", "list", "dict", "set", "tuple", "bool", "isinstance", "super",
    "open", "sorted", "enumerate", "zip", "map", "filter", "min", "max", "sum", "any", "all", "getattr", "setattr",
    "hasattr", "type", "repr", "format", "append", "extend", "get", "items", "keys", "values", "join", "split",
    "strip", "replace", "startswith", "endswith", "lower", "upper", "update", "pop", "require", "console", "log",
    "push", "then", "catch", "parseInt", "toString", "forEach", "includes", "Error", "Promise", "Object", "Array",
    "JSON", "String", "Number", "describe", "test", "expect", "assert", "self", "this", "new", "typeof", "await",
    "async", "return", "if", "for", "while", "switch", "catch", "function",
}


def as_list(x: Any) -> list:
    """Our MCP tools return lists; a one-item list arrives as a bare dict."""
    if isinstance(x, list):
        return x
    return [x] if isinstance(x, dict) else []


def hunk_ranges(patch: str) -> list[tuple[int, int]]:
    """New-file line ranges of each hunk, widened by AROUND and merged."""
    ranges: list[tuple[int, int]] = []
    for line in patch.splitlines():
        if m := HUNK.match(line):
            start, length = int(m.group(3)), int(m.group(4) or 1)
            ranges.append((max(1, start - AROUND), start + length + AROUND))
    merged: list[tuple[int, int]] = []
    for a, b in sorted(ranges):
        if merged and a <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def called_symbols(patch: str) -> list[str]:
    """Names called on added lines, minus builtins and names the patch defines itself."""
    added = [line[1:] for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++")]
    defined = {m for line in patch.splitlines() for m in DEFINES.findall(line)}
    seen: list[str] = []
    for line in added:
        for name in CALL.findall(line):
            if name not in COMMON and name not in defined and name not in seen:
                seen.append(name)
    return seen[:MAX_SYMBOLS]


def constant_names(*texts: str, exclude: set[str] = frozenset()) -> list[str]:
    """UPPER_CASE names in the given code, in order of appearance."""
    seen: list[str] = []
    for text in texts:
        for name in CONSTANT.findall(text):
            if name not in exclude and name not in seen and not name.isdigit():
                seen.append(name)
    return seen[:MAX_CONSTANTS]


def ci_section(ci: dict | None, path: str) -> str:
    if not ci or ci.get("state") != "failure":
        return ""
    out = []
    for f in ci.get("failures", []):
        notes = [a for a in f.get("annotations", []) if a.get("path") == path]
        mentions = path in (f.get("log_excerpt") or "")
        if notes or mentions:
            out.append(f"CI check '{f['name']}' FAILED:")
            out += [f"  {a['path']}:{a.get('line')}: {a['message']}" for a in notes]
            if mentions:
                out.append((f.get("log_excerpt") or "")[-1500:])
    return "\n".join(out)


async def gather_context(pr: PullRequest, f: ChangedFile, ci: dict | None) -> tuple[str, list[str]]:
    """Return (context text, notes about anything that failed). Never raises."""
    ref = {"owner": pr.owner, "repo": pr.repo, "sha": pr.head_sha}
    parts: list[str] = []
    notes: list[str] = []
    shown: list[tuple[int, int]] = []

    if f.status != "added" and f.patch:  # an added file's diff already is the whole file
        budget = MAX_SURROUNDING_LINES
        for a, b in hunk_ranges(f.patch):
            if budget <= 0:
                break
            b = min(b, a + budget - 1)
            try:
                r = await call_tool("read_file", {**ref, "path": f.path, "start_line": a, "end_line": b}, agent="reviewer")
                parts.append(f"--- {f.path} lines {r['start_line']}-{r['end_line']} (code around the change, after it) ---\n{r['code']}")
                shown.append((r["start_line"], r["end_line"]))
                budget -= r["end_line"] - r["start_line"] + 1
            except Exception as e:  # noqa: BLE001
                notes.append(f"read_file {f.path}:{a}-{b} failed: {e}")

    async def add_definitions(names: list[str], max_results: int) -> list[str]:
        codes = []
        for name in names:
            try:
                defs = as_list(await call_tool("find_definitions", {**ref, "symbol": name, "max_results": max_results}, agent="reviewer"))
            except Exception as e:  # noqa: BLE001
                notes.append(f"find_definitions {name} failed: {e}")
                continue
            for d in defs:
                if d["path"] == f.path and any(a <= d["line"] <= b for a, b in shown):
                    continue  # already visible above
                parts.append(f"--- definition of {name} ({d['path']}:{d['line']}) ---\n{d['code']}")
                codes.append(d["code"])
        return codes

    added = "\n".join(line[1:] for line in (f.patch or "").splitlines() if line.startswith("+"))
    def_code = await add_definitions(called_symbols(f.patch or ""), 2)
    defined_here = {m for line in (f.patch or "").splitlines() for m in DEFINES.findall(line)}
    defined_here |= set(ASSIGNED.findall(f.patch or ""))  # constants the diff itself sets
    await add_definitions(constant_names(added, *def_code, exclude=defined_here), 1)

    if ci_text := ci_section(ci, f.path):
        parts.append(f"--- CI results for this commit ---\n{ci_text}")

    text = "\n\n".join(parts)
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + "\n... (context truncated)"
    for n in notes:
        log.warning(n)
    return text, notes
