from typing import Any

from app.services.agents.base import BaseAgent
from app.services.analysis import ISSUE_TRIAGE_SPEC, SkillAnalysisRunner
from app.services.analysis.issue_triage import IssueTriageRules
from app.services.llm.client import LLMClient


class IssueAgent(IssueTriageRules, BaseAgent):
    """Compatibility adapter for ISSUE_TRIAGE_SPEC, including the legacy rule helpers."""

    name = "issue_analyst_agent"
    description = "分析 GitHub Issue 的分诊结论、优先级、复杂度、负责人、证据和下一步动作。"
    available_tools = ["get_issue_detail", "search_similar_issues", "search_related_code", "search_project_docs", "read_thread_context"]

    def __init__(self, llm: LLMClient | None = None) -> None:
        self.llm = llm or LLMClient()

    async def run(self, input_data: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        return await SkillAnalysisRunner(llm=self.llm).run(ISSUE_TRIAGE_SPEC, input_data, context)
