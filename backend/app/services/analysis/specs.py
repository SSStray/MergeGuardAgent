"""Task contracts and stateless domain rules for single-step analysis."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from app.schemas.analysis import CIDebugOutput, IssueAnalysisOutput, PRReviewOutput
from app.services.analysis.ci_debug import CIDebugRules
from app.services.analysis.issue_triage import IssueTriageRules
from app.services.analysis.pr_review import PRReviewRules
from app.services.llm.prompts import CI_DEBUG_PROMPT, ISSUE_ANALYSIS_PROMPT, PR_REVIEW_PROMPT
from app.services.rag.chunking import chunk_pr_files

Data = dict[str, Any]


@dataclass(frozen=True)
class AnalysisTaskSpec:
    name: str
    skill_name: str
    schema: type[BaseModel]
    system_prompt: str
    input_key: str
    fallback: Callable[..., Data]
    merge: Callable[[Data, Data, Data, Data], Data]
    # Compute derived inputs once for both the fallback and the LLM (e.g. diff chunks).
    extra_inputs: Callable[[Data], Data] | None = None


_issue = IssueTriageRules()
_pr = PRReviewRules()
_ci = CIDebugRules()

ISSUE_TRIAGE_SPEC = AnalysisTaskSpec(
    name="issue_triage",
    skill_name="issue-triage",
    schema=IssueAnalysisOutput,
    system_prompt=ISSUE_ANALYSIS_PROMPT,
    input_key="issue",
    fallback=_issue._fallback_analysis,
    merge=_issue._merge_with_fallback,
)
PR_REVIEW_SPEC = AnalysisTaskSpec(
    name="pr_review",
    skill_name="pr-review",
    schema=PRReviewOutput,
    system_prompt=PR_REVIEW_PROMPT,
    input_key="pull_request",
    fallback=_pr._fallback_review,
    merge=lambda output, fallback, data, context: _pr._merge_with_fallback(output, fallback),
    extra_inputs=lambda data: {"diff_chunks": chunk_pr_files(data.get("files", []))},
)
CI_DEBUG_SPEC = AnalysisTaskSpec(
    name="ci_debug",
    skill_name="ci-debug",
    schema=CIDebugOutput,
    system_prompt=CI_DEBUG_PROMPT,
    input_key="workflow_run",
    fallback=_ci._fallback_debug,
    merge=lambda output, fallback, data, context: _ci._merge_with_fallback(output, fallback),
)

ANALYSIS_SPECS = {spec.name: spec for spec in (ISSUE_TRIAGE_SPEC, PR_REVIEW_SPEC, CI_DEBUG_SPEC)}
