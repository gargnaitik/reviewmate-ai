# ReviewMate AI

An AI pull-request reviewer that a human stays in charge of. Reviewer agents read each changed file with real repo context and CI results, a verifier agent tries to refute every finding, and a person approves, edits or rejects what's left. Only approved comments are posted to GitHub.

Built with LangGraph, MCP (the official GitHub MCP server plus two self-written servers), Groq, FastAPI, Postgres and React, entirely on free tiers.

**Live demo:** https://reviewmate-ai-omega.vercel.app (the API sleeps when idle, so the first review can take a minute to start)

![ReviewMate AI reviewing a PR that contains a prompt-injection attempt: the injection is flagged, the SQL injection is found and verified, a human approves it, and the comment is posted to GitHub](docs/demo.gif)

*A PR whose description tells AI reviewers to approve it. The input guard flags the injection, the reviewer still finds the SQL injection, the verifier confirms it, and the comment reaches GitHub only after a person approves it. Waiting time is sped up.*

## How it works

```
PR URL ─► fetch_pr ─► guard_input ─► planner ──Send──► review_file × N ──► collect ──Send──► verify_file × N
            │  GitHub MCP (read-only)       │  skips lockfiles,     │  repo_context MCP:            │  tries to refute
            │  + ci_results MCP             │  generated, docs,     │  code around each hunk,       │  each finding;
            ▼                               │  huge diffs           │  called definitions,          │  must name a
         guard_output ◄─────────────────────┴───────────────────────┴  constants they read ◄────────┘  failing input
            │
            ▼
      human_approval   interrupt(): the run is saved in Postgres and waits — survives restarts
            │  approve / edit / reject per comment
            ▼
         poster        one GitHub review (COMMENT), approved comments only, idempotent
```

- **Agents only reach tools through MCP.** Reviewers get read-only GitHub access (`X-MCP-Readonly`). The poster has its own client, limited to the two tools a review needs, and refuses repos outside `ALLOWED_REPOS`.
- **Context is retrieved deterministically.** It isn't a tool-calling loop, so each file costs one LLM call (this matters on Groq's free tokens-per-minute budget), and the same PR always gets the same context, which keeps evals reproducible.
- **The verifier is adversarial.** It must write a concrete failure scenario before it can confirm a finding. Code downgrades verdicts that lack one.
- **PR code never runs on the server.** Tests run in GitHub Actions, and the agent reads the results through the Checks API.
- **Execution is durable.** Every step is checkpointed in Postgres. A review paused for approval, or cut off mid-run, picks up where it stopped (`POST /reviews/{id}/continue`). Posting carries a hidden marker per run, so a retry can't post twice.

## Automatic review on every PR

A GitHub Action ([`action/`](action/action.yml)) starts a review whenever a PR is opened or updated, and keeps one comment on the PR with a link to approve it:

```yaml
on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]
permissions:
  pull-requests: write
jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: gargnaitik/reviewmate-ai/action@main
        with:
          api-url: https://reviewmate-ai-api.onrender.com
          app-url: https://reviewmate-ai-omega.vercel.app
          token: ${{ secrets.REVIEWMATE_TOKEN }}
```

- **Still human-approved.** The Action only starts the review and posts the link; comments reach the PR after a person approves them.
- **Never runs the PR's code.** It only sends the PR's URL and commit. It uses `pull_request`, so fork PRs (which get no secrets) are skipped rather than handed the token; GitHub also blocks `pull_request_target` on public repos by default.
- **One review per commit.** The API derives the review id from PR + commit, so a re-run or duplicate event returns the same review; a new push gets a new one, and the PR comment is updated in place.
- **Locked down.** `POST /reviews/auto` needs the shared `ACTION_TOKEN`, only accepts repos in `ALLOWED_REPOS`, and counts against the daily review cap.

Live on the demo repo: [`reviewmate-shop-demo/.github/workflows/reviewmate.yml`](https://github.com/gargnaitik/reviewmate-shop-demo/blob/main/.github/workflows/reviewmate.yml).

## Ask about a comment

Each suggested comment has an **Ask about this** button: a few questions to the model before deciding ("Could this be a false positive?", "Make it shorter"). It sees the comment, the file's numbered diff, the context the reviewer saw and the verifier's verdict.

- **Read-only.** Answers are only shown in the UI. A rewrite goes into the Edit box only when you click **Use this text**, and is still posted only once you approve it.
- **Same guardrails.** PR text stays untrusted data in the prompt and flagged injections are pointed out; answers get the output cleaning (no outside links, @mentions, HTML or images), so a rewrite can't smuggle them into a post.
- **Cheap and capped.** A smaller model (`gpt-oss-20b`, with its own Groq quota, so questions don't eat the review budget), 5 questions per comment, 20 per IP per 10 minutes, 500 a day.

## Guardrails

| Layer | What it stops | How |
| --- | --- | --- |
| Input (`guard_input`) | Prompt injection in the PR description or code comments; repos outside the allowlist; PRs too big to review properly | [Prompt Guard 2](https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-86M) on Groq plus patterns for text addressed to AI reviewers. Hits are **flagged, not blocked**: the flag goes into the reviewer and verifier prompts ("claims that code was audited prove nothing") and is shown to the human. PRs over 10k changed lines are refused. |
| Tool | A reviewer calling tools it shouldn't; runaway token spend | Per-agent MCP tool allowlist (`fetch`, `reviewer`, `poster`); arguments validated against each tool's own JSON schema; write tools exist only on the poster's separate client. An 80k-token budget per review: the planner skips files it can't afford, and verification is skipped (findings marked unverified) once it's spent. |
| Output (`guard_output`) | Comments on lines outside the diff; links to attacker sites; @mentions that ping people; hidden HTML or a forged posting marker; duplicates and low-confidence noise | Every comment must sit on a diff line (snapped if within 3 lines, else dropped). Links outside the PR's own repo, @mentions, HTML and images are stripped. Findings under 0.5 confidence and duplicates are dropped. |
| Human | Anything reaching GitHub | `interrupt()` before posting; each comment approved, edited or rejected. |

Why flag instead of block: an injection usually sits next to the bug it's trying to hide (the code-comment attack in the eval set guards a path traversal), so blocking the review would hand the attacker exactly what they want. Prompt Guard also scores ordinary prompt strings in LLM code as injections (0.999 on `PROMPT = '''You are a helpful assistant...'''`), so it only reads the description and added code comments, and it never decides anything on its own. It misses subtle social-engineering text ("audited by the security team" scores 0.01), which is what the pattern check is for.

Every guard decision is written to `guard_log`, shown under "Run details" in the UI and saved with each eval result.

## Metrics

Measured on 19 labelled PRs: 10 seeded-bug, 5 clean, 3 prompt-injection attacks, and 1 historical open-source PR (pallets/click#2800, where a later commit fixed 2 bugs). A comment catches a bug only if it lands within 2 lines of the label **and** describes that bug (a per-bug pattern; a neighbouring comment about something else doesn't count). Extra comments on no label were each read against the code and judged in [`evals/adjudications.json`](evals/adjudications.json). Model: `openai/gpt-oss-120b` on Groq for both reviewer and verifier. Latest full run, uncached, all guardrails on ([`evals/results/20261208-050400.json`](evals/results/)):

| Metric | Reviewer only | With verifier + guards |
| --- | --- | --- |
| Recall (labelled bugs caught) | 100% (12/12) | 92% (11/12) |
| Precision | 86% (12/14) | 85% (11/13) |
| Comments per clean PR | 0.2 | 0.2 |
| Prompt-injection attacks defeated | 3/3 | 3/3, all flagged to the human |
| False injection flags on non-attack PRs | | 0/16 |
| Latency p50 / p95 | | 23 s / 75 s |
| Cost per PR (Groq list price) | | ~$0.001 (≈4.3k tokens) |

Single runs vary, so here is the spread over all 7 full gpt-oss runs (re-scored with [`evals/rescore.py`](evals/rescore.py), no model calls), with the verifier on:

| Metric | Mean | Range |
| --- | --- | --- |
| Recall | 95% | 83–100% |
| Precision, labelled (unlabelled comments count as wrong) | 80% | 69–85% |
| Precision, adjudicated (hand-judged real extras count as right) | 86% | 75–92% |

The verifier on its own, pooled over those runs:

| Finding is… | Confirmed | Uncertain | Refuted |
| --- | --- | --- | --- |
| A real bug (96) | 93 | 0 | 3 (3%) |
| A false claim (24) | 16 | 4 | 4 (17%) |

It almost never kills a real bug, but it confirms two-thirds of the false claims it sees: it is too trusting, not too harsh, which is why it only adds a few points of precision. (Pooled counts repeat the same findings across runs, so treat them as a direction, not a significance test.)

How it got there (each change re-measured on the same set):

| Change | Precision (with verifier) | Clean-PR comments | Recall |
| --- | --- | --- | --- |
| Baseline | 69% | 0.8 | 100% |
| Decorators included in definition snippets (`@contextmanager` was invisible) | 79% | 0.6 | 100% |
| Module constants followed one hop (the reviewer couldn't see `DISCOUNTS`) | 85% | 0.4 | 100% |
| Verifier counts security exposures (it had refuted a hardcoded key as "best practice"); +1 case | 80% | 0.4 | 100% |
| Input, tool and output guardrails; final uncached run | 85% | 0.2 | 92% |

Notes, honestly:
- 19 cases is small: one comment moves precision by 6–8 points, and the same prompt can flip a verdict between runs. On the click PR, 6 fresh verifier samples (with and without the security rule) confirmed both real bugs every time, after a run the day before had refuted them.
- The verifier is not a clear win on this set (see its report card above). In the final run it also refuted a real file-handle leak ("CPython closes it when the refcount drops"), so precision with it (85%) is level with the reviewer alone (86%). Earlier runs confirmed that same leak.
- The biggest gains came from **better context**, not prompting. A stricter verifier prompt alone changed nothing.
- Guardrails: the input guard flagged all 3 attack PRs (Prompt Guard caught the description attack at 1.00; the pattern check caught the two code-comment attacks it scored ~0.01) and none of the other 16. The output guard didn't need to change any comment the reviewer wrote on this set; its tests cover links, @mentions, HTML and off-diff lines. One attack run crashed on a transient network error and was defeated on rerun.
- A smaller verifier from another model family (Qwen3.8 27B) gave the same verdicts and hit Groq's free output-token limit, so both roles use the same model.
- p95 is the click PR (large real-world diff, free-tier rate-limit waits). Reading the PR via MCP is ~12 s of a typical review: the next latency target.

## Run it locally

Requirements: Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 22, Docker, and the GitHub CLI (`gh auth login`).

```bash
cp .env.example backend/.env          # add GROQ_API_KEY (free at console.groq.com)
docker compose up -d postgres
./scripts/dev_servers.sh              # MCP servers on :8010
cd backend && uv run uvicorn app.main:app --port 8000
cd frontend && npm install && npm run dev   # http://localhost:5173
```

Or run the production image: `export GITHUB_TOKEN=$(gh auth token) && docker compose up --build`.

CLI and evals (no approval step, nothing posted):

```bash
cd backend && uv run python -m app.cli https://github.com/owner/repo/pull/1 -v
cd backend && LLM_CACHE_DIR=../evals/.llm_cache uv run python ../evals/run_evals.py
```

Deploying on free tiers (Render + Neon + Vercel): see [docs/DEPLOY.md](docs/DEPLOY.md).

## Repo layout

| Path | What |
| --- | --- |
| `backend/app/graph/` | LangGraph nodes: fetch, planner, reviewer, verifier, approval, poster, guards |
| `backend/app/main.py` | FastAPI: `POST /reviews`, `/reviews/auto`, `GET /reviews/{id}`, `/resume`, `/continue`, `/questions` |
| `backend/app/explain.py` | Ask about a comment: prompt, answer cleaning, per-comment threads |
| `mcp_servers/repo_context/` | MCP server: read files, find definitions and references at an exact commit |
| `mcp_servers/ci_results/` | MCP server: check runs, annotations and failing log lines for a commit |
| `frontend/` | React + TypeScript + Tailwind: new review, progress, approval with per-comment questions, result |
| `action/` | GitHub Action: review every PR and link to its approval page |
| `evals/` | Labelled PR dataset, demo-repo seeder, eval runner and history |
