"""Guard nodes: the first and last steps of every review.

Pass-throughs on Day 1, wired in now so Day 5 only replaces their bodies:
* guard_input  -> repo allowlist, diff size cap, prompt-injection check on PR content
* guard_output -> comment schema, every comment's line must be in the diff
"""

from app.graph.state import ReviewState


async def guard_input(state: ReviewState) -> dict:
    return {"guard_log": ["input: pass-through (Day 5)"]}


def route_after_input_guard(state: ReviewState) -> str:
    return "end" if state.blocked else "planner"


async def guard_output(state: ReviewState) -> dict:
    return {"guard_log": ["output: pass-through (Day 5)"]}
