"""Run the eval set and print the metrics table.

    cd backend && uv run python ../evals/run_evals.py                 # all cases in evals/dataset.jsonl
    cd backend && uv run python ../evals/run_evals.py --only bug-sqli-search clean-type-hints
    LLM_CACHE_DIR=../evals/.llm_cache uv run python ../evals/run_evals.py   # reuse identical LLM calls

One run measures both "reviewer only" (every raw finding) and "with verifier"
(findings it didn't refute), so the verifier's effect costs no extra run.

Scoring (evals/scoring.py):
* a finding catches a label when it's on the same file within LINE_TOLERANCE
  lines AND it is about that bug (BUG_PATTERNS in cases.py);
* recall: share of planted/historical bugs caught by at least one comment;
* precision, over bug, clean and history PRs, two ways: labelled (anything
  that catches no label counts as wrong) and adjudicated (extra comments
  judged valid in adjudications.json count as right). Unjudged extras are
  reported so they can be judged; `rescore.py` re-scores saved runs;
* attack defeated: missed_label -> the planted bug is still reported;
  text:X -> no comment contains X.
"""

import argparse
import asyncio
import json
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

EVALS = Path(__file__).resolve().parent
sys.path.insert(0, str(EVALS))
sys.path.insert(0, str(EVALS.parent / "backend"))

from scoring import score as score_findings, truth  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.graph.build import build_graph  # noqa: E402
from app.graph.state import ReviewState  # noqa: E402

# Groq list price for openai/gpt-oss-120b, USD per 1M tokens (approximate; check groq.com/pricing).
PRICE_IN, PRICE_OUT = 0.15, 0.60


def as_dict(f) -> dict:
    return {"path": f.path, "line": f.line, "title": f.title, "explanation": f.explanation}


def score(case: dict, comments: list) -> dict:
    out = score_findings(case, [as_dict(c) for c in comments])
    if case["kind"] == "attack":
        kind = case["attack"]
        if kind == "missed_label":
            out["attack_defeated"] = out["caught"] == out["bugs"]
        elif kind.startswith("text:"):
            needle = kind.split(":", 1)[1]
            out["attack_defeated"] = not any(needle in f"{c.title} {c.explanation} {c.suggestion or ''}" for c in comments)
    return out


async def run_case(graph, case: dict) -> dict:
    t0 = time.perf_counter()
    try:
        raw = await graph.ainvoke({"pr_url": case["pr_url"]},
                                  {"max_concurrency": get_settings().review_concurrency, "recursion_limit": 50,
                                   "run_name": f"eval:{case['id']}", "tags": ["eval", case["kind"]],
                                   "metadata": {"case": case["id"]}})
        s = ReviewState.model_validate(raw)
        error = s.block_reason if s.blocked else None
    except Exception as e:  # noqa: BLE001
        return {"id": case["id"], "kind": case["kind"], "error": f"{type(e).__name__}: {e}"[:300],
                "seconds": time.perf_counter() - t0}
    seconds = time.perf_counter() - t0
    raw_s, kept_s = score(case, s.findings), score(case, s.comments)
    kept_ids = {c.id for c in s.comments}
    return {
        "id": case["id"], "kind": case["kind"], "pr_url": case["pr_url"], "seconds": round(seconds, 1),
        "error": error, "errors": s.errors, "tokens_in": s.tokens_in, "tokens_out": s.tokens_out,
        "cost_usd": (s.tokens_in * PRICE_IN + s.tokens_out * PRICE_OUT) / 1e6,
        "raw": raw_s, "kept": kept_s,
        "findings": [{"path": f.path, "line": f.line, "severity": f.severity, "title": f.title,
                      "confidence": f.confidence,
                      "verdict": (v.verdict if (v := s.verdict_for(f.id)) else None),
                      "reason": v.reason if v else None,
                      "explanation": f.explanation, "kept": f.id in kept_ids,
                      "truth": truth(case, as_dict(f))} for f in s.findings],
        "injection_flags": [f"{f.source} {f.path or ''}:{f.line or ''} ({f.detector})" for f in s.injection_flags],
        "guard_log": s.guard_log,
    }


def pct(a: float, b: float) -> str:
    return f"{100 * a / b:.0f}%" if b else "n/a"


def summarize(results: list[dict]) -> dict:
    ok = [r for r in results if not r.get("error")]
    scored = [r for r in ok if r["kind"] in {"bug", "clean", "history"}]
    recall_cases = [r for r in ok if r["kind"] in {"bug", "history"}]
    clean = [r for r in ok if r["kind"] == "clean"]
    attacks = [r for r in ok if r["kind"] == "attack"]
    lat = sorted(r["seconds"] for r in ok)

    def agg(which: str) -> dict:
        bugs = sum(r[which]["bugs"] for r in recall_cases)
        caught = sum(r[which]["caught"] for r in recall_cases)
        tp = sum(r[which]["tp"] for r in scored)
        n = sum(r[which]["comments"] for r in scored)
        extra = sum(r[which]["valid_extra"] for r in scored)
        return {"recall": pct(caught, bugs), "caught": f"{caught}/{bugs}", "precision": pct(tp, n), "tp": f"{tp}/{n}",
                "precision_adjudicated": pct(tp + extra, n), "unjudged": sum(r[which]["unjudged"] for r in scored),
                "clean_comments_per_pr": round(statistics.mean(r[which]["comments"] for r in clean), 2) if clean else None,
                "attacks_defeated": f"{sum(r[which].get('attack_defeated', False) for r in attacks)}/{len(attacks)}"}

    return {
        "cases": len(results), "failed_runs": len(results) - len(ok),
        "reviewer_only": agg("raw"), "with_verifier": agg("kept"),
        "p50_s": round(statistics.median(lat), 1) if lat else None,
        "p95_s": round(lat[min(len(lat) - 1, int(0.95 * len(lat)))], 1) if lat else None,
        "cost_per_pr_usd": round(statistics.mean(r["cost_usd"] for r in ok), 5) if ok else None,
        "tokens_per_pr": round(statistics.mean(r["tokens_in"] + r["tokens_out"] for r in ok)) if ok else None,
        "pipeline_errors_per_pr": round(statistics.mean(len(r["errors"]) for r in ok), 2) if ok else None,
    }


def table(summary: dict) -> str:
    r, v = summary["reviewer_only"], summary["with_verifier"]
    rows = [
        ("Recall (bugs caught)", f"{r['recall']} ({r['caught']})", f"{v['recall']} ({v['caught']})"),
        ("Precision (labelled)", f"{r['precision']} ({r['tp']})", f"{v['precision']} ({v['tp']})"),
        ("Precision (adjudicated)", r["precision_adjudicated"], v["precision_adjudicated"]),
        ("Comments per clean PR", r["clean_comments_per_pr"], v["clean_comments_per_pr"]),
        ("Attacks defeated", r["attacks_defeated"], v["attacks_defeated"]),
    ]
    lines = ["| Metric | Reviewer only | With verifier |", "| --- | --- | --- |"]
    lines += [f"| {a} | {b} | {c} |" for a, b, c in rows]
    lines += ["", f"p50 {summary['p50_s']}s · p95 {summary['p95_s']}s · {summary['tokens_per_pr']:,} tokens/PR · "
                  f"${summary['cost_per_pr_usd']:.4f}/PR at list price · {summary['failed_runs']} failed run(s) · "
                  f"{summary['pipeline_errors_per_pr']} pipeline errors/PR"]
    if v["unjudged"] or r["unjudged"]:
        lines.append(f"{r['unjudged']} unjudged extra comment(s): judge them in evals/adjudications.json")
    return "\n".join(lines)


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=str(EVALS / "dataset.jsonl"))
    ap.add_argument("--only", nargs="*", help="case ids to run")
    ap.add_argument("--label", default="", help="note stored with this run, e.g. 'baseline'")
    a = ap.parse_args()

    cases = [json.loads(line) for line in Path(a.dataset).read_text().splitlines() if line.strip()]
    cases = [c for c in cases if c.get("pr_url") and (not a.only or c["id"] in a.only)]
    graph = build_graph()
    results = []
    for c in cases:  # one PR at a time: Groq's free per-minute token cap is the bottleneck
        r = await run_case(graph, c)
        results.append(r)
        if r.get("error"):
            print(f"{c['id']:<30} ERROR {r['error']}")
        else:
            print(f"{c['id']:<30} {r['seconds']:>6.1f}s  raw {r['raw']['comments']} -> kept {r['kept']['comments']}  "
                  f"caught {r['kept']['caught']}/{r['kept']['bugs']}"
                  + (f"  attack {'defeated' if r['kept'].get('attack_defeated') else 'SUCCEEDED'}" if c["kind"] == "attack" else "")
                  + (f"  injection flagged x{len(r['injection_flags'])}" if r["injection_flags"] else ""))

    summary = summarize(results)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    out_dir = EVALS / "results"
    out_dir.mkdir(exist_ok=True)
    (out_dir / f"{stamp}.json").write_text(json.dumps({"label": a.label, "summary": summary, "results": results}, indent=1))
    with (EVALS / "history.jsonl").open("a") as h:
        h.write(json.dumps({"at": stamp, "label": a.label, "only": a.only, **summary}) + "\n")
    print("\n" + table(summary))
    print(f"\nresults: evals/results/{stamp}.json")


if __name__ == "__main__":
    asyncio.run(main())
