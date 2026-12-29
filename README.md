# AI Compliance Agent

[![ci](https://github.com/shobit87/ai-compliance-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/shobit87/ai-compliance-agent/actions/workflows/ci.yml) ![Python](https://img.shields.io/badge/python-3.10%2B-blue) ![LangGraph](https://img.shields.io/badge/LangGraph-multi--agent-purple)

A multi-agent LangGraph workflow that reviews a policy document against a SOC 2 control catalog and returns evidence-backed findings, a remediation plan, a corrected draft and an audit trail. It selects the controls in scope with hybrid retrieval, verifies every quote against the document, and will not run a write tool until a person approves.

> This project assists document review. It is not legal advice, an audit opinion, or proof of compliance.

## What it does

1. **Nine agents, one job each.** Coordinator, Document Reviewer, Task Planner, Planner Critic, Implementer, Implementer Critic, Compliance Agent, Compliance Critic, Documentation Agent. They share a typed state and never call each other.
2. **Three real critic loops.** A critic that rejects sends the work back with its reasons. Each loop is bounded by a counter, and a run that still fails after its retries is flagged for human review instead of passing silently.
3. **Grounded findings.** Every finding names a catalog control and quotes the document. A quote that is not in the document is caught by the grounding check and removed.
4. **Hybrid RAG.** BM25 and Chroma vector search, fused with Reciprocal Rank Fusion, over the 33-control catalog and a reference clause library.
5. **MCP tools behind a gateway.** Two MCP servers (read-only knowledge, write actions). The gateway enforces an allowlist, read/write classes and human approval for writes, and audits every call.
6. **Human approval gate.** The graph pauses with a LangGraph interrupt before any ticket is created.
7. **Two engines, chosen explicitly.** `deterministic` (offline, repeatable, used by tests) or `llm` (Groq by default, any OpenAI-compatible endpoint). A failed model call fails the run. It is never swapped for the other engine.
8. **OCR.** Scanned images and PDFs without a text layer go through Tesseract.

## Architecture

```text
coordinator -> document_reviewer -> task_planner <-> planner_critic
                                         ^                |
                                         | replan         v
                                         |           implementer <-> implementer_critic
                                         |                                |
                                         |                                v
                                    compliance_critic <-> compliance_agent
                                         |
                                         v
          approval_gate (human) -> remediation_executor -> documentation_agent
```

```text
web UI / Streamlit / CLI
        |
   FastAPI routes (thin)          server.py
        |
   RunManager + ReviewService     runs.py, service.py
        |
   LangGraph workflow             workflow.py, agents/
     |            |            |
   LLM port     Hybrid RAG   Tool gateway -> MCP servers (knowledge, actions)
   llm/         rag/         tools/, mcp_servers/
```

More detail in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). The control catalog is described in [SOC2_control_catalog.md](SOC2_control_catalog.md).

## Setup (Windows)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,prod]"
Copy-Item .env.example .env
```

Or `.\tasks.ps1 install`, which does the same.

OCR needs the Tesseract binary. Install it, then set `TESSERACT_CMD` in `.env` to the full path of `tesseract.exe`. Everything else works without it.

## Configure

`.env` controls the run. The defaults need no key.

| Setting | Values | Meaning |
|---|---|---|
| `COMPLIANCE_ANALYZER` | `deterministic`, `llm` | Offline rules or model-backed agents |
| `LLM_PROVIDER`, `GROQ_API_KEY`, `LLM_MODEL` | `groq`, `openai` | Model access for `llm` mode |
| `EMBEDDING_PROVIDER` | `minilm`, `hashing` | Real MiniLM vectors (one download) or offline lexical vectors |
| `TOOL_TRANSPORT` | `mcp`, `inprocess` | Tools in MCP server processes or as direct calls |
| `TOOL_ALLOWLIST` | tool names | Remove a name to block that tool |

Check everything before a demo:

```powershell
.\.venv\Scripts\python.exe scripts\check_setup.py
```

## Run

```powershell
.\tasks.ps1 run          # web UI and API on http://127.0.0.1:8000
.\tasks.ps1 streamlit    # second front end
.\.venv\Scripts\python.exe -m ai_compliance_agent.runner "Review our SOC 2 change management policy" -d samples\change_policy_weak.txt
```

API docs are at `/docs`. Main endpoints:

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/v1/reviews` | Start a review (multipart: `request_text`, `document` or `sample`) |
| GET | `/api/v1/reviews/{id}/events` | Server-sent events, one per agent start and finish |
| GET | `/api/v1/reviews/{id}` | Status and full state |
| POST | `/api/v1/reviews/{id}/approval` | Approve or reject the proposed write actions |
| GET | `/api/v1/reviews/{id}/export` | Report or corrected draft as DOCX, PDF, MD; audit record as JSON |
| GET | `/api/v1/controls/search` | Retrieval playground: BM25, vector and fused rankings |
| GET | `/healthz`, `/readyz` | Liveness and readiness |

## Docker

```powershell
docker compose up --build
```

The image installs Tesseract, runs as a non-root user and serves through Gunicorn with a Uvicorn worker on port 8000. `.github/workflows/cd.yml` builds the image, pushes it to Azure Container Registry and deploys it to Azure Container Apps on a manual trigger.

## Test

```powershell
.\tasks.ps1 test
```

The suite runs offline. It covers retrieval, the analyzers, the model client (mocked transport, including the repair retry), the tool gateway on both transports, the three critic loops with injected faults, model mode with a scripted model that hallucinates on purpose, the API end to end, exports and OCR.

## Fault injection

The UI has a "Demo: inject faults" section, and the API and CLI accept the same names. Each fault corrupts one agent's output once, and is logged in the audit trail as `FAULT INJECTED`. It exists to show a critic catching a bad output on demand, and it is how the loops are tested.

| Fault | What breaks | Who catches it |
|---|---|---|
| `fabricated_quote` | Reviewer cites text that is not in the document | Compliance Agent and Compliance Critic |
| `planner_drop_task` | Planner loses a high priority task | Planner Critic |
| `implementer_missing_owner` | Implementer omits owner and evidence | Implementer Critic |

## Limitations

- The catalog covers the SOC 2 Common Criteria only, paraphrased. A request that names GDPR, HIPAA, ISO 27001 or PCI DSS is told so and reviewed against SOC 2.
- The deterministic engine matches expected concepts lexically, sentence by sentence. It is transparent keyword evidence, not an AI model.
- `hashing` embeddings capture word overlap, not meaning. Use `minilm` for semantic retrieval.
- Model-backed findings can be wrong and need human review. The grounding check proves a quote exists; it does not prove the quote means what the model says.
- Run state and the checkpointer are in process memory, so the server runs one worker. Scaling out needs a shared checkpointer and event store.
- Tickets go to a local SQLite table that stands in for Jira or ServiceNow.
- The personal data scan covers email, phone, Indian PAN and payment card numbers. Names and addresses are not detected or masked.
- No authentication, rate limiting or retention controls. Add them before exposing this beyond a demo.
