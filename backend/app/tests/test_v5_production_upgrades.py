import hashlib
import hmac
import inspect
import sqlite3
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.api.routes import review_engine, webhooks
from app.main import app
from app.services import evidence_offload
from app.services.agents import review_pipeline
from app.services.agents.review_pipeline import CodeReviewPipeline, count_tokens
from app.services.analysis import offline_review_stubs
from app.services.evidence_offload import EvidenceOffloadStore, classify_file_role
from app.services.structured_repair import PartialFieldRepairer, verify_citation_grounding
from app.services.tools.repo_context import RepoContextReader


PR = {"number": 123, "files": [
    {"filename": "src/file.py", "patch": "@@ -10,2 +12,3 @@   def run():  \n-previous\n+next_value\n context\n+end"},
]}
CI = {"conclusion": "failure", "logs_text": "start\ncompiling\nunknown result"}


def report(*citations):
    return {
        "summary": "Checked the change",
        "merge_recommendation": "修改后合入" if citations else "建议合入",
        "review_findings": [
            {"severity": "P1" if i % 2 else "P2", "title": "Check", "evidence": text,
             "required_action": "Fix", "blocking": True}
            for i, text in enumerate(citations)
        ],
        "blocking_issues": ["Check"] if citations else [],
        "key_changes": ["Preserve this field"],
        "confidence": 0.83,
    }


class ScriptedLLM:
    api_key = "mock"
    model = "mock-review"

    def __init__(self, *replies):
        self.replies = iter(replies)
        self.requests = []

    async def chat_json_with_meta(self, system_prompt, user_payload, **kwargs):
        self.requests.append(user_payload)
        return next(self.replies), {"ok": True, "model": self.model}


def test_structural_hunks_never_depend_on_changed_source_text():
    store = EvidenceOffloadStore()
    artifact = store.offload_pr_diff(PR)
    assert artifact.index_summary["indexing_strategy"] == "structural_hunk_v2"
    hunk = artifact.diff_files["src/file.py"].hunk_anchors[0]
    assert hunk["file_role"] == "code" and hunk["symbol_hint"] == "def run():"
    assert (hunk["added_lines"], hunk["deleted_lines"], hunk["changed_lines"]) == (2, 1, 3)
    assert hunk["added_line_numbers"] == [3, 5] and hunk["deleted_line_numbers"] == [2]
    assert hunk["risk_lines"] == [2, 3, 5] and hunk["has_risk_signal"]
    changed = ["@@ -10,2 +12,3 @@   def run():  ", "-eval(x)", "+exec(x)", " other", "+pass"]
    assert store._extract_diff_anchors("src/file.py", changed) == [hunk]
    first, last = store._extract_diff_anchors("x_test.go", [
        "--- a/x_test.go", "+++ b/x_test.go", "@@ -1 +1 @@ " + "x" * 200,
        *(["+anything"] * 20), "@@ -55,1 +55,0 @@", "-old",
    ])
    assert first["added_line_numbers"] == list(range(4, 20)) and len(first["symbol_hint"]) == 120
    assert not first["has_risk_signal"] and last["deleted_line_numbers"] == [25]
    assert store.offload_ci_log(CI).index_summary["tail_window"]["end_line"] == 3
    assert store.offload_ci_log({"logs_text": "neutral"}).index_summary["tail_window"]
    assert store.offload_ci_log({"conclusion": "failure"}).index_summary["tail_window"]
    assert store.offload_ci_log(CI).error_anchors == []
    for name, role in {"auth/foo.py": "security", "api/UserDto.java": "contract", "migrations/up.py": "migration",
                       "change.sql": "migration", "thing_test.go": "test", "config.toml": "config",
                       "docs/auth.py": "doc", "service/run.py": "code"}.items():
        assert classify_file_role(name) == role


def test_production_paths_have_no_benchmark_literals():
    banned = (
        "risk_pattern", "postcomment", "pr_summary", "draftstatus", "jdbctemplate", "x-user-role",
        "parseunsecuredclaims", "bigdecimal", r"literal\[", "setauthentication", "forcedeletedraft",
        "master-debug", "123456", "dev-secret-123", "authresponsemapper", r"ledger\.credit\(orderid",
        r"process_item\(db", r"this\.executetransactional", r"roles:\s*list\[str\]", r"start\s*=\s*\(page",
    )
    for module in (review_pipeline, evidence_offload, offline_review_stubs):
        source = inspect.getsource(module).lower()
        assert not [literal for literal in banned if literal in source]


@pytest.mark.asyncio
async def test_offline_hunk_round_robin_is_bounded():
    payload = {"files": [
        {"filename": "one.py", "patch": "+x\n" * 600},
        {"filename": "other.py", "patch": "@@ -1 +1 @@\n+safe()\n@@ -100 +100 @@\n+eval(input())"},
    ]}
    result = await CodeReviewPipeline(max_steps=2).run(pr_payload=payload, use_llm=False)
    assert [e["anchor"] for e in result.read_events] == ["one.py:1-200", "other.py:1-4"]
    assert "other.py:4" in result.pr_report["review_findings"][0]["evidence"]


def test_sqlite_cross_worker_roundtrip_dedup_and_expiry(tmp_path, monkeypatch):
    path = tmp_path / "nested" / "evidence.sqlite3"
    now = [1000.0]
    monkeypatch.setattr(evidence_offload, "time", SimpleNamespace(time=lambda: now[0]))
    first = EvidenceOffloadStore(path, ttl_seconds=10)
    diff = first.offload_pr_diff(PR)
    second = EvidenceOffloadStore(path, ttl_seconds=10)
    assert second.get_artifact(diff.artifact_id) == diff
    assert second.read_diff_lines(diff.artifact_id, "src/file.py", start_line=2, line_count=2)["content"] == (
        "   2 | -previous\n   3 | +next_value"
    )
    assert second.offload_pr_diff({**PR, "number": 124}).artifact_id == diff.artifact_id
    ci = second.offload_ci_log(CI)
    assert first.get(ci.artifact_id) == ci
    assert first.read_log_window(ci.artifact_id, 3)["content"].endswith("3 | unknown result")
    assert first.offload_ci_log(CI).artifact_id == ci.artifact_id
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert db.execute("SELECT count(*) FROM evidence_artifacts").fetchone()[0] == 2
    now[0] += 10
    assert not first.exists(diff.artifact_id) and second.get_artifact(ci.artifact_id) is None
    with pytest.raises(KeyError):
        first.read_diff_lines(diff.artifact_id, "src/file.py")
    with pytest.raises(KeyError):
        second.read_log_range(ci.artifact_id)
    assert second.prune_expired() == 2 and first.prune_expired() == 0
    memory = EvidenceOffloadStore(ttl_seconds=0)
    artifact = memory.offload_pr_diff(PR)
    assert not memory.exists(artifact.artifact_id) and memory.prune_expired() == 1


def test_first_open_retries_wal_contention(tmp_path, monkeypatch):
    real_connect = sqlite3.connect
    attempts = []

    class BusyOnce(sqlite3.Connection):
        def execute(self, sql, *args):
            if sql == "PRAGMA journal_mode=WAL":
                attempts.append(sql)
                if len(attempts) == 1:
                    error = sqlite3.OperationalError("database is locked")
                    error.sqlite_errorcode = sqlite3.SQLITE_BUSY
                    raise error
            return super().execute(sql, *args)

    monkeypatch.setattr(sqlite3, "connect", lambda *args, **kw: real_connect(*args, factory=BusyOnce, **kw))
    store = EvidenceOffloadStore(tmp_path / "first.db")
    assert len(attempts) == 2
    assert store.exists(store.offload_pr_diff(PR).artifact_id)


def test_concurrent_content_addressed_writers(tmp_path):
    path = tmp_path / "concurrent.db"
    store = EvidenceOffloadStore(path)

    def put_and_get(_):
        worker = EvidenceOffloadStore(path)
        artifact = worker.offload_pr_diff(PR)
        return store.get_artifact(artifact.artifact_id).artifact_id

    with ThreadPoolExecutor(max_workers=5) as pool:
        assert len(set(pool.map(put_and_get, range(24)))) == 1
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM evidence_artifacts").fetchone()[0] == 1


def test_repo_reader_guards_every_discovery_path(tmp_path):
    root = tmp_path / "checkout"
    root.mkdir()
    (root / "lib.py").write_text("def sample():\n    return 123\nsample_suffix = 42\n")
    (root / "use.py").write_text("sample()\n")
    (root / ".git").mkdir()
    (root / ".git" / "hidden").write_text("sample")
    (root / "binary").write_bytes(b"sample\x00")
    (root / "big").write_bytes(b"a" * (1024 * 1024) + b"sample")
    outside = tmp_path / "outside"
    outside.write_text("sample")
    (root / "link").symlink_to(outside)
    (root / "elsewhere").symlink_to(tmp_path)
    for name in (".env.sample", ".npmrc", "secret.pem", "id_rsa.pub", "credentials.json", "private.key"):
        (root / name).write_text("sample")
    with pytest.raises(ValueError):
        RepoContextReader(tmp_path, allowed_roots=[root])
    with pytest.raises(ValueError):
        RepoContextReader(outside)
    reader = RepoContextReader(root, allowed_roots=[tmp_path])
    chunk = reader.read_repo_file("lib.py", start_line=2, line_count=1)
    assert chunk["content"] == "   2 |     return 123"
    assert chunk["anchor"] == "repo:lib.py:2-2" and chunk["total_lines"] == 3 and chunk["has_more"]
    assert reader.list_related_files("lib.py") == ["use.py"]
    result = reader.search_symbol("sample")
    assert result["total_matches"] == 2
    assert [hit["anchor"] for hit in result["matches"]] == ["repo:lib.py:1-1", "repo:use.py:1-1"]
    assert reader.search_symbol("sample.*")["matches"] == []
    assert len(reader.search_symbol("sample", max_results=1)["matches"]) == 1
    for bad in ("../outside", str(outside), "link", "elsewhere/outside", ".env", ".env.sample", ".pypirc",
                ".npmrc", "secret.pem", "id_rsa", "id_rsa.pub", "credentials.json", "private.key",
                "a.p12", "a.pfx", ".git/hidden", "binary", "big"):
        with pytest.raises(ValueError):
            reader.read_repo_file(bad)


def test_internal_root_is_opt_in_and_scoped(tmp_path, monkeypatch):
    client = TestClient(app)
    monkeypatch.setattr(review_engine.settings, "internal_service_token", "local")
    monkeypatch.setattr(review_engine, "_OFFLOAD_STORE", EvidenceOffloadStore())
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    headers = {"X-Internal-Service-Token": "local"}

    def run(root):
        return client.post("/api/internal/reviews/run", headers=headers, json={
            "pr_payload": PR, "repo_root": str(root), "use_llm": False,
        })

    monkeypatch.setattr(review_engine.settings, "review_allowed_repo_roots", " , ")
    assert run(allowed).status_code == 403
    monkeypatch.setattr(review_engine.settings, "review_allowed_repo_roots", str(allowed))
    assert run(tmp_path).status_code == 403
    (allowed / ".git").mkdir()
    assert run(allowed / ".git").status_code == 403
    assert run(allowed).json()["offload_stats"]["repo_context_available"]


@pytest.mark.asyncio
async def test_online_repo_tools_share_evidence_budget_with_diff_and_reviewer(tmp_path):
    (tmp_path / "call.py").write_text("invoke()\n")
    (tmp_path / "lib.py").write_text("def invoke():\n    return 1\n" + "x = 123\n" * 100)
    symbol = {"kind": "repo_symbol", "symbol": "invoke"}
    llm = ScriptedLLM(
        {"action": "read_evidence", "requests": [
            symbol, symbol, {"kind": "diff", "filename": "src/file.py", "start_line": 2, "line_count": 2},
            {"kind": "repo_file", "filename": "lib.py", "start_line": 2, "line_count": 80},
        ]},
        {"action": "final_report", "report": report("repo:call.py:1 and src/file.py:2")},
        report("repo:call.py:1 and src/file.py:2"),
    )
    result = await CodeReviewPipeline(llm=llm).run(pr_payload=PR, repo_root=tmp_path, token_budget=160)
    assert llm.requests[0]["pr_meta"]["repo_context_available"]
    assert [e["tool_name"] for e in result.read_events] == [
        "repo.search_symbol", "evidence.read_diff_lines", "repo.read_file",
    ]
    windows = llm.requests[1]["inspected_repo_windows"]
    assert windows == llm.requests[2]["verified_repo_windows"]
    assert windows[0]["anchor"] == "repo:call.py:1-1" and "invoke()" in windows[0]["content"]
    assert len(windows[-1]["content"].splitlines()) < 80
    assert result.offload_stats["repo_context_available"] and result.offload_stats["repo_read_count"] == 2
    shown = windows + llm.requests[1]["inspected_diff_windows"]
    assert sum(count_tokens(w["content"]) for w in shown) <= result.offload_stats["evidence_tokens_fed"] <= 160
    assert result.repair_trace["grounding_stats"]["verified_citations"] == 2
    assert result.dag_trace[-1]["grounding_stats"] == result.repair_trace["grounding_stats"]


@pytest.mark.asyncio
async def test_ci_tail_and_repo_reads_share_budget_and_ground_only_visible_lines(tmp_path):
    (tmp_path / "call.py").write_text("run()\n")
    llm = ScriptedLLM(
        {"action": "read_evidence", "requests": [
            {"kind": "ci_window", "center_line": 3, "before": 0, "after": 0},
            {"kind": "ci_range", "start_line": 3, "line_count": 1},
            {"kind": "repo_file", "filename": "call.py"},
        ]},
        report("ci_log:3 and repo:call.py:1"),
    )
    result = await CodeReviewPipeline(llm=llm).run(
        pr_payload=PR, ci_run=CI, repo_reader=RepoContextReader(tmp_path),
        reviewer_mode="off", token_budget=80,
    )
    assert llm.requests[0]["ci_index"]["tail_window"]["end_line"] == 3
    assert [e["anchor"] for e in result.read_events] == ["ci_log:3-3", "repo:call.py:1-1"]
    assert result.repair_trace["final_valid"] and result.repair_trace["grounding_stats"]["verified_citations"] == 2
    assert 0 < result.offload_stats["evidence_tokens_fed"] <= 80


@pytest.mark.asyncio
async def test_shared_budget_cannot_verify_clipped_repo_lines_or_unavailable_tools(tmp_path):
    (tmp_path / "reader.py").write_text("start\n" + "long_line " * 1000)
    requests = {"action": "read_evidence", "requests": [
        {"kind": "repo_file", "filename": "reader.py"},
        {"kind": "repo_file", "filename": "../outside.py"},
    ]}
    for root in (None, tmp_path):
        llm = ScriptedLLM(requests, report("repo:reader.py:2"), {})
        result = await CodeReviewPipeline(llm=llm).run(
            pr_payload=PR, repo_root=root, reviewer_mode="off", token_budget=40,
        )
        assert not result.repair_trace["final_valid"]
        assert result.offload_stats["repo_context_available"] == (root is not None)
        assert result.offload_stats["repo_read_count"] == int(root is not None)
        assert result.offload_stats["evidence_tokens_fed"] <= 40
        assert llm.requests[1]["previous_read_errors"]
        if root is not None:
            assert result.read_events[0]["anchor"] == "repo:reader.py:1-1"
            assert result.repair_trace["grounding_stats"]["unread_citations"] == 1


def test_citations_must_be_real_in_range_and_covered_without_gaps(tmp_path):
    store = EvidenceOffloadStore()
    diff = store.offload_pr_diff(PR)
    ci = store.offload_ci_log(CI)
    (tmp_path / "caller.py").write_text("one\ntwo\nthree")
    windows = [store.read_diff_lines(diff.artifact_id, "src/file.py", start_line=n, line_count=1)
               for n in (2, 3, 5)]
    violations, stats = verify_citation_grounding(
        report("file.py:2-3, ci_log:1-2, repo:caller.py:2", "missing.py:1", "file.py:999", "src/file.py:2-5"),
        diff, ci, windows, [store.read_log_range(ci.artifact_id, line_count=2)],
        [RepoContextReader(tmp_path).read_repo_file("caller.py", start_line=2, line_count=1)], True,
    )
    assert stats == {
        "total_citations": 6, "verified_citations": 3, "unverified_citations": 3,
        "out_of_range_citations": 1, "unread_citations": 1, "ungrounded_findings": 3, "grounding_rate": 0.5,
    }
    assert [v.field for v in violations] == [f"review_findings[{i}].evidence" for i in (1, 2, 3)]
    assert all(v.kind == "grounding" for v in violations)
    assert verify_citation_grounding(report())[1]["grounding_rate"] == 1.0
    assert verify_citation_grounding(report("No citation"), diff)[1]["grounding_rate"] == 0.0
    ambiguous = store.offload_pr_diff({"files": PR["files"] + [{"filename": "other/file.py", "patch": "+line"}]})
    assert verify_citation_grounding(report("file.py:1"), ambiguous)[0]
    assert verify_citation_grounding(report("src/file.py:0-1", "ci_log:2-1"), diff, ci)[1]["out_of_range_citations"] == 2


@pytest.mark.asyncio
async def test_grounding_repair_preserves_other_findings_and_reports_unfixable_errors():
    store = EvidenceOffloadStore()
    diff = store.offload_pr_diff(PR)
    original = report("file.py:2", "file.py:999")
    llm = ScriptedLLM({**report("file.py:5", "src/file.py:3"), "summary": "overwrite", "key_changes": []})
    result = await PartialFieldRepairer(llm).validate_and_repair_pr_review(original, report(), diff_artifact=diff)
    assert result.final_valid and not result.initial_valid and result.repair_mode == "llm_partial_repair"
    assert llm.requests[0]["failing_fields"] == ["review_findings"]
    assert result.data["summary"] == original["summary"] and result.data["key_changes"] == original["key_changes"]
    assert result.data["review_findings"][0] == original["review_findings"][0]
    assert result.grounding_stats["verified_citations"] == 2
    for client in (None, ScriptedLLM({"review_findings": []}), ScriptedLLM({})):
        failed = await PartialFieldRepairer(client).validate_and_repair_pr_review(
            original, report(), diff_artifact=diff, allow_llm_repair=client is not None,
        )
        assert not failed.final_valid and failed.data["review_findings"] == original["review_findings"]
        assert failed.violations_after[0]["kind"] == "grounding"
        assert failed.grounding_stats["out_of_range_citations"] == 1


@pytest.mark.asyncio
async def test_pipeline_cannot_claim_unread_evidence():
    llm = ScriptedLLM(report("src/file.py:3"), {})
    result = await CodeReviewPipeline(llm=llm).run(pr_payload=PR, reviewer_mode="off")
    assert result.repair_trace["final_valid"] is False
    assert result.repair_trace["grounding_stats"]["unread_citations"] == 1
    assert result.dag_trace[-1]["status"] == "failed"


def test_webhook_fails_closed_and_deduplicates_after_verification(monkeypatch):
    body = b'{"repository":{"full_name":"sample/project"}}'
    for secret in (None, "", "   "):
        monkeypatch.setattr(webhooks.settings, "github_webhook_secret", secret)
        with pytest.raises(HTTPException) as err:
            webhooks.verify_signature(body, None)
        assert err.value.status_code == 503
    monkeypatch.setattr(webhooks.settings, "github_webhook_secret", "mock-signing-key")
    monkeypatch.setattr(webhooks, "_deliveries", OrderedDict())
    monkeypatch.setattr(webhooks, "find_repo_by_full_name", lambda _: SimpleNamespace(id=1))
    sync = Mock()
    monkeypatch.setattr(webhooks, "sync_repository_by_id", sync)
    client = TestClient(app)
    headers = {"X-GitHub-Delivery": "delivery-one", "X-GitHub-Event": "push", "X-Hub-Signature-256": "sha256=bad"}
    assert client.post("/api/webhooks/github", content=body, headers=headers).status_code == 401
    headers["X-Hub-Signature-256"] = "sha256=" + hmac.new(b"mock-signing-key", body, hashlib.sha256).hexdigest()
    first = client.post("/api/webhooks/github", content=body, headers=headers)
    assert first.json()["delivery_id"] == "delivery-one" and first.json()["action"] == "sync_scheduled"
    second = client.post("/api/webhooks/github", content=body, headers=headers)
    assert second.json()["deduplicated"] and second.json()["accepted"]
    sync.assert_called_once()
    for i in range(1000):
        assert not webhooks._duplicate_delivery(str(i))
    assert len(webhooks._deliveries) == 1000 and "delivery-one" not in webhooks._deliveries
