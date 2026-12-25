"""Shared execution lifecycle for single-step structured analysis."""

from app.services.analysis.specs import ANALYSIS_SPECS, AnalysisTaskSpec, Data
from app.services.llm.client import LLMClient
from app.services.skills import SkillRegistry, get_skill_registry


class SkillAnalysisRunner:
    """Use a spec or its registered name to run one analysis without shared request state."""

    def __init__(self, llm: LLMClient | None = None, *, registry: SkillRegistry | None = None) -> None:
        self.llm = llm or LLMClient()
        self.registry = registry

    def _skill_context(self, spec: AnalysisTaskSpec, context: Data) -> Data:
        """Keep workflow activations (including referenced resources) and caller data intact."""
        try:
            registry = self.registry if self.registry is not None else get_skill_registry()
            skill = registry.get_skill(spec.skill_name) if registry is not None else None
        except (OSError, LookupError, ValueError):
            return context
        if skill is None:
            return context
        enriched = dict(context)
        enriched.setdefault("skill_runtime", skill.trace_metadata())
        enriched.setdefault("skill_instructions", skill.instructions)
        return enriched

    async def run(self, spec: AnalysisTaskSpec | str, input_data: Data, context: Data) -> Data:
        if isinstance(spec, str):
            spec = ANALYSIS_SPECS[spec]
        extra = spec.extra_inputs(input_data) if spec.extra_inputs else {}
        fallback = spec.fallback(input_data, context, **extra)
        payload = {spec.input_key: input_data, **extra, "context": self._skill_context(spec, context)}
        try:
            output = await self.llm.chat_json(spec.system_prompt, payload)
        except (ValueError, OSError):
            return fallback
        if not isinstance(output, dict) or not output:
            return fallback
        try:
            merged = spec.merge(output, fallback, input_data, context)
            return spec.schema.model_validate(merged).model_dump()
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
            # Invalid nested fields or a failed schema check invalidate the whole merge.
            return fallback
