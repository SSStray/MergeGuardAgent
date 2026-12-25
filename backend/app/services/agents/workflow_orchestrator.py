from __future__ import annotations

from dataclasses import replace

from app.services.agents.base import BaseAgent
from app.services.agents.ci_debug_agent import CIDebugAgent
from app.services.agents.issue_agent import IssueAgent
from app.services.agents.observer_agent import ObserverAgent
from app.services.agents.planner_agent import PlannerAgent
from app.services.agents.pr_review_agent import PRReviewAgent
from app.services.agents.synthesis_agent import SynthesisAgent
from app.services.workflows.engine import EngineeringWorkflowEngine, WorkflowAnalysisTask, WorkflowTaskRunner


class WorkflowOrchestrator(EngineeringWorkflowEngine, BaseAgent):
    """Compatibility adapter retaining the original workflow dependency types."""

    def __init__(
        self,
        task_runners: dict[str, WorkflowTaskRunner],
        planner: PlannerAgent | None = None,
        observer: ObserverAgent | None = None,
        synthesizer: SynthesisAgent | None = None,
    ) -> None:
        # Preserve legacy entrypoint overrides without changing custom runners or their context.
        adapters = {"issue_analysis": IssueAgent, "pr_review": PRReviewAgent, "ci_debug": CIDebugAgent}
        runners = dict(task_runners)
        for key, adapter in adapters.items():
            task = runners.get(key)
            if isinstance(task, WorkflowAnalysisTask):
                runners[key] = replace(task, analyze=adapter().run)
        super().__init__(runners, planner or PlannerAgent(), observer or ObserverAgent(), synthesizer or SynthesisAgent())
