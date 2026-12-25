from app.services.agents.base import BaseAgent
from app.services.policies.action_policy import ActionRiskGuard


class SafetyAgent(ActionRiskGuard, BaseAgent):
    """Compatibility adapter for ActionRiskGuard. New callers should use the service directly."""
