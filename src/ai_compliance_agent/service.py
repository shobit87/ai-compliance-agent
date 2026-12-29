"""Application service: the one way to run a review.

The API, the CLI, Streamlit and the tests all go through this class, so none of them
contains workflow logic. It owns the compiled graph and its checkpointer.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from langgraph.types import Command

from ai_compliance_agent.config import get_settings
from ai_compliance_agent.models import ApprovalDecision
from ai_compliance_agent.state import ensure_defaults, now_iso
from ai_compliance_agent.workflow import build_workflow_app

Event = dict[str, Any]
KNOWN_FAULTS = ("fabricated_quote", "planner_drop_task", "implementer_missing_owner")
# Not persisted: the document itself. The audit record keeps its hash and the quoted evidence.
_AUDIT_EXCLUDE = ("document_text", "document_chunks", "corrected_document")


def new_run_id() -> str:
    return f"run-{uuid.uuid4().hex[:10]}"


def public_state(state: dict[str, Any]) -> dict[str, Any]:
    """State as returned by the API: JSON-safe, with defaults filled in."""

    return json.loads(json.dumps(ensure_defaults(dict(state)), default=str))  # type: ignore[arg-type]


def save_audit_record(state: dict[str, Any]) -> Path:
    root = Path(os.getenv("DATA_DIR", str(get_settings().data_dir))) / "runs"
    root.mkdir(parents=True, exist_ok=True)
    record = {k: v for k, v in public_state(state).items() if k not in _AUDIT_EXCLUDE}
    record["saved_at"] = now_iso()
    path = root / f"{state.get('run_id', 'run')}.json"
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


class ReviewService:
    def __init__(self) -> None:
        self.graph = build_workflow_app()

    @staticmethod
    def _config(run_id: str) -> dict[str, Any]:
        return {"configurable": {"thread_id": run_id}, "recursion_limit": 60}

    @staticmethod
    def initial_state(
        *,
        request: str,
        document_path: str | None = None,
        document_name: str | None = None,
        approval_policy: str = "manual",
        inject_faults: list[str] | None = None,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        if approval_policy not in ("manual", "skip"):
            raise ValueError("approval_policy must be 'manual' or 'skip'.")
        faults = [f for f in (inject_faults or []) if f]
        unknown = [f for f in faults if f not in KNOWN_FAULTS]
        if unknown:
            raise ValueError(f"Unknown fault(s): {', '.join(unknown)}")
        return {
            "run_id": run_id or new_run_id(),
            "request": request.strip(),
            "document_path": document_path,
            "original_document_name": document_name,
            "approval_policy": approval_policy,
            "inject_faults": faults,
        }

    # ---- driving the graph --------------------------------------------------------

    def _drive(self, payload: Any, run_id: str) -> Iterator[Event]:
        """Yield one event when a node starts and one when it finishes."""

        seen_history = len(self.get_state(run_id).get("history", []))
        for mode, chunk in self.graph.stream(
            payload, self._config(run_id), stream_mode=["updates", "tasks"]
        ):
            if mode == "tasks":
                if "input" in chunk:
                    yield {"type": "node_started", "node": chunk["name"], "ts": now_iso()}
                continue
            for node, update in chunk.items():
                if node == "__interrupt__":
                    yield {"type": "interrupt", "payload": update[0].value, "ts": now_iso()}
                    continue
                update = update or {}
                history = update.get("history", [])
                event: Event = {
                    "type": "node_finished",
                    "node": node,
                    "ts": now_iso(),
                    "messages": history[seen_history:],
                    "verdict": (update.get("critic_verdicts") or {}).get(
                        {
                            "planner_critic": "planner",
                            "implementer_critic": "implementer",
                            "compliance_critic": "compliance",
                        }.get(node, ""),
                    ),
                    "retries": {
                        "plan": update.get("plan_retries", 0),
                        "implementation": update.get("implementation_retries", 0),
                        "verification": update.get("verification_retries", 0),
                        "replan": update.get("replan_count", 0),
                    },
                }
                seen_history = max(seen_history, len(history))
                yield event

    def stream_start(self, initial: dict[str, Any]) -> Iterator[Event]:
        yield from self._drive(initial, initial["run_id"])

    def stream_resume(self, run_id: str, decision: ApprovalDecision) -> Iterator[Event]:
        if not self.pending_interrupt(run_id):
            raise ValueError(f"Run {run_id} is not waiting for approval.")
        yield from self._drive(Command(resume=decision.model_dump()), run_id)

    # ---- state access -------------------------------------------------------------

    def get_state(self, run_id: str) -> dict[str, Any]:
        return dict(self.graph.get_state(self._config(run_id)).values)

    def pending_interrupt(self, run_id: str) -> dict[str, Any] | None:
        snapshot = self.graph.get_state(self._config(run_id))
        for task in snapshot.tasks:
            for item in task.interrupts:
                return item.value
        return None

    def is_finished(self, run_id: str) -> bool:
        snapshot = self.graph.get_state(self._config(run_id))
        return bool(snapshot.values) and not snapshot.next

    # ---- convenience for the CLI, Streamlit and tests -----------------------------

    def run(
        self,
        *,
        request: str,
        document_path: str | None = None,
        document_name: str | None = None,
        approval_policy: str = "skip",
        inject_faults: list[str] | None = None,
        run_id: str | None = None,
        on_event: Callable[[Event], None] | None = None,
    ) -> dict[str, Any]:
        """Run until the graph finishes or pauses for approval. Returns the state."""

        initial = self.initial_state(
            request=request,
            document_path=document_path,
            document_name=document_name,
            approval_policy=approval_policy,
            inject_faults=inject_faults,
            run_id=run_id,
        )
        for event in self.stream_start(initial):
            if on_event:
                on_event(event)
        return self._finish(initial["run_id"])

    def resume(
        self,
        run_id: str,
        decision: ApprovalDecision,
        on_event: Callable[[Event], None] | None = None,
    ) -> dict[str, Any]:
        for event in self.stream_resume(run_id, decision):
            if on_event:
                on_event(event)
        return self._finish(run_id)

    def _finish(self, run_id: str) -> dict[str, Any]:
        state = ensure_defaults(self.get_state(run_id))  # type: ignore[arg-type]
        if self.is_finished(run_id):
            save_audit_record(state)  # type: ignore[arg-type]
        return state  # type: ignore[return-value]
