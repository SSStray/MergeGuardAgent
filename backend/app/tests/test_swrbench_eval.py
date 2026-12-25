import asyncio
import json
import socket
from collections import Counter
from hashlib import sha256

import pytest
import tiktoken

from app.services.agents.review_pipeline import (
    PR_REVIEW_NEUTRAL_SYSTEM_PROMPT,
    CodeReviewPipeline,
)
from app.services.agents.review_strategy import load_skill
from app.services.evals.swrbench_adapter import (
    DATASET,
    _sample,
    adapt_instance,
    bucket_for,
    compute_metrics,
    judge_defect_match,
    load_dataset,
    paired_mcnemar,
)
from app.services.evidence_offload import EvidenceOffloadStore
from app.services.structured_repair import verify_citation_grounding
from scripts.review_fixtures import OfflineReview, make_report
from scripts.run_swrbench_eval import Experiment, OfflineJudge, main


@pytest.fixture(scope="module")
def dataset():
    return load_dataset()[0]


def test_frozen_sample_counts_and_commit_disjointness(dataset, tmp_path):
    digest = sha256(DATASET.read_bytes()).hexdigest()
    assert digest == DATASET.with_suffix(".sha256").read_text().split()[0]
    assert digest == "1492465deda31deff0fcb333b7cae83c5022f546b510506b2f66729c6f3acfbb"
    assert dataset["seed"] == 20261223
    cases = dataset["cases"]
    assert len({c["id"] for c in cases}) == len(cases) == 100
    assert len({c["repo"] for c in cases}) == 12
    assert [bucket_for(n) for n in (1499, 1500, 3999, 4000)] == ["short", "medium", "medium", "long"]
    for expected in (True, False):
        group = [c for c in cases if c["expected_blocking"] is expected]
        assert Counter(c["bucket"] for c in group) == {"short": 17, "medium": 16, "long": 17}
    enc = tiktoken.get_encoding("cl100k_base")
    commits, fixes = set(), set()
    for case in cases:
        audit = dataset["commit_audit"][case["id"]]
        commits.update(audit["pr_commit_shas"])
        fixes.update(filter(None, audit["resolution_shas"]))
        files = case["pr_payload"]["files"]
        assert len(files) == case["file_count"] > 0
        assert set(case["pr_payload"]) == {"number", "title", "body", "files"}
        assert len(case["pr_payload"]["body"]) <= 2000
        raw = "\n".join(f["patch"] for f in files)
        assert 1 <= len(enc.encode(raw, disallowed_special=())) == case["diff_tokens"] <= 32000
        assert bool(case["ground_truth_changes"]) == case["expected_blocking"]
        assert all(c["change_type"].startswith("F") for c in case["ground_truth_changes"])
    assert commits and fixes and commits.isdisjoint(fixes)
    path = tmp_path / DATASET.name
    path.write_bytes(DATASET.read_bytes() + b" ")
    path.with_suffix(".sha256").write_text(digest)
    with pytest.raises(ValueError, match="fingerprint"):
        load_dataset(path)


def test_adapt_uses_only_chronological_pr_commits_and_rejects_even_style_fix():
    row = {
        "repo": "team/tool",
        "instance_id": "team__tool-42",
        "pr_title": "Title",
        "pr_statement": "x" * 2200,
        "change_introduced": True,
        "pr_commits": [
            {
                "date": f"2025-03-0{day}T01:30:00+00:00",
                "sha": str(day),
                "diff": [{"file": "main.py", "patch": f"+v{day}"}],
            }
            for day in (2, 1)
        ],
        "pr_timeline": [{"diff": [{"file": "leak", "patch": "+secret"}]}],
        "all_commits": [{"sha": "fix"}],
        "changes": [
            {"change_type": "E.1", "change_resolve_info": {"commit_sha": "fix"}},
            {
                "change_type": "F.6",
                "change_resolve_info": None,
                "change_introducing": {"code_snippet": "reference"},
                "change_discussion": {"discussion_summary": "hidden", "original_reviewer_comment": "hidden"},
            },
        ],
    }
    case, audit = adapt_instance(row)
    assert audit["pr_commit_shas"] == ["1", "2"]
    assert case["pr_payload"] == {
        "number": 42,
        "title": "Title",
        "body": "x" * 2000,
        "files": [{"filename": "main.py", "patch": "+v1\n+v2"}],
    }
    assert [c["change_type"] for c in case["ground_truth_changes"]] == ["F.6"]
    row["changes"][0]["change_resolve_info"]["commit_sha"] = "1"
    with pytest.raises(ValueError, match="Fix commit"):
        adapt_instance(row)
    row["changes"] = [{"change_type": "E.2"}]
    assert adapt_instance(row) is None


def test_stratum_draw_is_order_independent_and_round_robin():
    pools = {repo: [{"repo": repo, "id": f"{repo}-{i}"} for i in range(20)] for repo in ("a", "b", "c", "d")}
    selection = _sample(pools, True, "short")
    reversed_input = {repo: list(reversed(pools[repo])) for repo in reversed(pools)}
    assert selection == _sample(reversed_input, True, "short")
    assert len({c["id"] for c in selection}) == 17
    for start in range(0, 16, 4):
        assert {c["repo"] for c in selection[start : start + 4]} == set(pools)


class Recorder(OfflineReview):
    def __init__(self):
        self.calls = []
        self.active = self.peak = 0

    async def chat_json_with_meta(self, prompt, payload, **kwargs):
        self.calls.append((prompt, payload))
        self.active += 1
        self.peak = max(self.active, self.peak)
        await asyncio.sleep(0)
        self.active -= 1
        reply, cost = self.answer(payload)
        return reply, {
            "ok": True,
            "cache_reported": True,
            "usage": {"prompt_tokens": cost, "prompt_cache_hit_tokens": cost // 2, "completion_tokens": 5},
        }

    def answer(self, payload):
        return make_report([]), 10


def assert_complete(shown, files):
    assert len(shown) == len(files)
    restored = {}
    for item in shown:
        lines = item["patch"].splitlines(keepends=True)
        assert not item["truncated"]
        assert [int(line.split("|", 1)[0]) for line in lines] == list(range(1, len(lines) + 1))
        restored[item["filename"]] = "".join(line.split("|", 1)[1] for line in lines)
    assert restored == {f["filename"]: f["patch"] for f in files}


@pytest.mark.asyncio
async def test_full_context_one_primary_every_line_in_all_100_cases(dataset):
    model = Recorder()
    pipe = CodeReviewPipeline(llm=model)
    for case in dataset["cases"]:
        pr = case["pr_payload"]
        run = await pipe.run(pr_payload=pr, orchestration_mode="full_context_single")
        assert run.llm_meta["calls"] == 1 and run.llm_meta["reviewer_calls"] == 0
        assert run.offload_stats["token_budget"] == 36000
        assert run.llm_meta["was_truncated"] is run.offload_stats["was_truncated"] is False
        assert run.offload_stats["raw_diff_tokens"] == case["diff_tokens"]
        assert run.llm_meta["evidence_tokens_fed"] <= 36000
        prompt, request = model.calls[-1]
        assert prompt == load_skill().prefix + PR_REVIEW_NEUTRAL_SYSTEM_PROMPT
        assert request["pr_meta"]["body"] == pr["body"]
        assert_complete(request["files_diff"], pr["files"])
    with pytest.raises(ValueError, match="budget"):
        await pipe.run(pr_payload=pr, orchestration_mode="full_context_single", token_budget=1)
    assert len(model.calls) == 100


@pytest.mark.asyncio
@pytest.mark.parametrize("count", [1, 4, 12])
async def test_parallel_isolated_file_map_reduce_and_lead_synthesis(count):
    files = [{"filename": f"{i}.py", "patch": "+some | code\n" * 5} for i in range(count)]
    model = Recorder()
    result = await CodeReviewPipeline(llm=model).run(
        pr_payload={"files": files}, orchestration_mode="file_map_reduce"
    )
    assert model.peak == min(5, count) == result.llm_meta["parallel_agents"]
    assert result.llm_meta["calls"] == len(model.calls) == model.peak + 1
    assert all(prompt == load_skill().prefix + PR_REVIEW_NEUTRAL_SYSTEM_PROMPT for prompt, _ in model.calls)
    maps = [p for _, p in model.calls[:-1]]
    for request in maps:
        assert "file_reviews" not in request
        assert request["pr_meta"]["changed_files"] == [f["filename"] for f in request["files_diff"]]
    assert_complete([f for m in maps for f in m["files_diff"]], files)
    assert max(len(m["files_diff"]) for m in maps) - min(len(m["files_diff"]) for m in maps) <= 1
    lead = model.calls[-1][1]
    assert_complete(lead["files_diff"], files)
    assert len(lead["file_reviews"]) == model.peak
    assert all(item["report"] == make_report([]) for item in lead["file_reviews"])
    assert result.llm_meta["reviewer_calls"] == 0


def finding(evidence="file.py:1"):
    return {
        "severity": "P2",
        "title": "Incorrect return value",
        "evidence": evidence,
        "required_action": "Return the computed value",
        "blocking": True,
    }


def test_citations_ignore_python_slices_and_reject_nonexistent_source():
    diff = EvidenceOffloadStore().offload_pr_diff({"files": [{"filename": "file.py", "patch": "+a[1:-1]"}]})
    assert not verify_citation_grounding(make_report([finding("file.py:1 a[1 : -1]")]), diff)[0]
    for value in ("missing.py:1 a[1:-1]", "a[1:-1]"):
        assert verify_citation_grounding(make_report([finding(value)]), diff)[0]


PR = {"number": 7, "title": "Example", "body": "", "files": [{"filename": "file.py", "patch": "+return x"}]}
CASE = {
    "id": "example-7",
    "expected_blocking": True,
    "pr_payload": PR,
    "bucket": "short",
    "repo": "example",
    "ground_truth_changes": [
        {
            "change_type": "F.2",
            "discussion_summary": "REF_ONLY",
            "introducing_snippet": "REF_SNIPPET",
            "resolution_explanation": "FIX_ONLY",
            "original_reviewer_comment": "human",
        }
    ],
}


class Readback(Recorder):
    def answer(self, payload):
        if "failing_fields" in payload:
            return {"confidence": 0.9}, 80
        if "candidate_report" in payload:
            assert payload["verified_diff_windows"][0]["content"].endswith("+return x")
            return {**make_report([]), "confidence": "invalid"}, 40
        if "diff_index" in payload and payload["turn"] == 1:
            return {"action": "read_evidence", "requests": [{"kind": "diff", "filename": "file.py"}]}, 10
        return make_report([finding()]), 20


@pytest.mark.asyncio
async def test_paired_m2_includes_reviewer_and_post_reviewer_repair_without_double_billing():
    client = Readback()
    experiment = Experiment(client, OfflineJudge(), dataset_sha256="test", offload_budget=4321)
    m1 = await experiment.review("M1", "example-7", PR)
    m2 = await experiment.review("M2", "example-7", PR, m1)
    assert client.calls[0][1]["remaining_read_token_budget"] == 4321
    assert client.calls[0][1]["max_readback_turns"] == 4
    assert len(client.calls) == 4
    assert m1["primary_sha256"] == m2["primary_sha256"]
    assert m1["report"]["review_findings"] and not m2["report"]["review_findings"]
    assert m1["llm_meta"]["prompt_tokens"] == 30
    meta = m2["llm_meta"]
    assert m2["replayed_calls"] == 2 and meta["calls"] == 4
    assert meta["reviewer_calls"] == meta["repair_calls"] == 1
    assert meta["prompt_tokens"] == 150 and meta["completion_tokens"] == 20
    assert meta["prompt_cache_hit_tokens"] == 75
    assert m2["reviewer_audit"]["escalation_reasons"] == ["blocking_findings_present"]
    independent = Experiment(client, OfflineJudge(), dataset_sha256="test", paired=False)
    fresh = await independent.review("M2", "example-7", PR)
    assert fresh["replayed_calls"] == 0 and len(client.calls) == 8


@pytest.mark.asyncio
@pytest.mark.parametrize(("confidence", "audits"), [(0.74, 1), (0.75, 0)])
async def test_m2_low_confidence_gate(confidence, audits):
    model = Recorder()
    model.answer = lambda payload: ({**make_report([]), "confidence": confidence}, 10)
    result = await CodeReviewPipeline(llm=model).run(
        pr_payload=PR, orchestration_mode="offload_conditional_reviewer"
    )
    assert result.llm_meta["reviewer_calls"] == audits


class Judge:
    model = "test-judge"

    def __init__(self):
        self.calls = []
        self.ok = True
        self.verdict = {
            "matched": True,
            "matched_change_indices": [0],
            "confidence": 0.95,
            "rationale": "Same bug",
        }

    async def chat_json_with_meta(self, prompt, payload):
        self.calls.append(payload)
        return self.verdict, {"ok": self.ok}


@pytest.mark.asyncio
async def test_judge_gate_reference_allowlist_and_verdict_validation():
    judge = Judge()
    report = make_report([finding()])
    for case, review in (
        ({**CASE, "expected_blocking": False}, report),
        (CASE, make_report([])),
        (CASE, make_report([{**finding(), "severity": "P3"}])),
    ):
        assert not (await judge_defect_match(judge, case, review))["matched"]
    assert not judge.calls
    assert await judge_defect_match(judge, CASE, report) == judge.verdict
    assert set(judge.calls[0]["ground_truth_changes"][0]) == {
        "discussion_summary",
        "change_type",
        "introducing_snippet",
    }
    for field, value in (
        ("matched_change_indices", [1]),
        ("matched", False),
        ("confidence", 1.1),
        ("matched_change_indices", [True]),
        ("matched_change_indices", [0, 0]),
    ):
        invalid = Judge()
        invalid.verdict[field] = value
        with pytest.raises(ValueError):
            await judge_defect_match(invalid, CASE, report)


@pytest.mark.asyncio
async def test_atomic_resume_after_failed_judge_and_label_isolation(tmp_path):
    model, judge = Readback(), Judge()
    judge.ok = False

    def experiment():
        return Experiment(model, judge, dataset_sha256="test", cache_dir=tmp_path)

    with pytest.raises(RuntimeError, match="Judge request failed"):
        await experiment().evaluate_case(CASE)
    assert len(list(tmp_path.glob("*/*.review.*.json"))) == 4
    assert not list(tmp_path.glob("*/*.judge.*.json"))
    calls = len(model.calls)
    judge.ok = True
    rows = await experiment().evaluate_case(CASE)
    assert rows["B1"]["judge"]["matched"]
    assert not rows["M2"]["judge"]["matched"]
    assert len(list(tmp_path.glob("*/*.judge.*.json"))) == 4
    assert all(
        word not in json.dumps(model.calls)
        for word in (
            "REF_ONLY",
            "REF_SNIPPET",
            "FIX_ONLY",
            "expected_blocking",
            "ground_truth_changes",
            CASE["id"],
        )
    )
    assert await experiment().evaluate_case(CASE) == rows
    assert len(model.calls) == calls and len(judge.calls) == 2


def test_metrics_and_exact_two_sided_correctness_pairing():
    def row(i, expected, predicted, matched):
        return {
            "id": str(i),
            "expected": expected,
            "predicted": predicted,
            "judge": {"matched": matched},
            "finding_count": int(predicted),
            "ungrounded_findings": int(i == 1),
            "latency_ms": 10,
            "llm_meta": Counter(
                {"cache_reported": True, "calls": 1, "prompt_tokens": 24, "prompt_cache_hit_tokens": 6}
            ),
        }

    rows = [
        row(0, True, True, True),
        row(1, True, True, False),
        row(2, True, False, False),
        row(3, False, True, False),
        row(4, False, False, False),
    ]
    scores = compute_metrics(rows)
    assert scores["precision"] == scores["recall"] == scores["f1"] == 2 / 3
    assert scores["fpr"] == 0.5
    assert (
        scores["defect_matched_precision"]
        == scores["defect_matched_recall"]
        == scores["defect_matched_f1"]
        == 1 / 3
    )
    assert scores["grounded_citation_rate"] == 2 / 3 and scores["prompt_cache_hit_rate"] == 0.25
    left = [row(i, True, True, True) for i in range(30)]
    right = [row(i, True, i < 6, False) for i in reversed(range(30))]
    tests = paired_mcnemar(left, right)
    assert tests["pr"]["p_value"] == 2 / 2**24
    assert tests["defect_matched"]["p_value"] == 2 / 2**30
    assert paired_mcnemar(rows, rows)["pr"]["p_value"] == 1
    with pytest.raises(ValueError):
        paired_mcnemar(rows, rows[:-1])


def test_offline_cli_no_network(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Unexpected network access")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setenv("LLM_API_KEY", "")
    main(
        [
            "--mode",
            "offline",
            "--limit",
            "6",
            "--concurrency",
            "2",
            "--cache-dir",
            str(tmp_path / "cache"),
            "--output-dir",
            str(tmp_path),
        ]
    )
    stem = tmp_path / "devagent_swrbench_100_offline"
    result = json.loads(stem.with_suffix(".json").read_text())
    assert result["n"] == 6 and result["audit"]["truncated"] == 0
    assert len(result["groups"]) == 4
    assert all(len(g["mcnemar"]) == 6 for g in result["groups"].values())
    assert result["replayed_calls"] > 0 and not (tmp_path / "cache").exists()
    assert "Offline smoke test" in stem.with_suffix(".md").read_text()


@pytest.mark.asyncio
async def test_offline_full_context_does_not_revert_to_head_scan():
    pr = {"files": [{"filename": "late.py", "patch": "+x = 1\n" * 60 + "+eval(x)"}]}
    result = await CodeReviewPipeline().run(
        pr_payload=pr, orchestration_mode="full_context_single", use_llm=False
    )
    assert not result.offload_stats["was_truncated"]
    assert any("late.py:61" in f["evidence"] for f in result.pr_report["review_findings"])


def test_mock_live_http_routing_and_resume_without_a_real_credential(tmp_path, monkeypatch):
    import secrets

    import httpx

    from app.core.config import settings

    credential = secrets.token_hex()
    monkeypatch.setattr(settings, "llm_api_key", credential)
    monkeypatch.setattr(settings, "llm_base_url", "https://example.invalid")
    requests = []

    async def post(self, url, **kwargs):
        request = kwargs["json"]
        model = request["model"]
        payload = json.loads(request["messages"][1]["content"])
        requests.append(model)
        if model == "gpt-6.2-sol":
            assert set(payload) == {"ground_truth_changes", "review_findings"}
            reply = Judge().verdict
        else:
            assert model == "gpt-6-luna" and "ground_truth_changes" not in payload
            if "files_diff" in payload:
                name = payload["files_diff"][0]["filename"]
                reply = make_report([finding(f"{name}:1")])
            else:
                assert "diff_index" in payload
                reply = make_report([])
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "choices": [{"message": {"content": json.dumps(reply)}}],
                "model": model,
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 5,
                    "prompt_tokens_details": {"cached_tokens": 3},
                },
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    args = [
        "--mode",
        "live",
        "--limit",
        "1",
        "--cache-dir",
        str(tmp_path / "cache"),
        "--output-dir",
        str(tmp_path),
    ]
    result = main(args)
    assert set(requests) == {"gpt-6-luna", "gpt-6.2-sol"}
    assert requests.count("gpt-6.2-sol") == 1
    assert result["groups"]["overall"]["metrics"]["B1"]["defect_matched_f1"] == 1
    assert result["groups"]["overall"]["metrics"]["B2"]["prompt_cache_hit_rate"] == 0.25
    requests.clear()
    assert main(args) == result
    assert not requests
    main([*args, "--offload-budget", "4200"])
    assert requests == ["gpt-6-luna"]
    assert all(credential not in p.read_text() for p in tmp_path.rglob("*") if p.is_file())


@pytest.mark.asyncio
async def test_failed_review_never_becomes_a_cached_clean_prediction(tmp_path):
    class Failed(Recorder):
        async def chat_json_with_meta(self, *args, **kwargs):
            return {}, {"ok": False, "status_code": 503}

    experiment = Experiment(Failed(), OfflineJudge(), dataset_sha256="test", cache_dir=tmp_path)
    with pytest.raises(RuntimeError, match="Unsuccessful review"):
        await experiment.review("B1", CASE["id"], PR)
    assert not list(tmp_path.rglob("*.json"))


@pytest.mark.asyncio
async def test_multi_perspective_agg_fans_out_three_perspectives_and_verifies_in_lead():
    files = [
        {"filename": "pkg/calc.py", "patch": "@@ -1,2 +1,2 @@\n-return a + b\n+return a - b\n"},
        {"filename": "pkg/api.py", "patch": "@@ -1,2 +1,2 @@\n-def f(x, flag=True):\n+def f(x, flag=False):\n"},
    ]
    model = Recorder()
    result = await CodeReviewPipeline(llm=model).run(
        pr_payload={"number": 42, "title": "Fix calc", "body": "", "files": files},
        orchestration_mode="multi_perspective_agg",
    )
    assert model.peak == 3 == result.llm_meta["parallel_agents"]
    assert result.llm_meta["calls"] == len(model.calls) == 4
    assert result.llm_meta["reviewer_calls"] == 0
    # Shared static system prompt across all 4 calls maximizes prompt-cache prefix hits.
    assert all(prompt == load_skill().prefix + PR_REVIEW_NEUTRAL_SYSTEM_PROMPT for prompt, _ in model.calls)
    perspectives = [payload for _, payload in model.calls[:-1]]
    roles = {p["reviewer_role"] for p in perspectives}
    assert roles == {
        "correctness_edge_reviewer",
        "api_contract_security_reviewer",
        "regression_invariant_reviewer",
    }
    assert all(p.get("perspective_focus") for p in perspectives)
    lead = model.calls[-1][1]
    assert len(lead["perspective_reviews"]) == 3
    assert {item["role"] for item in lead["perspective_reviews"]} == roles
    assert_complete(lead["files_diff"], files)


def test_stratified_limit_and_mpa_offline_runner(tmp_path, dataset):
    from scripts.run_swrbench_eval import select_stratified

    sliced = select_stratified(dataset["cases"], 20)
    assert len(sliced) == 20
    assert sum(c["expected_blocking"] for c in sliced) == 10
    assert {c["bucket"] for c in sliced} == {"short", "medium", "long"}

    report = main(
        [
            "--mode",
            "offline",
            "--arms",
            "B1,MPA",
            "--stratified-limit",
            "6",
            "--tag",
            "mpa_smoke",
            "--output-dir",
            str(tmp_path),
        ]
    )
    assert report["n"] == 6
    assert list(report["arms"]) == ["B1", "MPA"]
    assert (tmp_path / "devagent_swrbench_6_mpa_smoke_offline.md").exists()
    assert (tmp_path / "devagent_swrbench_6_mpa_smoke_offline.json").exists()
