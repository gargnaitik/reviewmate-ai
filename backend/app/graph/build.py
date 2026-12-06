"""Graph wiring.

    START -> fetch_pr -> guard_input -> planner --Send--> review_file (one per file, parallel)
                |            |            |                    |
            (bad URL)    (blocked)    (no files)               v
                v            v            +------------> guard_output -> END
               END          END

Coming next: verifier after review_file (Day 2), human approval and the poster
after guard_output (Day 3).
"""

from langgraph.graph import END, START, StateGraph

from app.graph.fetch import fetch_pr
from app.graph.guards import guard_input, guard_output, route_after_input_guard
from app.graph.planner import planner, route_to_reviewers
from app.graph.reviewer import review_file
from app.graph.state import ReviewFileTask, ReviewState


def build_graph(checkpointer=None):
    g = StateGraph(ReviewState)

    g.add_node("fetch_pr", fetch_pr)
    g.add_node("guard_input", guard_input)
    g.add_node("planner", planner)
    g.add_node("review_file", review_file, input_schema=ReviewFileTask)
    g.add_node("guard_output", guard_output)

    g.add_edge(START, "fetch_pr")
    g.add_conditional_edges("fetch_pr", lambda s: "end" if s.blocked else "guard_input",
                            {"guard_input": "guard_input", "end": END})
    g.add_conditional_edges("guard_input", route_after_input_guard, {"planner": "planner", "end": END})
    g.add_conditional_edges("planner", route_to_reviewers, ["review_file", "guard_output", END])
    g.add_edge("review_file", "guard_output")
    g.add_edge("guard_output", END)

    return g.compile(checkpointer=checkpointer)
