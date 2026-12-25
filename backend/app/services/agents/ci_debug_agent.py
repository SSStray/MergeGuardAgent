from typing import Any

from app.services.agents.base import BaseAgent
from app.services.analysis import CI_DEBUG_SPEC, SkillAnalysisRunner
from app.services.analysis.ci_debug import CIDebugRules
from app.services.llm.client import LLMClient


class CIDebugAgent(CIDebugRules, BaseAgent):
    """Compatibility adapter for CI_DEBUG_SPEC, including the legacy rule helpers."""

    name = "ci_debug_agent"
    description = "分析 workflow 失败日志，并提出排查步骤。"
    available_tools = ["get_workflow_run", "get_workflow_logs", "extract_failed_log_sections"]

    def __init__(self, llm: LLMClient | None = None) -> None:
        self.llm = llm or LLMClient()

    async def run(self, input_data: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        return await SkillAnalysisRunner(llm=self.llm).run(CI_DEBUG_SPEC, input_data, context)
