"""Tool gateway: the single door every tool call goes through.

What it enforces, in this order:
1. Allowlist. A tool that is not in TOOL_ALLOWLIST cannot be called, whoever asks.
2. Access class. Each tool is read or write, declared in our registry.
3. Approval. A write tool needs an approval record from a human for this run.
4. Server honesty (MCP transport). If our policy says a tool is read-only, the server
   must also declare it read-only, otherwise the call is refused.
5. Audit. Every call, allowed or refused, produces a record that lands in the audit trail.

Transports: `mcp` talks to the two MCP servers over stdio in separate processes.
`inprocess` calls the same functions directly. Chosen by TOOL_TRANSPORT, never switched
automatically.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ai_compliance_agent.config import Settings, get_settings
from ai_compliance_agent.tools.registry import SERVER_MODULES, TOOLS, ToolSpec


class ToolError(RuntimeError):
    pass


class ToolNotAllowed(ToolError):
    pass


class ApprovalRequired(ToolError):
    pass


@dataclass
class ToolCallRecord:
    tool: str
    server: str
    access: str
    transport: str
    ok: bool
    duration_ms: int
    args: dict[str, Any]
    approved_by: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ToolBatch:
    results: list[dict[str, Any]] = field(default_factory=list)
    records: list[dict[str, Any]] = field(default_factory=list)


def _summarise(args: dict[str, Any]) -> dict[str, Any]:
    """Short, loggable view of the arguments. Long text is truncated."""

    summary = {}
    for key, value in args.items():
        text = str(value)
        summary[key] = text if len(text) <= 80 else text[:77] + "..."
    return summary


def _run_sync(coro: Any) -> Any:
    """Run a coroutine from sync code, whether or not this thread already has a loop."""

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _server_env(settings: Settings) -> dict[str, str]:
    """Least privilege: tool servers get what they need to run, and not the model API key."""

    from mcp.client.stdio import get_default_environment

    env = get_default_environment()
    src_root = str(Path(__file__).resolve().parents[2])
    existing = os.environ.get("PYTHONPATH", "")
    env["PYTHONPATH"] = src_root + (os.pathsep + existing if existing else "")
    env["DATA_DIR"] = str(Path(os.getenv("DATA_DIR", str(settings.data_dir))).resolve())
    env["EMBEDDING_PROVIDER"] = settings.embedding_provider
    env["PYTHONIOENCODING"] = "utf-8"
    return env


class ToolGateway:
    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self.transport = self._settings.tool_transport

    # ---- policy -------------------------------------------------------------------

    def _authorize(self, name: str, approval: dict[str, Any] | None, run_id: str) -> ToolSpec:
        spec = TOOLS.get(name)
        if spec is None or name not in self._settings.allowed_tools:
            raise ToolNotAllowed(f"Tool '{name}' is not on the allowlist.")
        if spec.access == "write":
            if (
                not approval
                or approval.get("decision") != "approve"
                or not str(approval.get("approver", "")).strip()
            ):
                raise ApprovalRequired(f"Write tool '{name}' needs human approval.")
            if approval.get("run_id") != run_id:
                raise ApprovalRequired(f"Approval for '{name}' belongs to a different run.")
        return spec

    # ---- public API ---------------------------------------------------------------

    def call_many(
        self,
        calls: list[tuple[str, dict[str, Any]]],
        *,
        run_id: str = "",
        approval: dict[str, Any] | None = None,
    ) -> ToolBatch:
        """Run calls in order. Policy failures raise before anything is executed."""

        batch = ToolBatch()
        prepared: list[tuple[ToolSpec, dict[str, Any]]] = []
        for name, args in calls:
            try:
                spec = self._authorize(name, approval, run_id)
            except ToolError as exc:
                known = TOOLS.get(name)
                batch.records.append(
                    ToolCallRecord(
                        tool=name,
                        server=known.server if known else "unknown",
                        access=known.access if known else "unknown",
                        transport=self.transport,
                        ok=False,
                        duration_ms=0,
                        args=_summarise(args),
                        error=str(exc),
                    ).to_dict()
                )
                exc.records = batch.records  # type: ignore[attr-defined]
                raise
            final_args = dict(args)
            if spec.access == "write":
                # The gateway, not the agent, stamps who approved and for which run.
                final_args["approved_by"] = str(approval["approver"])  # type: ignore[index]
                final_args["run_id"] = run_id
            prepared.append((spec, final_args))

        if not prepared:
            return batch
        approver = str((approval or {}).get("approver", ""))
        if self.transport == "inprocess":
            outcomes = [self._call_inprocess(spec, args) for spec, args in prepared]
        else:
            outcomes = _run_sync(self._call_mcp(prepared))

        first_error: str | None = None
        for (spec, args), (result, error, elapsed) in zip(prepared, outcomes, strict=True):
            batch.records.append(
                ToolCallRecord(
                    tool=spec.name,
                    server=spec.server,
                    access=spec.access,
                    transport=self.transport,
                    ok=error is None,
                    duration_ms=elapsed,
                    args=_summarise(args),
                    approved_by=approver if spec.access == "write" else "",
                    error=error or "",
                ).to_dict()
            )
            batch.results.append(result or {})
            if error and first_error is None:
                first_error = f"{spec.name}: {error}"
        if first_error:
            failure = ToolError(first_error)
            failure.records = batch.records  # type: ignore[attr-defined]
            raise failure
        return batch

    def call(
        self, name: str, args: dict[str, Any], *, run_id: str = "", approval: dict | None = None
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        batch = self.call_many([(name, args)], run_id=run_id, approval=approval)
        return batch.results[0], batch.records

    # ---- transports ---------------------------------------------------------------

    @staticmethod
    def _call_inprocess(spec: ToolSpec, args: dict[str, Any]) -> tuple[dict | None, str | None, int]:
        started = time.perf_counter()
        try:
            result = spec.fn(**args)
            return result, None, int((time.perf_counter() - started) * 1000)
        except Exception as exc:
            return None, f"{type(exc).__name__}: {exc}", int((time.perf_counter() - started) * 1000)

    async def _call_mcp(
        self, prepared: list[tuple[ToolSpec, dict[str, Any]]]
    ) -> list[tuple[dict | None, str | None, int]]:
        from mcp import Client, StdioServerParameters

        outcomes: list[tuple[dict | None, str | None, int] | None] = [None] * len(prepared)
        by_server: dict[str, list[int]] = {}
        for position, (spec, _) in enumerate(prepared):
            by_server.setdefault(spec.server, []).append(position)

        env = _server_env(self._settings)
        for server_name, positions in by_server.items():
            params = StdioServerParameters(
                command=sys.executable, args=["-m", SERVER_MODULES[server_name]], env=env
            )
            try:
                async with Client(params, read_timeout_seconds=60) as client:
                    listed = {tool.name: tool for tool in (await client.list_tools()).tools}
                    for position in positions:
                        spec, args = prepared[position]
                        started = time.perf_counter()
                        error: str | None = None
                        result: dict | None = None
                        declared = listed.get(spec.name)
                        read_only = bool(
                            declared and declared.annotations and declared.annotations.read_only_hint
                        )
                        if declared is None:
                            error = f"server '{server_name}' does not expose this tool"
                        elif spec.access == "read" and not read_only:
                            error = "policy says read-only but the server does not declare it so"
                        else:
                            try:
                                reply = await client.call_tool(spec.name, args)
                                if reply.is_error:
                                    error = _first_text(reply) or "tool reported an error"
                                else:
                                    result = _decode(reply)
                            except Exception as exc:
                                error = f"{type(exc).__name__}: {exc}"
                        elapsed = int((time.perf_counter() - started) * 1000)
                        outcomes[position] = (result, error, elapsed)
            except Exception as exc:
                message = f"MCP server '{server_name}' failed: {type(exc).__name__}: {exc}"
                for position in positions:
                    if outcomes[position] is None:
                        outcomes[position] = (None, message, 0)
        return [outcome or (None, "not executed", 0) for outcome in outcomes]


def _first_text(reply: Any) -> str:
    for block in reply.content or []:
        text = getattr(block, "text", None)
        if text:
            return str(text)
    return ""


def _decode(reply: Any) -> dict[str, Any]:
    if isinstance(reply.structured_content, dict):
        return reply.structured_content
    text = _first_text(reply)
    try:
        data = json.loads(text) if text else {}
    except json.JSONDecodeError:
        return {"text": text}
    return data if isinstance(data, dict) else {"result": data}


def get_gateway() -> ToolGateway:
    return ToolGateway()
