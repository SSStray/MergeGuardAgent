from app.services.agents.base import BaseAgent
from app.services.workflows.engine import WorkflowConflictChecker


class ObserverAgent(WorkflowConflictChecker, BaseAgent):
    """Compatibility adapter for WorkflowConflictChecker. New callers should use the service directly."""
