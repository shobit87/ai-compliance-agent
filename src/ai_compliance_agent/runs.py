"""In-memory run manager for the API.

Each review runs on a worker thread and appends events to its record. The SSE endpoint
reads those events, so the browser sees every agent start and finish as it happens.

Known limit, stated on purpose: records and the checkpointer live in this process. Run a
single worker (see gunicorn.conf.py). Scaling out needs a shared checkpointer (Postgres
or Redis) and a shared event store; the service layer is already the seam for that.
"""

from __future__ import annotations

import logging
import os
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ai_compliance_agent.config import get_settings
from ai_compliance_agent.models import ApprovalDecision
from ai_compliance_agent.service import ReviewService, new_run_id, save_audit_record
from ai_compliance_agent.state import now_iso

logger = logging.getLogger("ai_compliance_agent.runs")
MAX_ACTIVE_RUNS = 4
MAX_KEPT_RUNS = 50
TERMINAL = ("completed", "failed")


class TooManyRuns(RuntimeError):
    pass


@dataclass
class RunRecord:
    run_id: str
    request: str
    document_name: str | None
    status: str = "queued"
    created_at: str = field(default_factory=now_iso)
    events: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    upload_path: Path | None = None
    condition: threading.Condition = field(default_factory=threading.Condition)

    def summary(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "request": self.request,
            "document_name": self.document_name,
            "created_at": self.created_at,
            "events": len(self.events),
            "error": self.error,
        }


class RunManager:
    def __init__(self, service: ReviewService | None = None) -> None:
        self.service = service or ReviewService()
        self._runs: OrderedDict[str, RunRecord] = OrderedDict()
        self._lock = threading.Lock()

    # ---- lifecycle ----------------------------------------------------------------

    def start(
        self,
        *,
        request: str,
        document_bytes: bytes | None,
        document_name: str | None,
        suffix: str | None,
        approval_policy: str,
        inject_faults: list[str],
    ) -> RunRecord:
        with self._lock:
            active = sum(1 for r in self._runs.values() if r.status in ("queued", "running"))
            if active >= MAX_ACTIVE_RUNS:
                raise TooManyRuns(f"{active} reviews are already running. Try again shortly.")
            record = RunRecord(run_id=new_run_id(), request=request, document_name=document_name)
            self._runs[record.run_id] = record
            while len(self._runs) > MAX_KEPT_RUNS:
                self._runs.popitem(last=False)

        if document_bytes is not None:
            uploads = Path(os.getenv("DATA_DIR", str(get_settings().data_dir))) / "uploads"
            uploads.mkdir(parents=True, exist_ok=True)
            record.upload_path = uploads / f"{record.run_id}{suffix or '.txt'}"
            record.upload_path.write_bytes(document_bytes)

        initial = self.service.initial_state(
            request=request,
            document_path=str(record.upload_path) if record.upload_path else None,
            document_name=document_name,
            approval_policy=approval_policy,
            inject_faults=inject_faults,
            run_id=record.run_id,
        )
        self._spawn(record, lambda: self.service.stream_start(initial))
        return record

    def approve(self, run_id: str, decision: ApprovalDecision) -> RunRecord:
        record = self.get(run_id)
        with record.condition:
            if record.status != "awaiting_approval":
                raise ValueError(f"Run {run_id} is {record.status}, not awaiting approval.")
            record.status = "running"
        self._spawn(record, lambda: self.service.stream_resume(run_id, decision))
        return record

    def _spawn(self, record: RunRecord, stream: Callable[[], Iterator[dict[str, Any]]]) -> None:
        thread = threading.Thread(
            target=self._execute, args=(record, stream), name=f"review-{record.run_id}", daemon=True
        )
        thread.start()

    def _emit(self, record: RunRecord, event: dict[str, Any]) -> None:
        with record.condition:
            event["seq"] = len(record.events) + 1
            record.events.append(event)
            record.condition.notify_all()

    def _execute(self, record: RunRecord, stream: Callable[[], Iterator[dict[str, Any]]]) -> None:
        with record.condition:
            record.status = "running"
        try:
            for event in stream():
                self._emit(record, event)
            if self.service.is_finished(record.run_id):
                save_audit_record(self.service.get_state(record.run_id))
                final = "completed"
            elif self.service.pending_interrupt(record.run_id):
                final = "awaiting_approval"
            else:  # pragma: no cover - the graph stopped somewhere unexpected
                final = "failed"
                record.error = "The workflow stopped before finishing."
        except Exception as exc:
            logger.exception("Run %s failed", record.run_id)
            final = "failed"
            record.error = f"{type(exc).__name__}: {exc}"
            self._emit(record, {"type": "error", "message": record.error, "ts": now_iso()})
        finally:
            # The upload is only needed by the Document Reviewer, which has run by now.
            if record.upload_path and record.upload_path.exists():
                record.upload_path.unlink()
        with record.condition:
            record.status = final
        self._emit(record, {"type": "status", "status": final, "ts": now_iso()})

    # ---- reads --------------------------------------------------------------------

    def get(self, run_id: str) -> RunRecord:
        record = self._runs.get(run_id)
        if record is None:
            raise KeyError(run_id)
        return record

    def list(self) -> list[dict[str, Any]]:
        return [record.summary() for record in reversed(self._runs.values())]

    def wait_events(self, run_id: str, after: int, timeout: float = 15.0) -> list[dict[str, Any]]:
        record = self.get(run_id)
        with record.condition:
            if len(record.events) <= after and record.status not in TERMINAL:
                record.condition.wait(timeout)
            return list(record.events[after:])
