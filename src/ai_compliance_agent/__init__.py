"""AI Compliance Agent package."""

__version__ = "2.0.0"
__all__ = ["build_workflow_app", "__version__"]


def __getattr__(name: str):
    # Lazy on purpose: the MCP tool servers import this package and must not pay for
    # (or depend on) LangGraph just to answer a catalog lookup.
    if name == "build_workflow_app":
        from ai_compliance_agent.workflow import build_workflow_app

        return build_workflow_app
    raise AttributeError(name)
