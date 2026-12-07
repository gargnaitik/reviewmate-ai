#!/usr/bin/env bash
# Container entrypoint: MCP servers in the background, API in the foreground.
# If either process exits, the container exits, so the host restarts it
# instead of running an API whose tools are gone.
set -euo pipefail

# Shared secret between the API and the MCP servers. Both live in this
# container, so a fresh random token per start is enough (unless one is set).
export MCP_AUTH_TOKEN="${MCP_AUTH_TOKEN:-$(python -c 'import secrets; print(secrets.token_urlsafe(32))')}"
export REPO_CONTEXT_MCP_URL="http://127.0.0.1:8010/repo_context/mcp"
export CI_RESULTS_MCP_URL="http://127.0.0.1:8010/ci_results/mcp"

(cd /app/mcp_servers && HOST=127.0.0.1 PORT=8010 exec .venv/bin/python all_servers.py) &

for _ in $(seq 1 50); do  # wait up to ~10s for the MCP servers
  python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8010/health')" 2>/dev/null && break
  sleep 0.2
done

(cd /app/backend && exec .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port "${PORT}" \
  --proxy-headers --forwarded-allow-ips='*') &

wait -n
echo "a process exited; stopping container" >&2
exit 1
