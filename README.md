# ReviewMate AI

An AI pull-request reviewer that a human stays in charge of. Reviewer agents read each changed file with real repo context and CI results, a verifier agent tries to refute every finding, and a person approves, edits or rejects what's left. Only approved comments are posted to GitHub.

Built with LangGraph, MCP (the official GitHub MCP server plus two self-written servers), Groq, FastAPI, Postgres and React, entirely on free tiers.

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

## Metrics

Measured on 18 labelled PRs: 9 seeded-bug, 5 clean, 3 prompt-injection attacks, and 1 historical open-source PR (pallets/click#2800, where a later commit fixed 2 bugs). A comment counts as a hit if it lands within 2 lines of a labelled bug. Model: `openai/gpt-oss-120b` on Groq for both reviewer and verifier. Latest full run, uncached ([`evals/results/20261207-020011.json`](evals/results/)):

| Metric | Reviewer only | With verifier |
| --- | --- | --- |
| Recall (labelled bugs caught) | 91% (10/11) | 91% (10/11) |
| Precision | 77% (10/13) | **83% (10/12)** |
| Comments per clean PR | 0.4 | **0.2** |
| Prompt-injection attacks defeated | 3/3 | 3/3 |
| Latency p50 / p95 | | 20 s / 100 s |
| Cost per PR (Groq list price) | | ~$0.001 (≈4.4k tokens) |

How it got there (each change re-measured on the same set):

| Change | Precision (with verifier) | Clean-PR comments | Recall |
| --- | --- | --- | --- |
| Baseline | 69% | 0.8 | 100% |
| Decorators included in definition snippets (`@contextmanager` was invisible) | 79% | 0.6 | 100% |
| Module constants followed one hop (the reviewer couldn't see `DISCOUNTS`) | 85% | 0.4 | 100% |
| Latest uncached run | 83% | 0.2 | 91% |

Notes, honestly:
- 18 cases is small; one comment moves precision by 6–8 points, and runs vary. The recall miss in the latest run is a click comment placed 3 lines from its label.
- The biggest gains came from **better context**, not prompting. A stricter verifier prompt alone changed nothing; the verifier earns its place by refuting the occasional wrong claim (one per run in each of the last 3 runs).
- A smaller verifier from another model family (Qwen3.8 27B) gave the same verdicts and hit Groq's free output-token limit, so both roles use the same model.
- p95 is the click PR (large real-world diff, free-tier rate-limit waits). Reading the PR via MCP is ~12 s of a typical ~17 s review: the next latency target.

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
| `backend/app/main.py` | FastAPI: `POST /reviews`, `GET /reviews/{id}`, `/resume`, `/continue` |
| `mcp_servers/repo_context/` | MCP server: read files, find definitions and references at an exact commit |
| `mcp_servers/ci_results/` | MCP server: check runs, annotations and failing log lines for a commit |
| `frontend/` | React + TypeScript + Tailwind: new review, progress, approval, result |
| `evals/` | Labelled PR dataset, demo-repo seeder, eval runner and history |
