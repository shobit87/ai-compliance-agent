"""FastAPI entrypoint: JSON API, live event stream, exports and the web UI.

Routes are thin. They validate input, call the run manager or a tool function, and shape
the response. No compliance logic lives here.
"""

from __future__ import annotations

import json
import logging
import os
import time
import uuid
from collections.abc import Iterator
from importlib import resources
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse

from ai_compliance_agent import exports
from ai_compliance_agent.config import get_settings
from ai_compliance_agent.controls import SOC2_COMMON_CRITERIA_CONTROLS, control_to_dict
from ai_compliance_agent.models import ApprovalDecision
from ai_compliance_agent.ocr import ocr_available
from ai_compliance_agent.rag.corpus import get_knowledge_retriever
from ai_compliance_agent.runs import TERMINAL, RunManager, TooManyRuns
from ai_compliance_agent.service import KNOWN_FAULTS, public_state
from ai_compliance_agent.tools import registry, ticket_store
from ai_compliance_agent.uploads import UploadValidationError, validate_upload

settings = get_settings()
logging.basicConfig(level=settings.log_level.upper(), format="%(message)s")
logger = logging.getLogger("ai_compliance_agent.api")

app = FastAPI(
    title="AI Compliance Agent",
    version=settings.app_version,
    description="Multi-agent SOC 2 document review with hybrid RAG, MCP tools and human approval.",
)
manager = RunManager()
SAMPLES_DIR = Path(os.getenv("SAMPLES_DIR", str(Path(__file__).resolve().parents[2] / "samples")))


@app.middleware("http")
async def request_context(request: Request, call_next):
    """Attach a request ID and write one structured log line per request."""

    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    started = time.perf_counter()
    response = await call_next(request)
    response.headers["x-request-id"] = request_id
    if request.url.path not in ("/healthz", "/readyz"):
        logger.info(
            json.dumps(
                {
                    "event": "http_request",
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path,
                    "status": response.status_code,
                    "duration_ms": int((time.perf_counter() - started) * 1000),
                }
            )
        )
    return response


# ---- UI and probes ---------------------------------------------------------------------


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
async def landing() -> HTMLResponse:
    page = resources.files("ai_compliance_agent").joinpath("web/index.html").read_text(encoding="utf-8")
    return HTMLResponse(page)


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process is up."""

    return {"status": "ok"}


@app.get("/readyz")
async def readyz() -> JSONResponse:
    """Readiness: the knowledge index is built and the configured mode can actually run."""

    current = get_settings()
    checks: dict[str, Any] = {}
    try:
        checks["knowledge_index"] = len(get_knowledge_retriever()) > 0
    except Exception as exc:
        checks["knowledge_index"] = False
        checks["knowledge_error"] = str(exc)
    checks["llm_configured"] = (
        current.compliance_analyzer == "deterministic" or bool(current.llm_api_key)
    )
    ready = bool(checks["knowledge_index"]) and bool(checks["llm_configured"])
    return JSONResponse(
        {"status": "ready" if ready else "not_ready", "checks": checks},
        status_code=200 if ready else 503,
    )


@app.get("/api/v1/config")
async def config() -> dict[str, Any]:
    current = get_settings()
    samples = sorted(p.name for p in SAMPLES_DIR.iterdir()) if SAMPLES_DIR.exists() else []
    return {
        "version": current.app_version,
        "analysis_mode": current.analysis_mode_label,
        "tool_transport": current.tool_transport,
        "embedding_provider": current.embedding_provider,
        "ocr_available": ocr_available(),
        "samples": samples,
        "faults": list(KNOWN_FAULTS),
        "limits": {
            "max_upload_mb": current.max_upload_mb,
            "max_plan_retries": current.max_plan_retries,
            "max_implementation_retries": current.max_implementation_retries,
            "max_verification_retries": current.max_verification_retries,
        },
        "tools": [
            {
                "name": spec.name,
                "server": spec.server,
                "access": spec.access,
                "allowed": spec.name in current.allowed_tools,
            }
            for spec in registry.TOOLS.values()
        ],
    }


# ---- reviews ---------------------------------------------------------------------------


def _record(run_id: str):
    try:
        return manager.get(run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"Unknown run: {run_id}") from exc


@app.post("/api/v1/reviews", status_code=202)
async def create_review(
    request_text: str = Form(..., min_length=3, max_length=2000),
    document: UploadFile | None = File(None),
    sample: str = Form(""),
    approval_policy: str = Form("manual"),
    inject_faults: str = Form(""),
) -> dict[str, Any]:
    """Start a review. Returns at once with a run ID; progress arrives on the event stream."""

    data: bytes | None = None
    name: str | None = None
    suffix: str | None = None
    if document is not None and document.filename:
        data = await document.read()
        name = Path(document.filename).name
    elif sample:
        path = (SAMPLES_DIR / sample).resolve()
        if path.parent != SAMPLES_DIR.resolve() or not path.is_file():
            raise HTTPException(status_code=400, detail="Unknown sample document.")
        data, name = path.read_bytes(), path.name
    if data is not None:
        try:
            suffix = validate_upload(name or "", data)
        except UploadValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    faults = [f.strip() for f in inject_faults.split(",") if f.strip()]
    try:
        record = manager.start(
            request=request_text,
            document_bytes=data,
            document_name=name,
            suffix=suffix,
            approval_policy=approval_policy,
            inject_faults=faults,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except TooManyRuns as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    return record.summary()


@app.get("/api/v1/reviews")
async def list_reviews() -> dict[str, Any]:
    return {"runs": manager.list()}


@app.get("/api/v1/reviews/{run_id}")
async def get_review(run_id: str) -> dict[str, Any]:
    record = _record(run_id)
    state = public_state(manager.service.get_state(run_id)) if record.events else {}
    return {
        **record.summary(),
        "pending_approval": manager.service.pending_interrupt(run_id)
        if record.status == "awaiting_approval"
        else None,
        "state": state,
    }


@app.get("/api/v1/reviews/{run_id}/events")
def stream_events(run_id: str, request: Request, after: int = 0) -> StreamingResponse:
    """Server-sent events. Closes when the run finishes, fails or pauses for approval.

    A client resumes from `after`, or from the Last-Event-ID header that browsers send
    when an EventSource reconnects by itself, so no event is replayed or lost.
    """

    record = _record(run_id)
    last_event_id = request.headers.get("last-event-id", "")
    start = max(after, int(last_event_id)) if last_event_id.isdigit() else after

    def generate() -> Iterator[str]:
        cursor = start
        while True:
            events = manager.wait_events(run_id, cursor)
            for event in events:
                cursor = event["seq"]
                yield f"id: {cursor}\ndata: {json.dumps(event)}\n\n"
            settled = record.status in TERMINAL or record.status == "awaiting_approval"
            if settled and cursor >= len(record.events):
                yield f"event: end\ndata: {json.dumps({'status': record.status})}\n\n"
                return
            if not events:
                yield ": keep-alive\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/v1/reviews/{run_id}/approval", status_code=202)
async def decide(run_id: str, decision: ApprovalDecision) -> dict[str, Any]:
    """The human decision that releases (or blocks) the write tools for this run."""

    _record(run_id)
    if not decision.approver.strip() or decision.approver == "unknown":
        raise HTTPException(status_code=400, detail="approver is required.")
    try:
        return manager.approve(run_id, decision).summary()
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


_MEDIA = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
    "md": "text/markdown; charset=utf-8",
    "json": "application/json",
}


@app.get("/api/v1/reviews/{run_id}/export")
async def export(run_id: str, what: str = "report", format: str = "docx") -> Response:
    record = _record(run_id)
    if record.status != "completed":
        raise HTTPException(status_code=409, detail="Exports are available when the run has completed.")
    state = public_state(manager.service.get_state(run_id))

    if what == "audit" and format == "json":
        slim = {k: v for k, v in state.items() if k not in ("document_text", "document_chunks")}
        body: bytes = json.dumps(slim, indent=2, ensure_ascii=False).encode("utf-8")
    elif what == "report" and state.get("documentation"):
        report = state["documentation"]
        builders = {
            "docx": exports.report_docx_bytes,
            "pdf": exports.report_pdf_bytes,
            "md": lambda text: text.encode("utf-8"),
        }
        if format not in builders:
            raise HTTPException(status_code=400, detail="format must be docx, pdf or md.")
        body = builders[format](report)
    elif what == "draft" and state.get("corrected_document"):
        draft = state["corrected_document"]
        if format == "docx":
            body = exports.corrected_docx_bytes(draft)
        elif format == "pdf":
            body = exports.corrected_pdf_bytes(draft)
        else:
            raise HTTPException(status_code=400, detail="format must be docx or pdf.")
    else:
        raise HTTPException(status_code=404, detail="Nothing to export for that combination.")

    filename = f"{what}-{run_id}.{format}"
    return Response(
        body,
        media_type=_MEDIA[format],
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ---- knowledge and tools (read only) ---------------------------------------------------


@app.get("/api/v1/controls")
async def controls() -> dict[str, Any]:
    return {"controls": [control_to_dict(c) for c in SOC2_COMMON_CRITERIA_CONTROLS]}


@app.get("/api/v1/controls/search")
def search_controls(q: str, k: int = 6) -> dict[str, Any]:
    """Retrieval playground: the same query through BM25, vectors and the fused ranking."""

    if not q.strip():
        raise HTTPException(status_code=400, detail="q is required.")
    retriever = get_knowledge_retriever()
    k = max(1, min(k, 12))
    return {
        "query": q,
        "embedder": retriever.embedder_name,
        **{
            mode: [
                {"id": hit.id, "name": hit.metadata.get("name", ""), **hit.to_dict(with_text=False)}
                for hit in retriever.search(q, k, mode=mode, kind="control")  # type: ignore[arg-type]
            ]
            for mode in ("hybrid", "bm25", "vector")
        },
    }


@app.get("/api/v1/tickets")
def tickets(run_id: str = "") -> dict[str, Any]:
    return {"tickets": ticket_store.list_tickets(run_id)}
