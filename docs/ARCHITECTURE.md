# Architecture and design decisions

## The problem

A first-pass compliance review is slow and inconsistent. A reviewer reads a policy, checks it against a control framework from memory, writes findings and a remediation plan, and someone else checks the work. This project automates that first pass and keeps the two properties an auditor cares about: every claim is traceable to the document, and nothing changes in another system without a named person approving it.

## Flow

| Step | Node | Reads | Writes | Loop |
|---|---|---|---|---|
| 1 | Coordinator | request | framework, policy type, analysis mode | |
| 2 | Document Reviewer | file | text, chunks, PII, controls in scope, findings with quotes | |
| 3 | Task Planner | findings | prioritised tasks, each tied to a control | |
| 4 | Planner Critic | tasks, findings | verdict, feedback | back to 3, max 2 |
| 5 | Implementer | tasks, reference clauses | owned and dated plan items, corrected draft | |
| 6 | Implementer Critic | plan | verdict, feedback | back to 5, max 2 |
| 7 | Compliance Agent | findings, document, catalog | verified findings, score, coverage | |
| 8 | Compliance Critic | verification issues | verdict | back to 7 (max 2) or back to 3 (once) |
| 9 | Approval Gate | plan | proposed tickets, the human decision | pauses the graph |
| 10 | Remediation Executor | approval | tickets | |
| 11 | Documentation Agent | everything | the report | |

## Decisions and why

**Shared state instead of agent-to-agent messages.** Agents read and write one typed state. The order of work is in the graph, not hidden in prompts, so a run can be replayed, checkpointed and explained step by step.

**Critics are code, not prompts.** Coverage, valid control IDs, due dates inside an SLA, citations that exist, quotes that are in the document: all of these can be checked exactly. Asking a model to grade a model on an exact rule adds cost and a second place to be wrong. A model is used as a judge in one place only, the independent verifier in the Compliance Agent, and its verdict is itself cross-checked.

**Three things a model never decides.** Severity comes from the catalog. The position of a quote comes from the grounding check. The score is arithmetic over verified findings.

**No silent fallback.** If model mode is configured and the provider fails, the run fails with the error. A compliance report that quietly switched from a model to keyword rules would look the same and mean something different. The same rule applies to embeddings and to the tool transport.

**The report is assembled, not generated.** The Documentation Agent formats verified state. It cannot introduce a number or a quote.

**Hybrid retrieval with an agreement filter.** BM25 is strong on exact terms such as control IDs and "rollback". Vectors help with paraphrase. Reciprocal Rank Fusion combines the two rankings without calibrating scores. A control joins the scope on retrieval alone only when both rankers place it in their top 8; controls from the policy-type profile are always assessed.

**Read tools and write tools live in different MCP servers.** The write surface is one small process. The gateway holds the policy on the client side and does not trust a server's description of its own tools.

**Approval is a graph interrupt, not a flag.** The run stops at a checkpoint. Nothing after the gate has executed, so there is nothing to undo if the person says no. The gateway also refuses a write without an approval record for the same run, so the control holds even if a node is wired wrongly.

**Personal data is masked at the door.** The Document Reviewer scans the extracted text and replaces each hit with a same-length mask before the text is stored, chunked or sent to a model, so offsets stay valid and the values the scan catches do not enter the state, the logs, the audit file or a prompt. The scan covers email, phone, Indian PAN and payment cards. It does not catch names or addresses.

**The audit record leaves out the document.** It keeps the SHA-256 of the file, the quoted evidence, every agent decision, every tool call and who approved what.

**Fault injection is a labelled feature.** It is how the loops are tested and demonstrated. Each injected fault is written to the audit trail.

## Files

| Path | Role |
|---|---|
| `config.py` | Settings from environment and `.env`; every mode switch |
| `state.py` | `WorkflowState`, defaults, audit helpers, artifact helpers |
| `models.py` | Pydantic models exchanged between agents and returned by the model |
| `controls.py` | 33 paraphrased SOC 2 Common Criteria controls, policy-type profiles |
| `text_utils.py` | Stemmer, sentence spans with offsets, quote location |
| `analyzers.py` | Deterministic and model assessment, grounding, score, PII scan |
| `llm/client.py` | `LLMClient` protocol, OpenAI-compatible adapter, schema validation and repair |
| `llm/prompts.py` | Every prompt, versioned |
| `rag/chunking.py` | Offset-preserving chunker |
| `rag/bm25.py` | BM25 Okapi |
| `rag/embeddings.py` | Embedding port: MiniLM through Chroma, or offline hashing |
| `rag/vector_store.py` | Chroma collection wrapper |
| `rag/retriever.py` | Hybrid search and Reciprocal Rank Fusion |
| `rag/corpus.py` | Knowledge base: controls plus reference clauses |
| `rag/session.py` | Per-run document retriever cache |
| `tools/registry.py` | The five tools, defined once, with their access class |
| `tools/gateway.py` | Allowlist, access class, approval, audit; MCP and in-process transports |
| `tools/ticket_store.py` | SQLite tickets with an idempotency key |
| `mcp_servers/` | Knowledge server (read) and actions server (write) |
| `agents/` | The nine agents and the two control nodes |
| `workflow.py` | Graph wiring and the three routers |
| `service.py` | `ReviewService`: start, stream, resume, audit record |
| `runs.py` | Run manager: worker threads and event lists for the API |
| `server.py` | FastAPI routes, SSE, exports, probes |
| `web/index.html` | Single-page UI, no build step |
| `streamlit_app.py`, `runner.py` | Streamlit front end and CLI |
| `ocr.py`, `uploads.py`, `exports.py` | OCR, upload validation, DOCX and PDF |

## What it would take to run this for real

1. Postgres or Redis checkpointer and a shared event store, then more than one worker.
2. Authentication, per-tenant isolation, rate limiting and a retention policy for uploads.
3. A real ticketing adapter behind the same `create_remediation_ticket` contract.
4. A labelled evaluation set per policy type, with precision, recall and hallucination rate tracked per model and prompt version.
5. Catalogs for more frameworks, loaded as data, with the same profile mechanism.
6. Tracing per node and per model call, with token cost per run.
