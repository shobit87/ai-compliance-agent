"""Planner Critic: a deterministic gate on the plan.

Critics are rule based on purpose. Hard requirements (coverage, valid control IDs,
priorities) are checked by code, so a model is never asked to grade a model on something
that can be verified exactly.
"""

from __future__ import annotations

from ai_compliance_agent.agents.planner import PRIORITY_BY_SEVERITY
from ai_compliance_agent.config import get_settings
from ai_compliance_agent.controls import CONTROL_INDEX
from ai_compliance_agent.state import WorkflowState, append_history, begin, flag_human_review

AGENT = "PlannerCritic"
MAX_TASKS = 25


def review_plan(state: WorkflowState) -> list[str]:
    """Return the list of problems. Empty means the plan passes."""

    tasks = state["task_plan"]
    findings = state["compliance_findings"]
    problems: list[str] = []
    if not tasks:
        return ["The plan has no tasks."]
    if len(tasks) > MAX_TASKS:
        problems.append(f"The plan has {len(tasks)} tasks; keep it to {MAX_TASKS} or fewer.")

    planned: dict[str, list[dict]] = {}
    for task in tasks:
        for control_id in task["control_ids"]:
            if control_id not in CONTROL_INDEX:
                problems.append(f"Task {task['task_id']} names unknown control '{control_id}'.")
            planned.setdefault(control_id, []).append(task)

    for finding in findings:
        if finding["status"] == "met":
            continue
        control_id = finding["control_id"]
        if control_id not in planned:
            problems.append(
                f"No task covers {control_id} ({finding['severity']}, {finding['status']})."
            )
            continue
        expected = PRIORITY_BY_SEVERITY[finding["severity"]]
        best = min(task["priority"] for task in planned[control_id])
        if best > expected:
            problems.append(f"{control_id} is {finding['severity']} severity and needs a {expected} task.")

    titles = [task["title"].strip().lower() for task in tasks]
    if len(set(titles)) != len(titles):
        problems.append("The plan contains duplicate tasks.")
    if state["pii_findings"] and not any("personal data" in title for title in titles):
        problems.append("Personal data was found but no task removes or masks it.")
    return problems


def planner_critic(state: WorkflowState) -> WorkflowState:
    updated = begin(state)
    problems = review_plan(updated)
    limit = get_settings().max_plan_retries

    if not problems:
        updated["critic_feedback"]["planner"] = []
        updated["critic_verdicts"]["planner"] = "approved"
        append_history(
            updated,
            f"PlannerCritic approved planner output ({len(updated['task_plan'])} tasks, "
            "all open findings covered).",
            agent=AGENT,
            action="approve",
        )
        return updated

    updated["critic_feedback"]["planner"] = problems
    used = updated["plan_retries"] - updated["plan_retry_base"]
    if used < limit:
        updated["plan_retries"] += 1
        updated["critic_verdicts"]["planner"] = "revise"
        append_history(
            updated,
            f"PlannerCritic rejected the plan (retry {used + 1} of {limit}): "
            + " ".join(problems),
            agent=AGENT,
            action="reject",
            problems=problems,
        )
    else:
        updated["critic_verdicts"]["planner"] = "escalated"
        flag_human_review(
            updated,
            f"Plan still fails review after {limit} retries: " + " ".join(problems),
            agent=AGENT,
        )
    return updated
