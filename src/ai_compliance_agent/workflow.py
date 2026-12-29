"""LangGraph wiring: nine agents, two control points, three critic loops.

    coordinator -> document_reviewer -> task_planner <-> planner_critic
                                             ^                |
                                             | (replan)       v
                                             |           implementer <-> implementer_critic
                                             |                                |
                                             |                                v
                                        compliance_critic <-> compliance_agent
                                             |
                                             v
              approval_gate (human) -> remediation_executor -> documentation_agent

Every loop is bounded by a counter in the state, so the graph always terminates.
"""

from __future__ import annotations

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from ai_compliance_agent.agents import (
    approval_gate,
    compliance_agent,
    compliance_critic,
    coordinator,
    document_reviewer,
    documentation_agent,
    implementer,
    implementer_critic,
    planner_critic,
    remediation_executor,
    task_planner,
)
from ai_compliance_agent.state import WorkflowState

NODE_ORDER = [
    "coordinator",
    "document_reviewer",
    "task_planner",
    "planner_critic",
    "implementer",
    "implementer_critic",
    "compliance_agent",
    "compliance_critic",
    "approval_gate",
    "remediation_executor",
    "documentation_agent",
]


def route_after_plan_review(state: WorkflowState) -> str:
    return "revise" if state.get("critic_verdicts", {}).get("planner") == "revise" else "continue"


def route_after_implementation_review(state: WorkflowState) -> str:
    return "revise" if state.get("critic_verdicts", {}).get("implementer") == "revise" else "continue"


def route_after_compliance_review(state: WorkflowState) -> str:
    verdict = state.get("critic_verdicts", {}).get("compliance")
    return verdict if verdict in ("revise", "replan") else "continue"


def build_graph() -> StateGraph:
    graph = StateGraph(WorkflowState)
    graph.add_node("coordinator", coordinator)
    graph.add_node("document_reviewer", document_reviewer)
    graph.add_node("task_planner", task_planner)
    graph.add_node("planner_critic", planner_critic)
    graph.add_node("implementer", implementer)
    graph.add_node("implementer_critic", implementer_critic)
    graph.add_node("compliance_agent", compliance_agent)
    graph.add_node("compliance_critic", compliance_critic)
    graph.add_node("approval_gate", approval_gate)
    graph.add_node("remediation_executor", remediation_executor)
    graph.add_node("documentation_agent", documentation_agent)

    graph.add_edge(START, "coordinator")
    graph.add_edge("coordinator", "document_reviewer")
    graph.add_edge("document_reviewer", "task_planner")
    graph.add_edge("task_planner", "planner_critic")
    graph.add_conditional_edges(
        "planner_critic",
        route_after_plan_review,
        {"revise": "task_planner", "continue": "implementer"},
    )
    graph.add_edge("implementer", "implementer_critic")
    graph.add_conditional_edges(
        "implementer_critic",
        route_after_implementation_review,
        {"revise": "implementer", "continue": "compliance_agent"},
    )
    graph.add_edge("compliance_agent", "compliance_critic")
    graph.add_conditional_edges(
        "compliance_critic",
        route_after_compliance_review,
        {"revise": "compliance_agent", "replan": "task_planner", "continue": "approval_gate"},
    )
    graph.add_edge("approval_gate", "remediation_executor")
    graph.add_edge("remediation_executor", "documentation_agent")
    graph.add_edge("documentation_agent", END)
    return graph


def build_workflow_app(checkpointer=None):
    """Compile the graph. A checkpointer is required because the approval gate pauses the run."""

    return build_graph().compile(checkpointer=checkpointer or InMemorySaver())
