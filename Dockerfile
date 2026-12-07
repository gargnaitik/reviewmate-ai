# ReviewMate: one container = FastAPI + LangGraph API and both self-written MCP
# servers (repo_context, ci_results). Build context: repo root.
#
# The MCP servers listen on 127.0.0.1:8010 inside the container only; the API
# still talks to them over streamable HTTP with a bearer token, exactly as it
# would if they were separate services. One free-tier service, one cold start.
FROM python:3.12-slim

# git: repo_context makes shallow checkouts of the PR's head commit
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1

WORKDIR /app
# Dependencies first: these layers stay cached until a pyproject/uv.lock changes
COPY backend/pyproject.toml backend/uv.lock backend/.python-version backend/
RUN cd backend && uv sync --frozen --no-dev --no-install-project
COPY mcp_servers/pyproject.toml mcp_servers/uv.lock mcp_servers/.python-version mcp_servers/
RUN cd mcp_servers && uv sync --frozen --no-dev --no-install-project

COPY backend/app backend/app
COPY mcp_servers/common mcp_servers/common
COPY mcp_servers/repo_context mcp_servers/repo_context
COPY mcp_servers/ci_results mcp_servers/ci_results
COPY mcp_servers/all_servers.py mcp_servers/
COPY scripts/start.sh ./start.sh

RUN useradd --create-home --uid 10001 app && chown -R app /app
USER app
ENV PORT=8000 REPO_CACHE_DIR=/tmp/reviewmate-repos
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/health')"
CMD ["bash", "start.sh"]
