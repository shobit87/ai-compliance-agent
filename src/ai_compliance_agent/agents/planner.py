"""Task Planner: turns findings into a prioritised remediation plan.

Every task names the control it serves, so the critic can check coverage mechanically and
an auditor can trace a task back to a finding.
"""

from __future__ import annotations

from ai_compliance_agent.controls import CONTROL_INDEX
from ai_compliance_agent.llm import prompts
from ai_compliance_agent.llm.client import get_llm, llm_enabled
from ai_compliance_agent.models import SEVERITY_WEIGHT, PlanTask, TaskPlan
from ai_compliance_agent.state import (
    WorkflowState,
    append_history,
    begin,
    fault_enabled,
    update_tasks,
)

AGENT = "TaskPlanner"
PRIORITY_BY_SEVERITY = {"critical": "P1", "high": "P1", "medium": "P2", "low": "P3"}


def _extra_observations(state: WorkflowState) -> list[str]:
    extra = []
    if state["pii_findings"]:
        kinds = sorted({item["kind"] for item in state["pii_findings"]})
        extra.append(
            f"The document contains {len(state['pii_findings'])} personal-data item(s) "
            f"({', '.join(kinds)}) that should be removed or masked."
        )
    return extra


def _deterministic_plan(state: WorkflowState) -> TaskPlan:
    findings = state["compliance_findings"]
    open_findings = sorted(
        (f for f in findings if f["status"] != "met"),
        key=lambda f: (-SEVERITY_WEIGHT[f["severity"]], f["status"] != "gap", f["control_id"]),
    )
    tasks: list[PlanTask] = []

    def add(title: str, control_ids: list[str], priority: str, rationale: str) -> None:
        tasks.append(
            PlanTask(
                task_id=f"T{len(tasks) + 1}",
                title=title,
                control_ids=control_ids,
                priority=priority,  # type: ignore[arg-type]
                rationale=rationale,
            )
        )

    if findings:
        for finding in open_findings:
            verb = "Add" if finding["status"] == "gap" else "Complete"
            missing = ", ".join(finding["missing_elements"][:3])
            detail = f": cover {missing}" if missing else ""
            add(
                f"{verb} {finding['control_name'].lower()} ({finding['control_id']}){detail}",
                [finding["control_id"]],
                PRIORITY_BY_SEVERITY[finding["severity"]],
                finding["finding"],
            )
        met = [f["control_id"] for f in findings if f["status"] == "met"]
        if met:
            add(
                "Retain evidence for controls the document already addresses",
                met,
                "P3",
                "Met controls still need operating evidence at audit time.",
            )
    else:
        # No document: produce a readiness checklist from the controls in scope.
        for item in state["control_scope"]:
            control = CONTROL_INDEX[item["control_id"]]
            add(
                f"Collect evidence for {control.name.lower()} ({control.control_id}): "
                + ", ".join(control.evidence_examples),
                [control.control_id],
                PRIORITY_BY_SEVERITY[control.severity],
                control.objective,
            )

    for observation in _extra_observations(state):
        add("Remove or mask personal data found in the document", [], "P1", observation)
    if open_findings:
        add(
            "Re-run this review on the corrected document to confirm closure",
            [],
            "P3",
            "Closure should be verified, not assumed.",
        )
    return TaskPlan(tasks=tasks)


def _llm_plan(state: WorkflowState) -> TaskPlan:
    plan, usage = get_llm().complete_structured(
        agent=AGENT,
        system=prompts.PLANNER_SYSTEM,
        user=prompts.planner_user(
            state["request"],
            state["compliance_findings"],
            _extra_observations(state),
            state["critic_feedback"].get("planner", []),
        ),
        schema=TaskPlan,
    )
    state["usage"].append(usage.to_dict())
    return plan


def task_planner(state: WorkflowState) -> WorkflowState:
    updated = begin(state)
    use_llm = llm_enabled() and bool(updated["compliance_findings"])
    plan = _llm_plan(updated) if use_llm else _deterministic_plan(updated)

    if (
        fault_enabled(updated, "planner_drop_task")
        and updated["plan_retries"] == 0
        and updated["replan_count"] == 0
    ):
        victim = next((t for t in plan.tasks if t.control_ids and t.priority == "P1"), None)
        if victim:
            plan.tasks.remove(victim)
            append_history(
                updated,
                f"FAULT INJECTED (demo): planner output lost the task for {', '.join(victim.control_ids)}.",
                agent=AGENT,
                action="fault_injection",
            )

    updated["task_plan"] = [task.model_dump() for task in plan.tasks]
    attempt = updated["plan_retries"] - updated["plan_retry_base"] + 1
    update_tasks(updated, [f"[{t.priority}] {t.title}" for t in plan.tasks])
    append_history(
        updated,
        f"TaskPlanner produced {len(plan.tasks)} task(s) on attempt {attempt}"
        + (" using reviewer feedback." if updated["critic_feedback"].get("planner") else "."),
        agent=AGENT,
        action="plan",
    )
    return updated
