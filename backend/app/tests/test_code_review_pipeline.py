import secrets

import pytest
from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import app
from app.services.agents.review_pipeline import CodeReviewPipeline
from app.services.evals.code_review_benchmark import run_code_review_ablation_suite
from app.services.evidence_offload import EvidenceOffloadStore
from app.services.structured_repair import PartialFieldRepairer


def test_evidence_offload_preserves_exact_lines_and_anchors() -> None:
    store = EvidenceOffloadStore()
    long_patch = "\n".join(
        ["@@ -1,40 +1,45 @@"]
        + [f"+# benign comment {i}" for i in range(1, 35)]
        + ["+    sql = f\"SELECT * FROM users WHERE name = '{username}'\""]
    )
    artifact = store.offload_pr_diff(
        {
            "number": 7,
            "title": "Long query diff",
            "files": [{"filename": "backend/app/auth/query.py", "status": "modified", "patch": long_patch}],
        }
    )
    assert artifact.total_lines == 36
    assert artifact.index_summary["sensitive_files"] == ["backend/app/auth/query.py"]
    chunk = store.read_diff_lines(artifact.artifact_id, "backend/app/auth/query.py", start_line=34, line_count=5)
    assert "SELECT * FROM users" in chunk["content"]
    assert chunk["anchor"] == "backend/app/auth/query.py:34-36"


@pytest.mark.asyncio
async def test_partial_field_repairer_preserves_valid_fields_and_fixes_policy_violations() -> None:
    repairer = PartialFieldRepairer(llm=None)
    raw = {
        "summary": "发现鉴权绕过问题。",
        "merge_recommendation": "建议合入",  # violates merge policy because P1 exists
        "review_findings": [
            {
                "severity": "P1",
                "title": "鉴权被放宽",
                "evidence": "SecurityConfig.java:88",
                "required_action": "移除 permitAll",
                "blocking": False,
            }
        ],
        "blocking_issues": [],
        "key_changes": ["修改 SecurityConfig 路径放行规则"],
        "files_need_attention": ["SecurityConfig.java", "nonexistent.java"],
        "confidence": 0.82,
    }
    fallback = {
        "summary": "fallback",
        "merge_recommendation": "修改后合入",
        "review_findings": [],
        "blocking_issues": [],
        "key_changes": ["fallback change"],
        "files_need_attention": ["SecurityConfig.java"],
        "confidence": 0.6,
    }
    res = await repairer.validate_and_repair_pr_review(
        raw,
        fallback,
        allowed_files={"SecurityConfig.java"},
        has_failed_ci=False,
        allow_llm_repair=False,
    )
    assert res.initial_valid is False
    assert res.final_valid is True
    assert res.data["merge_recommendation"] == "修改后合入"
    assert res.data["files_need_attention"] == ["SecurityConfig.java"]
    assert res.data["key_changes"] == ["修改 SecurityConfig 路径放行规则"]  # preserved valid field!
    assert "key_changes" in res.preserved_fields


@pytest.mark.asyncio
async def test_partial_field_repairer_handles_dict_files_and_cross_field_blocking_sync() -> None:
    repairer = PartialFieldRepairer(llm=None)
    raw = {
        "summary": "支付查询参数化检查。",
        "merge_recommendation": "APPROVE",
        "review_findings": [{"severity": "HIGH", "title": "潜在兼容风险"}],
        "blocking_issues": [],  # individually valid empty list, but coupled with review_findings!
        "files_need_attention": [{"file": "backend/app/services/payment_query.py", "priority": "medium"}],
        "confidence": "high",
    }
    fallback = {
        "summary": "fallback",
        "merge_recommendation": "建议合入",
        "review_findings": [],
        "blocking_issues": [],
        "files_need_attention": ["backend/app/services/payment_query.py"],
        "confidence": 0.7,
    }
    res = await repairer.validate_and_repair_pr_review(
        raw,
        fallback,
        allowed_files={"backend/app/services/payment_query.py"},
        has_failed_ci=False,
        allow_llm_repair=False,
    )
    assert res.final_valid is True
    assert res.data["files_need_attention"] == ["backend/app/services/payment_query.py"]
    assert res.data["summary"] == "支付查询参数化检查。"


@pytest.mark.asyncio
async def test_code_review_ablation_suite_offline() -> None:
    report = await run_code_review_ablation_suite(mode="offline")
    ab1 = report["ablations"]["1_offload_readback_vs_truncation"]
    ab2 = report["ablations"]["2_reviewer_audit_vs_direct_output"]
    ab3 = report["ablations"]["3_partial_repair_vs_raw_output"]

    assert ab1["f1_delta"] > 0.20
    assert ab1["candidate_offload_readback"]["f1"] >= 0.65
    assert ab2["fpr_reduction_on_same_pool"] > 0.20
    assert ab3["repaired_compliance_rate"] == 1.0
    assert ab3["baseline_compliance_rate"] < 1.0


def test_internal_review_endpoint_requires_service_token_and_returns_proposals(monkeypatch) -> None:
    token = secrets.token_urlsafe()
    monkeypatch.setattr(settings, "internal_service_token", token)
    client = TestClient(app)
    payload = {
        "repo_id": "11111111-1111-1111-1111-111111111111",
        "repo_full_name": "devagent/payments",
        "pr_payload": {
            "number": 88,
            "title": "Fix query",
            "files": [
                {
                    "filename": "backend/app/auth/query.py",
                    "status": "modified",
                    "patch": "@@ -1,2 +1,3 @@\n+sql = f\"SELECT * FROM orders WHERE id = '{order_id}'\"",
                }
            ],
        },
        "use_llm": False,
    }
    unauthorized = client.post("/api/internal/reviews/run", json=payload)
    assert unauthorized.status_code == 401

    ok = client.post(
        "/api/internal/reviews/run",
        json=payload,
        headers={
            "X-Internal-Service-Token": token,
            "X-Actor-User-Id": "u-1",
            "X-Actor-Role": "DEVELOPER",
        },
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["pr_report"]["merge_recommendation"] == "修改后合入"
    assert len(body["action_draft_proposals"]) >= 1
    diff_id = body["offload_stats"]["diff_artifact_id"]

    read_resp = client.get(
        f"/api/internal/evidence/{diff_id}/diff",
        params={"filename": "backend/app/auth/query.py", "start_line": 1, "line_count": 10},
        headers={"X-Internal-Service-Token": token},
    )
    assert read_resp.status_code == 200
    assert "SELECT * FROM orders" in read_resp.json()["content"]


class _ScriptedFakeLLM:
    """Deterministic mock LLMClient verifying production multi-turn readback + LLM Reviewer."""

    def __init__(self, responses: list[dict]) -> None:
        self.api_key = "fake-unit-key"
        self.model = "fake-model"
        self.base_url = "http://mock.local"
        self.reasoning_effort = None
        self._responses = list(responses)
        self.seen_payloads: list[dict] = []

    async def chat_json_with_meta(self, system_prompt: str, user_payload: dict, **kwargs):
        self.seen_payloads.append({"system_prompt": system_prompt, "user_payload": user_payload})
        resp = self._responses.pop(0) if self._responses else {}
        return resp, {
            "ok": bool(resp),
            "usage": {"prompt_tokens": 120, "completion_tokens": 45},
            "latency_ms": 5,
            "model": self.model,
        }


@pytest.mark.asyncio
async def test_production_llm_offload_readback_and_reviewer_audit_flow() -> None:
    patch_lines = ["@@ -1,50 +1,55 @@"] + [f"+def helper_{i}(x: int) -> int: return x + {i}" for i in range(1, 55)]
    patch_lines.append("@@ -100,4 +100,6 @@")
    patch_lines.append("+def lookup_safe(cursor, uid: str):")
    patch_lines.append("+    return cursor.execute('SELECT id FROM users WHERE id = %s', (uid,)).fetchone()")
    pr_payload = {
        "number": 501,
        "title": "Add safe lookup helper",
        "body": "Routine helper",
        "files": [{"filename": "backend/app/services/user_repo.py", "status": "modified", "patch": "\n".join(patch_lines)}],
    }

    fake_llm = _ScriptedFakeLLM(
        [
            # Turn 1: primary LLM asks to read lines 50..70
            {
                "action": "read_evidence",
                "reason": "inspect query window",
                "requests": [{"kind": "diff", "filename": "backend/app/services/user_repo.py", "start_line": 50, "line_count": 20}],
            },
            # Turn 2: primary LLM mistakenly flags a false positive (and cites line 57)
            {
                "action": "final_report",
                "report": {
                    "summary": "疑似存在 SQL 风险",
                    "merge_recommendation": "修改后合入",
                    "recommendation_reason": "需确认 SQL 参数化",
                    "review_findings": [
                        {
                            "severity": "P2",
                            "title": "SQL 查询风险",
                            "evidence": "backend/app/services/user_repo.py:57",
                            "required_action": "改为参数化",
                            "blocking": True,
                        }
                    ],
                    "blocking_issues": ["SQL 查询风险"],
                    "files_need_attention": ["backend/app/services/user_repo.py"],
                    "confidence": 0.72,
                },
            },
            # Turn 3: Production LLM Reviewer verifies exact lines and drops the false positive!
            {
                "summary": "经逐行核验为安全参数化 SQL，无阻断缺陷。",
                "merge_recommendation": "建议合入",
                "recommendation_reason": "SQL 使用 %s 参数绑定，无注入风险。",
                "review_findings": [],
                "blocking_issues": [],
                "files_need_attention": ["backend/app/services/user_repo.py"],
                "confidence": 0.91,
                "audit_notes": {"dropped_findings_count": 1, "retained_findings_count": 0, "dropped_reasons": ["参数化安全查询"]},
            },
        ]
    )

    pipeline = CodeReviewPipeline(llm=fake_llm)
    res = await pipeline.run(
        pr_payload=pr_payload,
        evidence_mode="offload_llm_readback",
        token_budget=1200,
        max_readback_turns=3,
        enable_reviewer_audit=True,
        enable_partial_repair=True,
        use_llm=True,
    )
    # Verify NO regex executor findings were leaked into primary LLM prompt
    assert "executor_findings" not in fake_llm.seen_payloads[0]["user_payload"]
    assert len(res.read_events) >= 1
    assert res.pre_reviewer_report["merge_recommendation"] == "修改后合入"
    assert res.pr_report["merge_recommendation"] == "建议合入"
    assert res.reviewer_audit["mode"] == "llm_reviewer_audit"
    assert res.reviewer_audit["dropped_ungrounded_findings"] == 1
    assert res.llm_meta["calls"] == 3
    assert res.llm_meta["reviewer_calls"] == 1
    assert res.llm_meta["api_ok"] is True


@pytest.mark.asyncio
async def test_budget_full_trunc_and_head_trunc_strictly_respect_token_budget() -> None:
    big_patch = "\n".join(
        ["@@ -1,200 +1,200 @@"] + [f"+def compute_metric_{i}(value: int) -> int: return value * {i} + 42" for i in range(1, 220)]
    )
    pr_payload = {
        "number": 502,
        "title": "Large multi-file refactor",
        "files": [
            {"filename": "backend/app/a.py", "status": "modified", "patch": big_patch},
            {"filename": "backend/app/b.py", "status": "modified", "patch": big_patch},
        ],
    }
    clean_resp = {
        "summary": "已检查可见代码段，未发现明显阻断问题。",
        "merge_recommendation": "建议合入",
        "recommendation_reason": "可见代码段正常",
        "review_findings": [],
        "blocking_issues": [],
        "files_need_attention": ["backend/app/a.py"],
        "confidence": 0.7,
    }
    for mode in ("head_trunc", "budget_full_trunc"):
        fake_llm = _ScriptedFakeLLM([clean_resp])
        pipeline = CodeReviewPipeline(llm=fake_llm)
        res = await pipeline.run(
            pr_payload=pr_payload,
            evidence_mode=mode,
            token_budget=600,
            enable_reviewer_audit=False,
            enable_partial_repair=True,
            use_llm=True,
        )
        assert res.llm_meta["evidence_mode"] == mode
        assert res.llm_meta["evidence_tokens_fed"] <= 600
        assert res.llm_meta["calls"] == 1

