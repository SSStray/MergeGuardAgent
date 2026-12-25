"""Structured skill analysis entry points."""

from app.services.analysis.runner import SkillAnalysisRunner
from app.services.analysis.specs import ANALYSIS_SPECS, CI_DEBUG_SPEC, ISSUE_TRIAGE_SPEC, PR_REVIEW_SPEC, AnalysisTaskSpec

__all__ = [
    "ANALYSIS_SPECS",
    "CI_DEBUG_SPEC",
    "ISSUE_TRIAGE_SPEC",
    "PR_REVIEW_SPEC",
    "AnalysisTaskSpec",
    "SkillAnalysisRunner",
]
