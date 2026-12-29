"""CLI entry point. Same service as the API and the UI, printed to the terminal.

    python -m ai_compliance_agent.runner "Review our SOC 2 change management policy" -d samples/change_policy_weak.txt
"""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from ai_compliance_agent.models import ApprovalDecision
from ai_compliance_agent.service import KNOWN_FAULTS, ReviewService

cli = typer.Typer(add_completion=False)
console = Console()

_STATUS_STYLE = {"met": "green", "partial": "yellow", "gap": "red"}
_FAULT_HELP = f"Inject a fault: {', '.join(KNOWN_FAULTS)}"


def _print_event(event: dict) -> None:
    if event["type"] == "node_started":
        console.print(f"[dim]> {event['node']}[/dim]")
    elif event["type"] == "node_finished":
        for message in event["messages"]:
            style = "yellow" if any(w in message for w in ("rejected", "requested revisions", "sent the run back", "FAULT")) else "white"
            console.print(f"  [{style}]{message}[/{style}]")


@cli.command()
def run(
    request: str = typer.Argument(..., help="Compliance request to process"),
    document_path: Path | None = typer.Option(None, "--document-path", "-d", help="PDF, DOCX, TXT, MD or image"),
    approve_as: str | None = typer.Option(None, "--approve-as", help="Approve write actions as this person, no prompt"),
    no_actions: bool = typer.Option(False, "--no-actions", help="Never run write tools"),
    fault: list[str] = typer.Option([], "--fault", help=_FAULT_HELP),
    out: Path | None = typer.Option(None, "--out", help="Write the report (markdown) to this file"),
) -> None:
    """Execute the workflow on a request."""

    if document_path and not document_path.exists():
        raise typer.BadParameter(f"File not found: {document_path}")
    service = ReviewService()
    state = service.run(
        request=request,
        document_path=str(document_path) if document_path else None,
        document_name=document_path.name if document_path else None,
        approval_policy="skip" if no_actions else "manual",
        inject_faults=fault,
        on_event=_print_event,
    )

    pending = service.pending_interrupt(state["run_id"])
    if pending:
        console.print(Panel.fit(pending["message"], title="Approval needed", border_style="blue"))
        for action in pending["actions"]:
            console.print(f"  - {action['title']} (owner {action['owner_role']}, due in {action['due_days']} days)")
        if approve_as:
            decision = ApprovalDecision(decision="approve", approver=approve_as)
        else:
            approved = typer.confirm("Create these tickets?", default=False)
            name = typer.prompt("Your name for the audit trail")
            decision = ApprovalDecision(decision="approve" if approved else "reject", approver=name)
        state = service.resume(state["run_id"], decision, on_event=_print_event)

    table = Table(title=f"Findings ({state.get('analysis_mode')})")
    for column in ("Control", "Severity", "Status", "Verification", "Evidence"):
        table.add_column(column)
    for finding in state["compliance_findings"]:
        quote = finding["evidence"][0]["quote"][:70] if finding["evidence"] else ""
        table.add_row(
            f"{finding['control_id']} {finding['control_name']}",
            finding["severity"],
            f"[{_STATUS_STYLE[finding['status']]}]{finding['status']}[/]",
            finding["verification"],
            quote,
        )
    if state["compliance_findings"]:
        console.print(table)
    console.print(
        f"\n[bold]Score[/bold] {state.get('compliance_score')}   "
        f"[bold]Tickets[/bold] {', '.join(t.get('ticket_id', '?') for t in state['tickets']) or 'none'}   "
        f"[bold]Send backs[/bold] plan {state['plan_retries']}, implementation "
        f"{state['implementation_retries']}, verification {state['verification_retries']}, replan {state['replan_count']}"
    )
    for reason in state["needs_human_review"]:
        console.print(f"[blue]Needs human review:[/blue] {reason}")
    if out:
        out.write_text(state.get("documentation") or "", encoding="utf-8")
        console.print(f"Report written to {out}")


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
