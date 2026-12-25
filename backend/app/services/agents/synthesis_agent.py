from app.services.agents.base import BaseAgent
from app.services.workflows.engine import WorkflowMemoBuilder


class SynthesisAgent(WorkflowMemoBuilder, BaseAgent):
    """Compatibility adapter for WorkflowMemoBuilder. New callers should use the service directly."""
