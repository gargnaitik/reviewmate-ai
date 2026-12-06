#!/usr/bin/env bash
# Run both self-written MCP servers locally on :8010 (/repo_context/mcp, /ci_results/mcp).
# Uses your GitHub CLI login for API calls and job logs unless GITHUB_TOKEN is set.
set -euo pipefail
cd "$(dirname "$0")/../mcp_servers"
export GITHUB_TOKEN="${GITHUB_TOKEN:-$(gh auth token)}"
exec uv run python all_servers.py
