from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent

# LangChain/LangSmith read LANGSMITH_* straight from os.environ, not from Settings,
# so export backend/.env into the environment (never overriding real env vars).
load_dotenv(BACKEND_DIR / ".env", override=False)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    groq_api_key: str = ""
    # The reviewer does the hard reasoning, so it gets the largest free model.
    reviewer_model: str = "openai/gpt-oss-120b"
    verifier_model: str = "openai/gpt-oss-120b"
    # "Ask about this comment" chat: a smaller model with its own Groq quota, so
    # questions can't eat into the token budget reviews run on.
    explainer_model: str = "openai/gpt-oss-20b"

    # Official GitHub MCP server (hosted, streamable HTTP). Empty token = use `gh auth token`.
    github_token: str = ""
    github_mcp_url: str = "https://api.githubcopilot.com/mcp/"
    # Self-written MCP servers (streamable HTTP). Defaults match scripts/dev_servers.sh.
    repo_context_mcp_url: str = "http://127.0.0.1:8010/repo_context/mcp"
    ci_results_mcp_url: str = "http://127.0.0.1:8010/ci_results/mcp"
    # Shared secret sent as "Authorization: Bearer ..." to our MCP servers (deployed only)
    mcp_auth_token: str = ""

    # Review limits. They keep one review inside Groq's free tokens-per-minute budget.
    max_files: int = 12  # files reviewed per PR, largest changes first
    max_patch_chars: int = 12_000  # a file's patch above this is skipped, not truncated
    review_concurrency: int = 3  # parallel file reviews
    # Token budget for one review (reviewer + verifier, input + output). The planner
    # skips files it can't afford; verification is skipped once the budget is spent.
    max_review_tokens: int = 80_000

    # Guardrails (app/graph/guards.py)
    max_pr_changed_lines: int = 10_000  # bigger PRs are refused outright, not half-reviewed
    prompt_guard_model: str = "meta-llama/llama-prompt-guard-2-86m"
    prompt_guard_threshold: float = 0.5
    min_confidence: float = 0.5  # reviewer findings below this never reach a human

    # Postgres for LangGraph checkpoints
    database_url: str = "postgresql://reviewmate:reviewmate@localhost:5434/reviewmate"

    # Repos the API may review and post to, "owner/repo,owner/repo". Posting is
    # refused for any repo not listed, so an empty list means nothing is posted.
    allowed_repos: str = ""
    cors_origins: str = "http://localhost:5173"
    # Shared secret for POST /reviews/auto (the GitHub Action). Empty = endpoint off.
    action_token: str = ""
    # Public API limits: every review spends free-tier LLM tokens
    reviews_per_ip: int = 5
    reviews_window_s: int = 600
    reviews_per_day: int = 100
    # "Ask about this comment" limits (app/explain.py)
    questions_per_comment: int = 5
    questions_per_ip: int = 20
    questions_window_s: int = 600
    questions_per_day: int = 500

    @property
    def allowed_repo_set(self) -> set[str]:
        return {r.strip().lower() for r in self.allowed_repos.split(",") if r.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
