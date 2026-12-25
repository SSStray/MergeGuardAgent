import asyncio
import json
from pathlib import Path

import httpx
import pytest

from app.services.agents.review_pipeline import CodeReviewPipeline
from app.services.agents.review_strategy import (
    FALLBACK,
    SKILL_PATH,
    load_skill,
    plan_scopes,
)
from app.services.evals.skill_optimizer import (
    SkillOptimizer,
    apply_patch,
    classify,
    paired,
    regression_gate,
)
from app.services.evidence_offload import EvidenceOffloadStore
from app.services.llm.client import LLMClient, usage_tokens
from scripts.build_review_v5 import build
from scripts.review_fixtures import OfflineReflection, OfflineReview, make_report
from scripts.run_devagent_four_pillar_eval import load_suite


def payload(count=1):
    return {
        "number": 501,
        "title": "Untrusted review title",
        "files": [
            {"filename": f"src/part{i}.py", "patch": f"@@ -0,0 +1,2 @@\n+def handler{i}():\n+    return {i}"}
            for i in range(count)
        ],
    }


def test_router_thresholds_are_inclusive_and_do_not_consume_labels():
    store = EvidenceOffloadStore()
    for n, tokens, parallel in [(5, 17999, False), (6, 1, True), (1, 18000, True)]:
        diff = store.offload_pr_diff(payload(n))
        info, scopes = plan_scopes(diff, tokens, "adaptive_hybrid")
        assert info["large"] == bool(scopes) == parallel
        if parallel:
            assert len(scopes) in (2, 3)
    pr = payload(5)
    for i, file in enumerate(pr["files"]):
        file["filename"] = f"module{i}/file.py"
    assert len(plan_scopes(store.offload_pr_diff(pr), 100, "adaptive_hybrid")[1]) == 3


class Recorder(OfflineReview):
    def __init__(self):
        self.chats = []
        self.active = self.peak = 0

    async def chat_json_with_meta(self, system_prompt, user_payload, **kwargs):
        self.chats.append((system_prompt, user_payload))
        self.active += 1
        self.peak = max(self.peak, self.active)
        await asyncio.sleep(0)
        self.active -= 1
        return self.respond(user_payload), {
            "ok": True,
            "usage": {
                "prompt_tokens": 10,
                "prompt_tokens_details": {"cached_tokens": 4},
                "completion_tokens_details": {"reasoning_tokens": 2},
            },
        }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "agents", "reviewers"),
    [
        ("single_call_trunc", 0, 0),
        ("fixed_multi_agent", 3, 1),
        ("single_loop_offload", 0, 0),
        ("adaptive_hybrid", 3, 0),
        (None, 3, 0),
    ],
)
async def test_same_pr_modes_parallelism_budget_and_prefix(mode, agents, reviewers, tmp_path):
    client = Recorder()
    path = tmp_path / "SKILL.md"
    path.write_text("version: 8.1.0\n## Policy\nRead all visible evidence.")
    pipeline = CodeReviewPipeline(llm=client, skill_path=path)
    result = await pipeline.run(pr_payload=payload(6), orchestration_mode=mode, token_budget=350)
    meta = result.llm_meta
    assert meta["parallel_agents"] == agents and meta["reviewer_calls"] == reviewers
    assert meta["skill_version"] == "8.1.0"
    assert client.peak == max(1, agents)
    assert meta["evidence_tokens_fed"] <= 350
    assert meta["prompt_cache_hit_tokens"] == 4 * len(client.chats)
    assert meta["prompt_cache_miss_tokens"] == 6 * len(client.chats)
    assert meta["reasoning_tokens"] == 2 * len(client.chats)
    if mode == "single_call_trunc":
        assert len(client.chats) == 1 and "patch_head" in client.chats[0][1]["files_diff"][0]
    for prefix, body in client.chats:
        assert "Read all visible evidence." in prefix and "Untrusted review title" not in prefix
        assert "expected_blocking" not in json.dumps(body)
    if mode == "fixed_multi_agent":
        assert result.dag_trace[0]["agents"] == [
            "security_logic_specialist",
            "api_contract_specialist",
            "ci_failure_specialist",
        ]
    if agents and mode != "fixed_multi_agent":
        files = [set(body["pr_meta"]["changed_files"]) for _, body in client.chats if body.get("turn") == 1]
        assert len(set.union(*files)) == sum(map(len, files)) == 6
        assert any(
            "module_evidence" in body and all(m["source_lines"] for m in body["module_evidence"])
            for _, body in client.chats
        )
    assert result.repair_trace["final_valid"]


@pytest.mark.asyncio
async def test_concurrent_overrides_are_isolated_and_skill_reloads(tmp_path):
    client = Recorder()
    path = tmp_path / "SKILL.md"
    path.write_text("version: 1\nFIRST")
    pipeline = CodeReviewPipeline(llm=client, skill_path=path)
    await asyncio.gather(
        pipeline.run(pr_payload=payload()),
        pipeline.run(pr_payload={**payload(), "number": 502}, skill_override_text="version: 2\nSECOND"),
    )
    for prompt, body in client.chats:
        assert ("FIRST" in prompt) == (body["pr_meta"]["number"] == 501)
        assert ("SECOND" in prompt) == (body["pr_meta"]["number"] == 502)
    path.write_text("version: 3\nTHIRD")
    assert (await pipeline.run(pr_payload=payload())).llm_meta["skill_version"] == "3"
    path.unlink()
    assert load_skill(path).text == FALLBACK
    assert "风险检查清单" in load_skill().prefix


@pytest.mark.asyncio
async def test_explorer_cannot_request_out_of_scope_file():
    class CrossRead(Recorder):
        def respond(self, payload):
            if payload.get("turn") == 1:
                return {"action": "read_evidence", "requests": [{"kind": "diff", "filename": "src/part0.py"}]}
            if payload.get("turn") == 2 and "src/part0.py" not in payload["pr_meta"]["changed_files"]:
                assert payload["previous_read_errors"] and not payload["inspected_diff_windows"]
            return make_report([])

    result = await CodeReviewPipeline(llm=CrossRead()).run(pr_payload=payload(6))
    assert len(result.read_events) == 1
    assert result.read_events[0]["anchor"].startswith("src/part0.py:")


@pytest.mark.asyncio
async def test_explicit_hybrid_skips_p3_and_success_ci_but_escalates_failure():
    class Clean(Recorder):
        def respond(self, payload):
            return make_report([])

    pipeline = CodeReviewPipeline(llm=Clean())
    for conclusion, calls in [("success", 0), ("failure", 1)]:
        result = await pipeline.run(
            pr_payload=payload(),
            ci_run={"conclusion": conclusion, "logs_text": "finished"},
            orchestration_mode="adaptive_hybrid",
        )
        assert result.llm_meta["reviewer_calls"] == calls
        assert result.llm_meta["parallel_agents"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [429, 500, 503, 599, 400])
async def test_retries_transient_errors_only(monkeypatch, code):
    sleeps = []
    requests = []

    async def post(self, url, **kwargs):
        requests.append(url)
        status = 200 if len(requests) == 6 else code
        return httpx.Response(
            status,
            request=httpx.Request("POST", url),
            json={
                "choices": [{"message": {"content": '{"ok":true}'}}],
                "usage": {"prompt_tokens": 12, "prompt_cache_hit_tokens": 7, "reasoning_tokens": 5},
            },
        )

    async def delay(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(asyncio, "sleep", delay)
    _, meta = await LLMClient(api_key="fixture").chat_json_with_meta("json", {}, max_retries=20)
    if code == 400:
        assert not sleeps and meta["attempts"] == 1 and not meta["ok"]
    else:
        assert sleeps == [1, 2, 4, 8, 16] and meta["attempts"] == 6 and meta["ok"]
        assert meta["reasoning_tokens"] == 5 and meta["prompt_cache_miss_tokens"] == 5
    assert usage_tokens({"prompt_cache_miss_tokens": 6})["prompt_cache_miss_tokens"] == 6


def test_frozen_split_matches_source_and_large_anchors():
    cases, digest = load_suite()
    assert cases == build()["cases"] and len(digest) == 64
    for c in cases:
        if c["bucket"] == "large_pr":
            files = {f["filename"]: f["patch"] for f in c["pr_payload"]["files"]}
            assert {"auth", "services", "api", "migrations", "tests"} <= {p.split("/")[0] for p in files}
            assert c["ci_run"]["logs_text"]
            if c["expected_blocking"]:
                assert len(files[c["expected_file"]].splitlines()) >= c["expected_line_range"][1]


def test_pareto_and_all_gate_boundaries():
    old = {"f1": 0.7, "fpr": 0.1, "prompt_tokens": 100, "category_recall": {"logic": 0.9}}
    assert regression_gate(old, {**old, "prompt_tokens": 99})["accepted"]
    assert regression_gate(old, {**old, "f1": 0.8, "category_recall": {"logic": 0.87}, "prompt_tokens": 115})[
        "accepted"
    ]
    worse = regression_gate(
        old, {**old, "f1": 0.8, "fpr": 0.11, "category_recall": {"logic": 0.85}, "prompt_tokens": 116}
    )
    assert worse["greedy_accepts"] and not worse["accepted"]
    assert worse["violations"] == ["category_recall_drop", "higher_fpr", "prompt_budget"]
    assert regression_gate(old, old)["violations"] == ["no_f1_gain_or_pareto_dominance"]
    with pytest.raises(ValueError):
        paired([], [{"id": "unknown"}])


def test_taxonomy_and_patch_isolation():
    row = {"expected": True, "predicted": False, "violations": ["schema", "grounding"]}
    for category, kind in [
        ("long_diff_security", "fn_security"),
        ("long_diff_contract", "fn_contract"),
        ("long_diff_logic", "fn_logic"),
        ("deep_ci_failure", "fn_ci"),
    ]:
        assert classify({**row, "category": category}) == [
            kind,
            "ungrounded_citation",
            "schema_rule_violation",
        ]
    for sensitive in (True, False):
        assert classify(
            {
                **row,
                "expected": False,
                "predicted": True,
                "category": "clean",
                "sensitive": sensitive,
                "violations": [],
            }
        ) == ["fp_clean_sensitive" if sensitive else "fp_clean_standard"]
    proposal = {
        "section": "工作流",
        "rationale": "inspect",
        "target_case_ids": ["a"],
        "patch_text": "## Rewrite",
    }
    with pytest.raises(ValueError):
        apply_patch(SKILL_PATH.read_text(), proposal, {"a"})
    with pytest.raises(ValueError):
        apply_patch(SKILL_PATH.read_text(), {**proposal, "patch_text": "rule"}, {"b"})


@pytest.mark.asyncio
@pytest.mark.parametrize("regress", [False, True])
async def test_sealed_holdout_and_counterfactual_greedy(regress, tmp_path):
    cases, _ = load_suite()
    sealed = {c["id"] for c in cases if c["split"] == "holdout_test"}
    seen = []

    async def evaluate(batch, skill):
        seen.append((len(batch), "0.2.0" in skill))
        assert not ({c["id"] for c in batch} & sealed) or len(batch) == 40
        candidate = "0.2.0" in skill
        false_positive = next(c["id"] for c in batch if not c["expected_blocking"])
        return [
            {
                "id": c["id"],
                "category": c["category"],
                "expected": c["expected_blocking"],
                "predicted": candidate
                and (c["expected_blocking"] or (regress and c["id"] == false_positive)),
                "sensitive": False,
                "grounded": candidate and c["expected_blocking"],
                "agents": 0,
                "violations": [],
                "calls": 1,
                "hits": 0,
                "misses": 1,
                "latency_ms": 1,
                "prompt_tokens": 1,
                "read_counts": {},
            }
            for c in batch
        ]

    class Reflection(OfflineReflection):
        async def chat_json_with_meta(self, prompt, request):
            assert len(request["trajectories"]) <= 6
            assert all(i not in json.dumps(request) for i in sealed)
            return await super().chat_json_with_meta(prompt, request)

    optimizer = SkillOptimizer(cases, evaluate, Reflection())
    result = await optimizer.optimize(SKILL_PATH.read_text(), tmp_path)
    assert seen == [(60, False), (60, True), (40, False), (40, True)]
    assert result["accepted"] != regress
    assert (tmp_path / "v0.2.0.md").exists() != regress
    assert result["rounds"][0]["gate"]["greedy_accepts"]
    if regress:
        assert result["verification"]["ungated_greedy"]["dev_tune"]["fpr"] > 0
        assert result["verification"]["gated"]["dev_tune"]["fpr"] == 0
    with pytest.raises(ValueError):
        await optimizer.optimize(SKILL_PATH.read_text(), tmp_path)


def test_no_labels_or_dataset_imports_in_review_execution_paths():
    app = Path(__file__).resolve().parents[1]
    for folder in (
        app / "services/agents",
        app / "services/llm",
        app / "services/analysis",
        app / "skills/pr-review",
        app.parents[1] / "platform-service/src/main",
    ):
        for file in folder.rglob("*"):
            if file.suffix in {".java", ".py", ".md", ".yml"}:
                source = file.read_text()
                for tag in (
                    "expected_blocking",
                    "holdout_test",
                    "dev_tune",
                    "CRV4-",
                    "PRM-",
                    "code_review_v5",
                    "services.evals",
                ):
                    assert tag not in source, (file, tag)
