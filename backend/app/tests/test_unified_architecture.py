"""Offline checks for the shared runtime, domain rules and compatibility layer."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.analysis import CIDebugOutput, IssueAnalysisOutput, PRReviewOutput
from app.schemas.workflow import WorkflowSpec, WorkflowTaskResult
from app.services.agents.ci_debug_agent import CIDebugAgent
from app.services.agents.github_retrieval_agent import GitHubRetrievalAgent
from app.services.agents.issue_agent import IssueAgent
from app.services.agents.observer_agent import ObserverAgent
from app.services.agents.planner_agent import PlannerAgent
from app.services.agents.pr_review_agent import PRReviewAgent
from app.services.agents.recommendation_agent import RecommendationAgent
from app.services.agents.report_agent import ReportAgent
from app.services.agents.review_pipeline import CodeReviewPipeline, REVIEWER_AUDIT_NEUTRAL_PROMPT
from app.services.agents.safety_agent import SafetyAgent
from app.services.agents.synthesis_agent import SynthesisAgent
from app.services.agents.workflow_orchestrator import WorkflowOrchestrator
from app.services.analysis import ANALYSIS_SPECS, CI_DEBUG_SPEC, ISSUE_TRIAGE_SPEC, PR_REVIEW_SPEC, SkillAnalysisRunner
from app.services.policies.action_policy import ActionRiskGuard
from app.services.skills import get_skill_registry
from app.services.tools import github_fetcher
from app.services.tools.github_fetcher import GitHubDataFetcher
from app.services.tools.prompt_recommender import PromptRecommender
from app.services.tools.report_builder import WeeklyReportBuilder
from app.services.workflows import engine
from app.services.workflows.engine import EngineeringWorkflowEngine, WorkflowConflictChecker, WorkflowMemoBuilder, WorkflowPlanner


def pr(filename="src/helper.py"):
    return {"number": 14, "files": [{"filename": filename, "patch": "+return value"}]}


class AnalysisLLM:
    def __init__(self, response):
        self.response = response
        self.calls = []

    async def chat_json(self, system_prompt, user_payload):
        self.calls.append((system_prompt, user_payload))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


TASKS = [
    ("issue_triage", "issue-triage", "issue", {"title": "API 500"}, IssueAnalysisOutput, IssueAgent),
    ("pr_review", "pr-review", "pull_request", pr(), PRReviewOutput, PRReviewAgent),
    ("ci_debug", "ci-debug", "workflow_run", {"logs_text": "pytest failed"}, CIDebugOutput, CIDebugAgent),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("name,skill_name,key,data,schema,adapter", TASKS)
async def test_structured_tasks_use_registered_skill_and_preserve_contract(name, skill_name, key, data, schema, adapter):
    registry = Mock(wraps=get_skill_registry())
    llm = AnalysisLLM({"confidence": 0.93})
    runner = SkillAnalysisRunner(llm, registry=registry)
    context = {"repo_id": "repo-1"}
    result = await runner.run(name, data, context)
    registry.get_skill.assert_called_once_with(skill_name)
    assert ANALYSIS_SPECS[name].schema is schema
    assert schema.model_validate(result).model_dump() == result
    assert result["confidence"] == 0.93
    assert context == {"repo_id": "repo-1"}
    [(prompt, payload)] = llm.calls
    assert prompt == ANALYSIS_SPECS[name].system_prompt
    assert payload[key] == data
    skill = get_skill_registry().get_skill(skill_name)
    assert payload["context"]["skill_instructions"] == skill.instructions
    assert payload["context"]["skill_runtime"] == skill.trace_metadata()
    if name == "pr_review":
        assert payload["diff_chunks"][0]["filename"] == "src/helper.py"
    assert await adapter(llm).run(data, context) == result


@pytest.mark.asyncio
@pytest.mark.parametrize("name,skill_name,key,data,schema,adapter", TASKS)
async def test_bad_model_output_reverts_to_complete_valid_fallback(name, skill_name, key, data, schema, adapter):
    spec = ANALYSIS_SPECS[name]
    expected = await SkillAnalysisRunner(AnalysisLLM({})).run(spec, data, {})
    schema.model_validate(expected)
    for response in ("{broken", ["bad"], ValueError("invalid JSON"), {"confidence": 2, "summary": "discard"}):
        result = await SkillAnalysisRunner(AnalysisLLM(response)).run(spec, data, {})
        assert result == expected


@pytest.mark.asyncio
async def test_unavailable_registry_and_existing_workflow_guidance():
    registry = Mock()
    registry.get_skill.side_effect = FileNotFoundError("missing skills")
    llm = AnalysisLLM({"confidence": 0.98})
    result = await SkillAnalysisRunner(llm, registry=registry).run(ISSUE_TRIAGE_SPEC, {"title": "Bug"}, {})
    assert result["confidence"] == 0.98
    assert llm.calls[-1][1]["context"] == {}

    context = {"skill_runtime": {"skill_name": "pr-review", "custom": True}, "skill_instructions": "activated resources"}
    await SkillAnalysisRunner(llm).run(PR_REVIEW_SPEC, pr(), context)
    assert llm.calls[-1][1]["context"] == context


@pytest.mark.asyncio
async def test_issue_guardrails_reject_invented_owner_and_keep_known_team_member():
    data = {"title": "Login crash", "assignees": ["Alice"]}
    context = {"team_members": [{"name": "Bob"}]}
    llm = AnalysisLLM({"suggested_owner": "Unknown", "owner_reason": "invented", "category": "Question"})
    runner = SkillAnalysisRunner(llm)
    rejected = await runner.run(ISSUE_TRIAGE_SPEC, data, context)
    assert rejected["category"] == "Bug"
    assert rejected["suggested_owner"] == "Alice"
    assert rejected["owner_reason"] != "invented"
    llm.response = {"suggested_owner": "Bob", "owner_reason": "member"}
    assert (await runner.run(ISSUE_TRIAGE_SPEC, data, context))["suggested_owner"] == "Bob"


@pytest.mark.asyncio
@pytest.mark.parametrize("severity", ["P1", "P2"])
async def test_severity_blocks_optimistic_merge_even_if_model_denies_blocking(severity):
    llm = AnalysisLLM({
        "merge_recommendation": "建议合入",
        "review_findings": [{"severity": severity, "title": "Missing test", "blocking": False}],
        "blocking_issues": [],
    })
    result = await SkillAnalysisRunner(llm).run(PR_REVIEW_SPEC, pr(), {})
    assert result["merge_recommendation"] == "修改后合入"
    assert "Missing test" in result["blocking_issues"][0]


@pytest.mark.asyncio
async def test_ci_guardrails_keep_primary_error_and_known_failure_type():
    llm = AnalysisLLM({"failure_type": "unknown", "first_error": "", "fix_steps": [], "root_cause": "model diagnosis"})
    data = {"logs_text": "pytest tests/test_login.py FAILED", "conclusion": "failure"}
    result = await SkillAnalysisRunner(llm).run(CI_DEBUG_SPEC, data, {})
    assert result["failure_type"] == "test"
    assert result["first_error"] == data["logs_text"]
    assert result["root_cause"] == "model diagnosis"
    assert result["is_merge_blocking"] and result["fix_steps"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("service", "adapter", "data"), [
    (ActionRiskGuard, SafetyAgent, {"action": "close_issue", "draft": "Resolved"}),
    (WeeklyReportBuilder, ReportAgent, {"issues": [{"number": 1, "state": "closed"}]}),
    (PromptRecommender, RecommendationAgent, {"workflow_runs": [{"name": "lint", "conclusion": "failure"}]}),
])
async def test_deterministic_services_and_adapters_match(service, adapter, data):
    assert issubclass(adapter, service)
    for attr in ("name", "available_tools", "description"):
        assert getattr(service, attr) == getattr(adapter, attr)
    context = {"repo_id": "repo"}
    assert await service().run(data, context) == await adapter().run(data, context)


@pytest.mark.asyncio
async def test_github_fetcher_and_adapter_use_same_read_only_calls(monkeypatch):
    jobs = AsyncMock(return_value=[{"name": "unit"}])
    logs = AsyncMock(return_value="pytest failed")
    monkeypatch.setattr(github_fetcher, "list_workflow_run_jobs", jobs)
    monkeypatch.setattr(github_fetcher, "get_workflow_run_logs", logs)
    data = {"owner": "org", "repo": "project", "task": "workflow_run_failure", "run_id": "42"}
    for service in (GitHubDataFetcher, GitHubRetrievalAgent):
        assert await service().run(data, {}) == {"jobs": [{"name": "unit"}], "logs_text": "pytest failed"}
    for fetch in (jobs, logs):
        assert fetch.await_count == 2
        fetch.assert_awaited_with("org", "project", 42, token=None, base_url=None)


@pytest.mark.asyncio
async def test_workflow_services_and_legacy_shims_produce_same_decision(monkeypatch):
    context = {"repo_id": "repo", "has_pr": True, "has_failed_ci": True}
    data = {"message": "Check PR merge readiness"}
    planned = await WorkflowPlanner().run(data, context)
    legacy = await PlannerAgent().run(data, context)
    # Each fresh plan has its own ID and creation time.
    for key in ("workflow_id", "created_at"):
        legacy[key] = planned[key]
    assert planned == legacy

    monkeypatch.setattr(engine, "time", SimpleNamespace(perf_counter=lambda: 1.0))
    timestamp = datetime(2026, 1, 1, tzinfo=timezone.utc)

    async def run_task(task, spec, context):
        assert context == {"repo_id": "repo", "has_pr": True, "has_failed_ci": True}
        output = {
            "pr_review": {"merge_recommendation": "建议合入"},
            "ci_debug": {"is_merge_blocking": True},
        }.get(task.task_type, {})
        return WorkflowTaskResult(
            task_id=task.id, task_type=task.task_type, agent_name=task.agent_name, status="success",
            output=output, evidence_count=1, confidence=0.9, started_at=timestamp, completed_at=timestamp,
        )

    spec = WorkflowSpec.model_validate(planned)
    runners = {task.task_type: run_task for task in spec.tasks}
    report = await EngineeringWorkflowEngine(runners).run_spec(spec, context)
    assert report == await WorkflowOrchestrator(runners).run_spec(spec, context)
    payload = {"spec": planned, "task_results": report["task_results"]}
    observation = await WorkflowConflictChecker().run(payload, context)
    assert observation == await ObserverAgent().run(payload, context) == report["observation"]
    assert "cross_agent_conflict" in {item["finding_type"] for item in observation["findings"]}
    payload["observation"] = observation
    memo = await WorkflowMemoBuilder().run(payload, context)
    assert memo == await SynthesisAgent().run(payload, context) == {"answer": report["final_answer"]}


@pytest.mark.asyncio
async def test_chat_workflow_uses_canonical_runner_and_preserves_skill_trace(monkeypatch):
    from app.api.routes import chat

    repo = SimpleNamespace(id=uuid4(), full_name="org/project")
    pull_request = SimpleNamespace(
        id=uuid4(), number=14, title="Adjust helper", body="", state="open", author="Alice",
        merged_at=None, files=[], review_comments=[],
    )
    monkeypatch.setattr(chat, "_repo_payload", lambda repo_id, db: ([], [pull_request], []))
    model = AnalysisLLM({"confidence": 0.92})
    monkeypatch.setattr("app.services.analysis.runner.LLMClient", lambda: model)
    legacy = AsyncMock(side_effect=AssertionError("legacy entrypoint used by production"))
    monkeypatch.setattr(PRReviewAgent, "run", legacy)
    message = "Review PR #14"
    context, runners = chat._build_engineering_workflow_runtime(repo, None, message, {"_skill_registry": get_skill_registry()})
    spec = WorkflowSpec.model_validate(await WorkflowPlanner().run({"message": message}, context))
    task = next(task for task in spec.tasks if task.task_type == "pr_review")
    result = await runners["pr_review"](task, spec, context)
    legacy.assert_not_awaited()
    assert model.calls[0][1]["pull_request"]["number"] == 14
    assert result.output["confidence"] == 0.92
    assert result.output["_skill_runtime"]["skill_name"] == "pr-review"
    assert result.output["_skill_runtime"]["validation"] == "entrypoint_completed"


class ReviewLLM:
    # Select the online branch without constructing an HTTP client.
    api_key = "offline-stub"

    def __init__(self, model, *responses):
        self.model = model
        self.responses = iter(responses)
        self.calls = []

    async def chat_json_with_meta(self, system_prompt, user_payload, **kwargs):
        self.calls.append((system_prompt, user_payload))
        response = next(self.responses)
        return response, {"model": self.model, "ok": bool(response), "usage": {"prompt_tokens": 10}}


def candidate(**fields):
    return {
        "summary": "Checked the changed helper.",
        "merge_recommendation": "建议合入",
        "review_findings": [],
        "blocking_issues": [],
        "confidence": 0.91,
        **fields,
    }


def finding(severity, filename="src/helper.py"):
    return {
        "title": "Verify behavior",
        "severity": severity,
        "blocking": severity != "P3",
        "evidence": f"{filename}:1",
        "required_action": "Add a test",
    }


def assert_audit(result, mode, reasons, model):
    stage = next(item for item in result.dag_trace if item["stage"] == "reviewer_audit")
    for record in (result.reviewer_audit, stage):
        assert record["enabled"] == (mode != "off")
        assert record["reviewer_mode"] == mode
        assert record["escalation_reasons"] == reasons
        assert record["reviewer_model"] == model


@pytest.mark.asyncio
@pytest.mark.parametrize("filename,report,ci,reasons", [
    ("src/helper.py", candidate(confidence=0.75), None, []),
    ("auth/login.py", candidate(), None, []),
    ("src/helper.py", candidate(review_findings=[finding("P3")]), None, []),
    ("src/helper.py", candidate(review_findings=[finding("P1")]), None, ["blocking_findings_present"]),
    ("src/helper.py", candidate(), {"conclusion": "failure"}, ["ci_status_conflict"]),
    ("src/helper.py", candidate(), {"logs_text": "pytest passed"}, ["ci_uninspected_gap"]),
    ("auth/login.py", candidate(review_findings=[finding("P3", "auth/login.py")]), None, ["sensitive_path_with_findings"]),
    ("src/helper.py", candidate(confidence=0.749), None, ["low_confidence"]),
    ("auth/login.py", candidate(review_findings=[finding("P2", "auth/login.py")], confidence=0), None,
     ["blocking_findings_present", "sensitive_path_with_findings", "low_confidence"]),
])
async def test_conditional_reviewer_checks_each_trigger_and_uses_separate_client(filename, report, ci, reasons):
    primary = ReviewLLM("primary", {"action": "final_report", "report": report})
    verified = candidate(summary="Independently checked.")
    if ci and ci.get("conclusion") == "failure":
        verified.update(merge_recommendation="暂缓", blocking_issues=["Failed CI"])
    reviewer = ReviewLLM("independent", verified)
    result = await CodeReviewPipeline(llm=primary, reviewer_llm=reviewer).run(
        pr_payload=pr(filename), ci_run=ci, llm_semaphore=asyncio.Semaphore(1)
    )
    assert_audit(result, "conditional", reasons, "independent")
    assert result.repair_trace["final_valid"]
    assert len(primary.calls) == 1
    assert result.llm_meta["reviewer_calls"] == len(reviewer.calls) == int(bool(reasons))
    assert result.llm_meta["calls"] == 1 + len(reviewer.calls)
    if reasons:
        [(prompt, payload)] = reviewer.calls
        assert prompt == REVIEWER_AUDIT_NEUTRAL_PROMPT
        assert payload["candidate_report"] == report
        assert result.pr_report["summary"] == verified["summary"]
        if "ci_uninspected_gap" in reasons:
            assert "pytest passed" in payload["verified_ci_windows"][0]["content"]
        if report["review_findings"]:
            assert payload["verified_diff_windows"][0]["filename"] == filename
    else:
        assert result.reviewer_audit["skipped_reason"] == "no_escalation_trigger"
        assert result.pr_report["summary"] == report["summary"]


@pytest.mark.asyncio
async def test_always_reviews_clean_report_with_primary_by_default():
    primary = ReviewLLM("shared", candidate(), candidate(summary="Verified clean."))
    result = await CodeReviewPipeline(llm=primary).run(pr_payload=pr(), reviewer_mode="always", evidence_mode="head_trunc")
    assert_audit(result, "always", ["always_mode"], "shared")
    assert primary.calls[1][0] == REVIEWER_AUDIT_NEUTRAL_PROMPT
    assert result.pr_report["summary"] == "Verified clean."
    assert result.llm_meta["reviewer_calls"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,enabled", [("off", True), ("conditional", False), ("always", False)])
async def test_off_and_legacy_switch_disable_only_the_reviewer(mode, enabled):
    primary = ReviewLLM("primary", candidate(confidence=0.1))
    reviewer = ReviewLLM("independent")
    result = await CodeReviewPipeline(llm=primary, reviewer_llm=reviewer).run(
        pr_payload=pr(), reviewer_mode=mode, enable_reviewer_audit=enabled
    )
    assert_audit(result, "off", [], "independent")
    assert not reviewer.calls
    assert result.llm_meta["reviewer_calls"] == 0
    assert result.repair_trace["final_valid"]


@pytest.mark.asyncio
async def test_invalid_mode_fails_before_execution():
    primary = ReviewLLM("primary")
    with pytest.raises(ValueError, match="reviewer_mode"):
        await CodeReviewPipeline(llm=primary).run(pr_payload=pr(), reviewer_mode="sometimes")
    assert not primary.calls


@pytest.mark.asyncio
async def test_reviewer_failure_keeps_candidate_and_repairs_only_with_primary():
    report = candidate(confidence="invalid")
    primary = ReviewLLM("primary", report, {"confidence": 0.85, "summary": "overwrite"})
    reviewer = ReviewLLM("independent", {})
    result = await CodeReviewPipeline(llm=primary, reviewer_llm=reviewer).run(pr_payload=pr(), reviewer_mode="always")
    assert_audit(result, "always", ["always_mode"], "independent")
    assert result.reviewer_audit["fallback_to_candidate"]
    assert result.llm_meta["reviewer_calls"] == result.llm_meta["repair_calls"] == 1
    assert len(primary.calls) == 2 and len(reviewer.calls) == 1
    assert primary.calls[-1][1]["failing_fields"] == ["confidence"]
    assert result.pr_report["summary"] == report["summary"]
    assert result.pr_report["confidence"] == 0.85


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["conditional", "always", "off"])
async def test_offline_ci_and_reviewer_are_deterministic_even_with_configured_clients(mode):
    primary = ReviewLLM("primary")
    reviewer = ReviewLLM("independent")
    result = await CodeReviewPipeline(llm=primary, reviewer_llm=reviewer).run(
        pr_payload=pr(),
        ci_run={"name": "tests", "conclusion": "failure", "logs_text": "pytest FAILED AssertionError"},
        use_llm=False,
        reviewer_mode=mode,
    )
    reasons = {"conditional": ["blocking_findings_present"], "always": ["always_mode"], "off": []}
    assert_audit(result, mode, reasons[mode], None)
    assert result.reviewer_audit["mode"] == "offline_deterministic"
    assert result.ci_report["failure_type"] == "test"
    assert result.pr_report["merge_recommendation"] == "暂缓"
    assert result.llm_meta["calls"] == 0
    assert not primary.calls and not reviewer.calls


def test_production_routes_and_internal_review_request_contract():
    from app.api.routes.review_engine import InternalReviewRequest
    from app.main import app

    paths = {route.path for route in app.routes}
    assert {
        "/api/issues/{issue_id}/analyze/stream",
        "/api/pull-requests/{pr_id}/analyze/stream",
        "/api/workflow-runs/{run_id}/analyze/stream",
        "/api/chat/stream",
        "/api/reports/weekly",
        "/api/internal/reviews/run",
    } <= paths
    request = InternalReviewRequest(pr_payload=pr())
    assert request.reviewer_mode == "conditional" and request.enable_partial_repair
    with pytest.raises(ValidationError):
        InternalReviewRequest(pr_payload=pr(), reviewer_mode="invalid")


@pytest.mark.asyncio
async def test_review_endpoint_forwards_mode_and_leaves_offline_clean_report_unblocked(monkeypatch):
    from app.api.routes import review_engine

    monkeypatch.setattr(review_engine.settings, "internal_service_token", "test-only")
    payload = review_engine.InternalReviewRequest(pr_payload=pr(), use_llm=False, reviewer_mode="always")
    result = await review_engine.run_internal_code_review(payload, "test-only", "user", "viewer")
    assert result["reviewer_audit"]["escalation_reasons"] == ["always_mode"]
    assert result["reviewer_audit"]["reviewer_model"] is None
    assert result["pr_report"]["merge_recommendation"] == "建议合入"
    assert result["repair_trace"]["final_valid"]
