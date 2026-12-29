# Five minute demo

Before you start: `python scripts/check_setup.py` should print "All checks passed". Then `.\tasks.ps1 run` and open http://127.0.0.1:8000.

## 1. The happy path (90 seconds)

Leave the request as it is and the sample on "weak change policy". Click **Run review**.

Say: "The request goes through nine agents. Watch the strip. Each box lights up as that agent runs, and the log shows what it decided."

When it stops at the Approval Gate: "The analysis is done and so far it has only read. It wants to create five tickets. That is a write, so the graph is paused at a checkpoint until I decide."

Open **Findings**. Click a quote. "Every finding names a control and quotes the document. Clicking the quote takes me to the exact characters it came from."

Type your name and approve. "Now the write tool runs, through the MCP actions server, stamped with my name."

## 2. A critic catching a bad output (90 seconds)

Open **Demo: inject faults**, tick all three, run again.

Say: "This is fault injection. I am corrupting one output from each stage to show the guardrails are real."

Point at the amber badges as they appear:
- Planner Critic: "The plan lost the task for the critical finding. The critic rejected it and named the missing control."
- Implementer Critic: "An item had no owner and no evidence. Sent back."
- Compliance Critic: "The reviewer cited a sentence that is not in the document. The grounding check failed, the claim was removed, and because that changed a finding the run was sent back to the planner so the plan still covers it."

Open **Audit trail**. "Every one of those decisions is recorded, including the injected faults."

## 3. Retrieval (60 seconds)

Open **Retrieval and tools**. "These are the controls it chose and why. Five are mandatory for a change management policy. The rest were retrieved, and only kept when keyword search and vector search both ranked them highly."

Run the playground query. "Same query, three rankings: BM25, vectors, and the fused result."

Point at the tool calls. "Reads and the one write, which server handled each, and who approved the write."

## 4. A scanned document (30 seconds)

Choose "scanned policy (PDF, OCR)" and run. "This PDF has no text layer. It is rendered, read with Tesseract, and the same pipeline runs. OCR confidence is in the overview."

## 5. Close (30 seconds)

Open **Report**, download the PDF. "The report is assembled from verified state, not generated, so it cannot contain a number the pipeline did not establish."

## If something goes wrong

- Model call fails: the run shows "failed" with the provider error. That is by design. Set `COMPLIANCE_ANALYZER=deterministic` in `.env`, restart, and say so.
- Embedding download fails: set `EMBEDDING_PROVIDER=hashing`, restart.
- MCP servers will not start: set `TOOL_TRANSPORT=inprocess`, restart. Same tools, same policy checks, no subprocess.
