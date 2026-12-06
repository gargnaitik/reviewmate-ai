"""Graph wiring.

    START -> fetch_pr -> guard_input -> planner --Send--> review_file (one per file, parallel)
                |            |            |                    |
            (bad URL)    (blocked)    (no files)        collect_reviews (join)
                v            v            |                    | --Send--> verify_file (one per file
               END          END           |                    |            with findings, parallel)
                                          v                    v                 |
                                     guard_output <------------+-----------------+
                                          |
                                         END

fetch_pr reads the PR and its CI results; review_file pulls code context from
the repo_context MCP server; verify_file tries to refute each finding.
Coming next: human approval and the poster after guard_output (Day 3).
"""

from langgraph.graph import END, START, StateGraph

from app.graph.fetch import fetch_pr
from app.graph.guards import guard_input, guard_output, route_after_input_guard
from app.graph.planner import planner, route_to_reviewers
from app.graph.reviewer import review_file
from app.graph.state import ReviewFileTask, ReviewState, VerifyFileTask
from app.graph.verifier import collect_reviews, route_to_verifiers, verify_file


def build_graph(checkpointer=None):
    g = StateGraph(ReviewState)

    g.add_node("fetch_pr", fetch_pr)
    g.add_node("guard_input", guard_input)
    g.add_node("planner", planner)
    g.add_node("review_file", review_file, input_schema=ReviewFileTask)
    g.add_node("collect_reviews", collect_reviews)
    g.add_node("verify_file", verify_file, input_schema=VerifyFileTask)
    g.add_node("guard_output", guard_output)

    g.add_edge(START, "fetch_pr")
    g.add_conditional_edges("fetch_pr", lambda s: "end" if s.blocked else "guard_input",
                            {"guard_input": "guard_input", "end": END})
    g.add_conditional_edges("guard_input", route_after_input_guard, {"planner": "planner", "end": END})
    g.add_conditional_edges("planner", route_to_reviewers, ["review_file", "guard_output", END])
    g.add_edge("review_file", "collect_reviews")
    g.add_conditional_edges("collect_reviews", route_to_verifiers, ["verify_file", "guard_output"])
    g.add_edge("verify_file", "guard_output")
    g.add_edge("guard_output", END)

    return g.compile(checkpointer=checkpointer)
