"""Pre-demo check. Run this before an interview:  python scripts/check_setup.py

It exercises every external dependency once and prints PASS or FAIL for each, so nothing
fails for the first time in front of an audience.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pydantic import BaseModel  # noqa: E402

from ai_compliance_agent.config import get_settings  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str):
    def wrap(fn):
        started = time.perf_counter()
        try:
            detail = fn() or ""
            ok = True
        except Exception as exc:
            detail, ok = f"{type(exc).__name__}: {exc}", False
        elapsed = time.perf_counter() - started
        results.append((name, ok, f"{detail} ({elapsed:.1f}s)"))
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail} ({elapsed:.1f}s)")

    return wrap


settings = get_settings()
print(
    f"mode={settings.analysis_mode_label} embeddings={settings.embedding_provider} "
    f"tools={settings.tool_transport}\n"
)


@check("Embeddings and knowledge index")
def _embeddings():
    from ai_compliance_agent.rag.corpus import get_knowledge_retriever

    retriever = get_knowledge_retriever()
    top = retriever.search("who approves a change before deployment", 1, kind="control")[0]
    return f"{len(retriever)} documents indexed with {retriever.embedder_name}; top hit {top.id}"


@check("Tool gateway round trip")
def _tools():
    from ai_compliance_agent.tools.gateway import ToolGateway

    result, records = ToolGateway().call("get_control", {"control_id": "CC8.1"}, run_id="check")
    return f"{records[0]['transport']} transport returned {result['name']} in {records[0]['duration_ms']} ms"


@check("OCR (Tesseract)")
def _ocr():
    from ai_compliance_agent import ocr

    sample = Path(__file__).resolve().parents[1] / "samples" / "scanned_change_policy.png"
    result = ocr.ocr_image_file(sample)
    return f"confidence {result.mean_confidence}, variant {result.variant}"


@check("Model provider")
def _llm():
    if settings.compliance_analyzer != "llm":
        return "skipped, COMPLIANCE_ANALYZER=deterministic"
    from openai import OpenAI

    from ai_compliance_agent.llm.client import get_llm

    listing = OpenAI(api_key=settings.llm_api_key, base_url=settings.resolved_base_url).models.list()
    available = sorted(model.id for model in listing.data)
    if settings.resolved_model not in available:
        raise RuntimeError(
            f"model '{settings.resolved_model}' is not available to this key. "
            f"Set LLM_MODEL to one of: {', '.join(available)}"
        )

    class Ping(BaseModel):
        answer: str

    reply, usage = get_llm().complete_structured(
        agent="check", system="Reply in JSON.", user='Return {"answer": "ready"}', schema=Ping
    )
    return f"{usage.model} answered '{reply.answer}' in {usage.latency_ms} ms, attempts {usage.attempts}"


@check("Full review on the weak sample policy")
def _review():
    from ai_compliance_agent.service import ReviewService

    sample = Path(__file__).resolve().parents[1] / "samples" / "change_policy_weak.txt"
    state = ReviewService().run(
        request="Review our SOC 2 change management policy",
        document_path=str(sample),
        approval_policy="skip",
    )
    return (
        f"{len(state['compliance_findings'])} controls, score {state['compliance_score']}, "
        f"verdicts {state['critic_verdicts']}"
    )


failed = [name for name, ok, _ in results if not ok]
print("\nAll checks passed." if not failed else f"\nFailed: {', '.join(failed)}")
sys.exit(1 if failed else 0)
