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

    # Postgres for LangGraph checkpoints (Day 3)
    database_url: str = "postgresql://reviewmate:reviewmate@localhost:5434/reviewmate"


@lru_cache
def get_settings() -> Settings:
    return Settings()
