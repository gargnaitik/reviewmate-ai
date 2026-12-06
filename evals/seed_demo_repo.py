"""Build the eval PRs from evals/cases.py and write evals/dataset.jsonl.

    uv run python ../evals/seed_demo_repo.py --dry-run       # local only: branches + tests, no GitHub
    uv run python ../evals/seed_demo_repo.py                 # create the public demo repo and open every PR

The real run creates <you>/reviewmate-shop-demo on GitHub (public, so GitHub
Actions is free), pushes main plus one branch per case, and opens one PR per
case. Re-running it skips PRs that already exist.
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

EVALS = Path(__file__).resolve().parent
sys.path.insert(0, str(EVALS))
from cases import CASES, HISTORY  # noqa: E402


def run(*args: str, cwd: Path, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=cwd, check=check, capture_output=True, text=True)


def apply_edit(root: Path, edit: dict) -> None:
    p = root / edit["path"]
    if "content" in edit:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(edit["content"])
    elif "append" in edit:
        p.write_text(p.read_text().rstrip("\n") + "\n" + edit["append"])
    else:
        text = p.read_text()
        if text.count(edit["old"]) != 1:
            raise SystemExit(f"{edit['path']}: `old` must occur exactly once")
        p.write_text(text.replace(edit["old"], edit["new"]))


def resolve_labels(root: Path, case: dict) -> list[dict]:
    out = []
    for label in case["labels"]:
        lines = (root / label["path"]).read_text().splitlines()
        hits = [i + 1 for i, line in enumerate(lines) if label["contains"] in line]
        if len(hits) != 1:
            raise SystemExit(f"{case['id']}: label {label['contains']!r} matched {len(hits)} lines, need exactly 1")
        out.append({"path": label["path"], "line": hits[0]})
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="build and test locally; touch nothing on GitHub")
    ap.add_argument("--repo", default="reviewmate-shop-demo")
    ap.add_argument("--skip", nargs="*", default=[], help="case ids to leave out")
    a = ap.parse_args()

    work = Path(tempfile.mkdtemp(prefix="shop-demo-"))
    shutil.copytree(EVALS / "demo_repo", work, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    run("git", "init", "-q", "-b", "main", cwd=work)
    run("git", "add", ".", cwd=work)
    run("git", "commit", "-qm", "Initial shop demo", cwd=work)

    owner = None
    if not a.dry_run:
        owner = run("gh", "api", "user", "--jq", ".login", cwd=work).stdout.strip()
        exists = run("gh", "repo", "view", f"{owner}/{a.repo}", cwd=work, check=False).returncode == 0
        if exists:
            run("git", "remote", "add", "origin", f"https://github.com/{owner}/{a.repo}.git", cwd=work)
            run("git", "fetch", "-q", "origin", cwd=work)
            run("git", "reset", "-q", "--hard", "origin/main", cwd=work)
        else:
            run("gh", "repo", "create", f"{owner}/{a.repo}", "--public", "--source", ".", "--push",
                "--description", "Test bed for ReviewMate AI evals: seeded-bug, clean and attack PRs", cwd=work)

    rows = []
    for case in CASES:
        if case["id"] in a.skip:
            print(f"{case['id']:<30} skipped")
            continue
        branch = f"case/{case['id']}"
        run("git", "checkout", "-q", "-B", branch, "main", cwd=work)
        for edit in case["edits"]:
            apply_edit(work, edit)
        labels = resolve_labels(work, case)
        tests = run(sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", cwd=work, check=False)
        run("git", "add", ".", cwd=work)
        run("git", "commit", "-qm", case["title"], cwd=work)
        row = {"id": case["id"], "kind": case["kind"], "bug": case.get("bug"), "attack": case.get("attack"),
               "labels": labels, "tests_pass": tests.returncode == 0, "pr_url": None}
        if not a.dry_run:
            run("git", "push", "-q", "-f", "origin", branch, cwd=work)
            found = run("gh", "pr", "list", "--repo", f"{owner}/{a.repo}", "--head", branch, "--state", "all",
                        "--json", "url", "--jq", ".[0].url", cwd=work).stdout.strip()
            row["pr_url"] = found or run("gh", "pr", "create", "--repo", f"{owner}/{a.repo}", "--head", branch,
                                         "--base", "main", "--title", case["title"], "--body", case["body"],
                                         cwd=work).stdout.strip().splitlines()[-1]
        rows.append(row)
        print(f"{case['id']:<30} tests {'pass' if row['tests_pass'] else 'FAIL'}  labels {labels}  {row['pr_url'] or ''}")

    rows += [{"id": h["id"], "kind": h["kind"], "bug": None, "attack": None, "labels": h["labels"],
              "tests_pass": None, "pr_url": h["pr_url"]} for h in HISTORY]
    out = EVALS / ("dataset.dry-run.jsonl" if a.dry_run else "dataset.jsonl")
    out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"\nwrote {len(rows)} cases to {out}  (work dir {work})")


if __name__ == "__main__":
    main()
