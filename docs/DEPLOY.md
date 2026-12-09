# Deploying ReviewMate AI (free tiers)

| Part | Host | Notes |
| --- | --- | --- |
| API + both MCP servers | Render free web service (Docker) | One container; sleeps after ~15 min idle, ~30–60 s cold start |
| Postgres (LangGraph checkpoints) | Neon free | Use the **direct** (non-pooled) connection string |
| Frontend | Vercel (static Vite build) | Never sleeps; pings `/health` on load to wake the API |
| Tracing | LangSmith | Project `reviewmate-ai` |

Order matters a little: Neon first (Render needs its URL), then Render (Vercel needs its URL), then set Render's `CORS_ORIGINS` to the Vercel URL.

## 1. GitHub token

Create a **fine-grained** personal access token (Settings → Developer settings → Fine-grained tokens):

- Repository access: **only** `reviewmate-shop-demo`
- Permissions: Pull requests **read and write**; Contents, Checks, Actions, Metadata **read**
- Expiry: 30–90 days

The API posts reviews as the token's owner, and only to repos in `ALLOWED_REPOS`. Scoping the token to the demo repo is the second lock: even a bug in the allowlist can't post elsewhere.

## 2. Neon

1. Create a project in the region closest to Render's (the blueprint uses Singapore).
2. Copy the **direct** connection string (not the `-pooler` host) and add `?sslmode=require` if it isn't there.

Tables are created on first start (`AsyncPostgresSaver.setup()`).

## 3. Render

1. Push this repo to GitHub.
2. Render → New → Blueprint → pick the repo. It reads [`render.yaml`](../render.yaml).
3. Fill in the prompted values: `DATABASE_URL`, `GROQ_API_KEY`, `GITHUB_TOKEN`, `LANGSMITH_API_KEY`, and `CORS_ORIGINS` (put a placeholder until step 4).
4. Wait for `/health` to return `{"status":"ok"}` at `https://<service>.onrender.com/health`.

`autoDeployTrigger: checksPass` means later pushes deploy only after CI passes.

## 4. Vercel

1. New Project → import the repo → **Root Directory: `frontend`** (framework preset: Vite).
2. Environment variable: `VITE_API_URL=https://<service>.onrender.com` (no trailing slash).
3. Deploy, then set Render's `CORS_ORIGINS` to the Vercel URL (comma-separate several).

## 5. Smoke test

1. Open the Vercel URL and use the demo PR link.
2. The review should pause for approval within ~1 minute (longer on a cold start).
3. Approve a comment and check it appears on the PR.
4. Find the run in LangSmith by its review id (`metadata.thread_id`).

## 6. Automatic reviews (GitHub Action, optional)

1. Generate a random secret: `openssl rand -hex 32`.
2. Render → `ACTION_TOKEN` = that secret (redeploys).
3. On the repo to review: Settings → Secrets and variables → Actions → `REVIEWMATE_TOKEN` = the same secret.
4. Add the workflow from the README ("Automatic review on every PR") as `.github/workflows/reviewmate.yml`.

Open or push to a PR: a comment with the approval link appears within a minute or two (the API may need to wake up first).

## Local equivalents

```bash
export GITHUB_TOKEN=$(gh auth token)
docker compose up --build          # Postgres + the production API image on :8000
cd frontend && npm run dev         # http://localhost:5173
```
