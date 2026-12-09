"""One place to build chat models, so tests can swap in a fake and evals can
swap models without touching node code."""

import hashlib
import json
import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Literal, TypeVar

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from app.config import get_settings

ModelRole = Literal["reviewer", "verifier", "explainer"]
T = TypeVar("T", bound=BaseModel)
log = logging.getLogger("reviewmate.llm")


@lru_cache
def get_llm(role: ModelRole = "reviewer") -> BaseChatModel:
    from langchain_groq import ChatGroq

    s = get_settings()
    if not s.groq_api_key:
        raise RuntimeError("GROQ_API_KEY is not set. Put it in backend/.env (see .env.example).")
    if role == "explainer":  # answers a question in a few sentences: short and cheap
        return ChatGroq(model=s.explainer_model, api_key=s.groq_api_key, temperature=0.2, max_retries=2,
                        max_tokens=1_500, reasoning_effort="low")
    model = {"reviewer": s.reviewer_model, "verifier": s.verifier_model}[role]
    return ChatGroq(model=model, api_key=s.groq_api_key, temperature=0, max_retries=3)


def _cache_path(role: ModelRole, schema: type[BaseModel], prompt: str) -> Path | None:
    """Opt-in response cache for evals (LLM_CACHE_DIR). Keyed on model + schema +
    exact prompt, so any prompt or context change misses and calls the model."""
    root = os.getenv("LLM_CACHE_DIR")
    if not root:
        return None
    s = get_settings()
    model = {"reviewer": s.reviewer_model, "verifier": s.verifier_model, "explainer": s.explainer_model}[role]
    key = hashlib.sha256(f"{model}\0{schema.__name__}\0{prompt}".encode()).hexdigest()
    return Path(root) / f"{key}.json"


async def ask(role: ModelRole, schema: type[T], prompt: str, attempts: int = 2) -> tuple[T, dict[str, int]]:
    """Structured output plus token usage (for the cost-per-PR metric).

    method="json_schema" + strict=True makes Groq constrain decoding to the schema,
    so the model cannot return broken JSON (learned on TripMate: function-calling
    mode failed 2 of 12 baseline runs with "tool_use_failed"). include_raw keeps the
    raw message so its usage_metadata isn't lost.
    """
    cache = _cache_path(role, schema, prompt)
    if cache and cache.exists():
        hit = json.loads(cache.read_text())
        return schema.model_validate(hit["parsed"]), {"input": 0, "output": 0, "cached": 1}

    runnable = get_llm(role).with_structured_output(schema, method="json_schema", strict=True, include_raw=True)
    for attempt in range(1, attempts + 1):
        try:
            out = await runnable.ainvoke(prompt)
            if out.get("parsing_error") or out.get("parsed") is None:
                raise ValueError(f"unparseable output: {out.get('parsing_error')}")
            usage = getattr(out["raw"], "usage_metadata", None) or {}
            if cache:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps({"parsed": out["parsed"].model_dump(mode="json")}))
            return out["parsed"], {"input": usage.get("input_tokens", 0), "output": usage.get("output_tokens", 0)}
        except Exception as e:  # noqa: BLE001
            if attempt == attempts:
                raise
            log.warning("%s structured output failed (attempt %d), retrying: %s", schema.__name__, attempt, str(e)[:200])
    raise AssertionError("unreachable")
