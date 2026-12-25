from __future__ import annotations

import hmac
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import BaseModel, Field

from app.core.config import settings
from app.services.agents.review_pipeline import CodeReviewPipeline
from app.services.evidence_offload import EvidenceOffloadStore
from app.services.tools.repo_context import RepoContextReader

router = APIRouter()

# Shared execution-plane offload store so platform-service / UI can audit exact evidence lines.
_OFFLOAD_STORE = EvidenceOffloadStore(
    db_path=settings.evidence_store_path, ttl_seconds=settings.evidence_ttl_seconds,
)


def _verify_internal_token(x_internal_service_token: str | None) -> None:
    expected = (settings.internal_service_token or "").strip()
    presented = (x_internal_service_token or "").strip()
    if not expected or not presented or not hmac.compare_digest(presented, expected):
        raise HTTPException(status_code=401, detail="Invalid or unconfigured internal service token")


class InternalReviewRequest(BaseModel):
    repo_root: str | None = None
    repo_id: str | None = None
    repo_full_name: str | None = None
    pr_payload: dict[str, Any]
    ci_run: dict[str, Any] | None = None
    context: dict[str, Any] = Field(default_factory=dict)
    enable_offload_readback: bool = True
    enable_reviewer_audit: bool = True
    orchestration_mode: Literal["single_call_trunc", "fixed_multi_agent", "single_loop_offload", "adaptive_hybrid"] | None = None
    reviewer_mode: Literal["conditional", "always", "off"] = "conditional"
    enable_partial_repair: bool = True
    use_llm: bool = True


@router.post("/reviews/run")
async def run_internal_code_review(
    payload: InternalReviewRequest,
    x_internal_service_token: str | None = Header(default=None),
    x_actor_user_id: str | None = Header(default=None),
    x_actor_role: str | None = Header(default=None),
) -> dict[str, Any]:
    """Execution-plane endpoint invoked by Spring Boot platform-service.

    The Python agent engine never holds write credentials to external repositories;
    it returns a structured risk report plus read-only ActionDraft proposals for
    RBAC-gated human approval in the Spring Boot control plane.
    """
    _verify_internal_token(x_internal_service_token)
    repo_reader = None
    if payload.repo_root is not None:
        roots = [Path(p.strip()) for p in settings.review_allowed_repo_roots.split(",") if p.strip()]
        if not roots:
            raise HTTPException(status_code=403, detail="Repository context is disabled")
        try:
            repo_reader = RepoContextReader(payload.repo_root, allowed_roots=roots)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Repository context unavailable") from exc
    pipeline = CodeReviewPipeline(store=_OFFLOAD_STORE)
    merged_context = {
        **payload.context,
        "repo_id": payload.repo_id,
        "repo_full_name": payload.repo_full_name,
        "actor_user_id": x_actor_user_id,
        "actor_role": x_actor_role,
    }
    result = await pipeline.run(
        repo_reader=repo_reader,
        pr_payload=payload.pr_payload,
        ci_run=payload.ci_run,
        context=merged_context,
        enable_offload_readback=payload.enable_offload_readback,
        enable_reviewer_audit=payload.enable_reviewer_audit,
        reviewer_mode=payload.reviewer_mode,
        orchestration_mode=payload.orchestration_mode,
        enable_partial_repair=payload.enable_partial_repair,
        use_llm=payload.use_llm,
    )
    if not result.llm_meta.get("api_ok", True):
        statuses = result.llm_meta.get("error_statuses", [])
        status = 429 if 429 in statuses else 502
        if any(isinstance(code, int) and 400 <= code < 500 and code != 429 for code in statuses):
            status = 422
        raise HTTPException(status_code=status, detail="Review provider unavailable")
    return {
        "llm_meta": result.llm_meta,
        "review_id": result.review_id,
        "actor": {"user_id": x_actor_user_id, "role": x_actor_role},
        "pr_report": result.pr_report,
        "ci_report": result.ci_report,
        "contract_findings": result.contract_findings,
        "reviewer_audit": result.reviewer_audit,
        "action_draft_proposals": result.action_draft_proposals,
        "offload_stats": result.offload_stats,
        "read_events": result.read_events,
        "repair_trace": result.repair_trace,
        "dag_trace": result.dag_trace,
        "duration_ms": result.duration_ms,
    }


@router.get("/evidence/{artifact_id}/diff")
def read_offloaded_diff(
    artifact_id: str,
    filename: str = Query(...),
    start_line: int = Query(default=1, ge=1),
    line_count: int = Query(default=80, ge=1, le=200),
    x_internal_service_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _verify_internal_token(x_internal_service_token)
    try:
        return _OFFLOAD_STORE.read_diff_lines(artifact_id, filename, start_line=start_line, line_count=line_count)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/evidence/{artifact_id}/log")
def read_offloaded_log(
    artifact_id: str,
    center_line: int | None = Query(default=None, ge=1),
    start_line: int = Query(default=1, ge=1),
    line_count: int = Query(default=80, ge=1, le=200),
    before: int = Query(default=12, ge=0, le=60),
    after: int = Query(default=24, ge=0, le=100),
    x_internal_service_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _verify_internal_token(x_internal_service_token)
    try:
        if center_line is not None:
            return _OFFLOAD_STORE.read_log_window(artifact_id, center_line, before=before, after=after)
        return _OFFLOAD_STORE.read_log_range(artifact_id, start_line=start_line, line_count=line_count)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
