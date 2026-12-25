from typing import Any

from app.services.agents.base import BaseAgent
from app.services.analysis import PR_REVIEW_SPEC, SkillAnalysisRunner
from app.services.analysis.pr_review import PRReviewRules
from app.services.llm.client import LLMClient


class PRReviewAgent(PRReviewRules, BaseAgent):
    """Compatibility adapter for PR_REVIEW_SPEC, including the legacy rule helpers."""

    name = "pr_review_agent"
    description = "总结 PR diff，并生成风险点、检查清单和测试建议。"
    available_tools = ["get_pull_request_detail", "get_pull_request_files", "chunk_diff"]

    def __init__(self, llm: LLMClient | None = None) -> None:
        self.llm = llm or LLMClient()

    async def run(self, input_data: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
        return await SkillAnalysisRunner(llm=self.llm).run(PR_REVIEW_SPEC, input_data, context)
