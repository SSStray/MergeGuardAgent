from app.services.agents.base import BaseAgent
from app.services.workflows.engine import WorkflowPlanner


class PlannerAgent(WorkflowPlanner, BaseAgent):
    """Compatibility adapter for WorkflowPlanner. New callers should use the service directly."""
