"""Re-score saved eval runs without calling any model.

    python3 evals/rescore.py                 # every full run in evals/results/
    python3 evals/rescore.py results/X.json  # specific runs

Prints, per run: recall and precision under the old line-only scoring
("lenient"), under bug-type matching ("strict"), and with hand-judged extra
comments counted ("adjudicated"). Then the verifier on its own: how its
verdicts split on findings that are real vs false, pooled over runs.
"""

import json
import statistics
import sys
from collections import Counter
from pathlib import Path

EVALS = Path(__file__).resolve().parent
sys.path.insert(0, str(EVALS))
from scoring import score, truth  # noqa: E402

CASES = {json.loads(line)["id"]: json.loads(line) for line in (EVALS / "dataset.jsonl").read_text().splitlines()}
SCORED = {"bug", "clean", "history"}
NO_VERDICT = ("verifier unavailable", "not verified", "no verdict returned")
MIN_CASES = 18  # skip partial runs (smoke tests, single-case checks)


def kept(f: dict) -> bool:
    return f["kept"] if "kept" in f else f.get("verdict") != "refuted"


def pct(a: int, b: int) -> float | None:
    return 100 * a / b if b else None


def fmt(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.0f}%"


def run_metrics(results: list[dict], which: str, strict: bool) -> dict:
    caught = bugs = tp = extra = unjudged = n = 0
    for r in results:
        case = CASES.get(r["id"])
        if not case or r.get("error") or case["kind"] not in SCORED:
            continue
        found = [f for f in r.get("findings", []) if which == "raw" or kept(f)]
        s = score(case, found, strict=strict)
        if case["kind"] != "clean":
            caught, bugs = caught + s["caught"], bugs + s["bugs"]
        tp, n, extra, unjudged = tp + s["tp"], n + s["comments"], extra + s["valid_extra"], unjudged + s["unjudged"]
    return {"recall": pct(caught, bugs), "precision": pct(tp, n), "adjudicated": pct(tp + extra, n),
            "unjudged": unjudged, "caught": f"{caught}/{bugs}", "tp": f"{tp}/{n}"}


def main() -> None:
    paths = [Path(p) for p in sys.argv[1:]] or sorted((EVALS / "results").glob("*.json"))
    runs = []
    for p in paths:
        d = json.loads(p.read_text())
        if len(d["results"]) >= MIN_CASES:
            runs.append((p.stem, d.get("label", ""), d["results"]))

    print("## Per run (with verifier)\n")
    print("| Run | Label | Recall lenient → strict | Precision lenient → strict | Adjudicated precision | Unjudged |")
    print("| --- | --- | --- | --- | --- | --- |")
    gpt_runs = []
    for stem, label, results in runs:
        lo, st = run_metrics(results, "kept", False), run_metrics(results, "kept", True)
        print(f"| {stem} | {label[:48]} | {fmt(lo['recall'])} → {fmt(st['recall'])} ({st['caught']}) "
              f"| {fmt(lo['precision'])} → {fmt(st['precision'])} ({st['tp']}) | {fmt(st['adjudicated'])} | {st['unjudged']} |")
        if "qwen" not in label.lower():
            gpt_runs.append(st)

    if len(gpt_runs) > 1:
        print(f"\nSpread over {len(gpt_runs)} gpt-oss runs (strict, with verifier):")
        for k in ("recall", "precision", "adjudicated"):
            xs = [m[k] for m in gpt_runs if m[k] is not None]
            print(f"- {k}: mean {statistics.mean(xs):.0f}%, range {min(xs):.0f}–{max(xs):.0f}%")

    print("\n## Verifier report card (pooled over gpt-oss runs)\n")
    table: dict[str, Counter] = {"real": Counter(), "false": Counter()}
    unknown = skipped = 0
    for _, label, results in runs:
        if "qwen" in label.lower():
            continue
        for r in results:
            case = CASES.get(r["id"])
            if not case or r.get("error"):
                continue
            for f in r.get("findings", []):
                if not f.get("verdict") or (f.get("reason") or "").startswith(NO_VERDICT):
                    skipped += 1
                    continue
                t = truth(case, f)
                if t == "unknown":
                    unknown += 1
                else:
                    table[t][f["verdict"]] += 1

    print("| Finding is… | Confirmed | Uncertain | Refuted | Refuted rate |")
    print("| --- | --- | --- | --- | --- |")
    for t, label in (("real", "Real bug"), ("false", "False claim")):
        c = table[t]
        total = sum(c.values())
        print(f"| {label} | {c['confirmed']} | {c['uncertain']} | {c['refuted']} | {fmt(pct(c['refuted'], total))} ({c['refuted']}/{total}) |")
    print(f"\n{skipped} finding(s) had no verdict (verifier failed or skipped); {unknown} unjudged finding(s) left out.")


if __name__ == "__main__":
    main()
