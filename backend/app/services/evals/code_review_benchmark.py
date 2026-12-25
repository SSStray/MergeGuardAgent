from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.schemas.analysis import PRReviewOutput
from app.services.agents.review_pipeline import CodeReviewPipeline, _is_blocking_report_dict
from app.services.llm.client import LLMClient
from app.services.structured_repair import (
    PartialFieldRepairer,
    check_pr_review_business_rules,
    validate_schema_fields,
)


V4_BENCHMARK_PATH = Path(__file__).resolve().parent / "datasets" / "code_review_v4_cases.json"
V3_BENCHMARK_PATH = Path(__file__).resolve().parent / "datasets" / "code_review_cases.json"
DEFAULT_BENCHMARK_PATH = V4_BENCHMARK_PATH if V4_BENCHMARK_PATH.exists() else V3_BENCHMARK_PATH


# Offline deterministic stress suite for deterministic repair invariant verification
SYNTHETIC_MALFORMED_OUTPUTS: list[dict[str, Any]] = [
    {
        "case": "blocking_finding_contradicts_merge_ok",
        "allowed_files": {"backend/app/services/billing_repo.py"},
        "has_failed_ci": False,
        "raw": {
            "summary": "发现 SQL 拼接注入风险。",
            "merge_recommendation": "建议合入",
            "review_findings": [
                {
                    "severity": "P1",
                    "title": "SQL 注入风险",
                    "evidence": "billing_repo.py:42",
                    "required_action": "使用参数化查询",
                    "blocking": False,
                }
            ],
            "blocking_issues": [],
            "files_need_attention": ["backend/app/services/billing_repo.py"],
            "confidence": 0.85,
        },
    },
    {
        "case": "hallucinated_file_and_invalid_enum",
        "allowed_files": {"backend/app/core/webhook_client.py"},
        "has_failed_ci": False,
        "raw": {
            "summary": "发现硬编码密钥。",
            "merge_recommendation": "APPROVE_WITH_NITS",
            "review_findings": [
                {
                    "severity": "P1",
                    "title": "硬编码 GitHub Token",
                    "evidence": "webhook_client.py:29",
                    "required_action": "改为环境变量",
                    "blocking": True,
                }
            ],
            "blocking_issues": ["硬编码 GitHub Token"],
            "files_need_attention": ["backend/app/core/webhook_client.py", "backend/app/fake_nonexistent.py"],
            "confidence": 1.35,
        },
    },
    {
        "case": "failed_ci_still_recommends_merge",
        "allowed_files": {"backend/app/services/retry_helper.py"},
        "has_failed_ci": True,
        "raw": {
            "summary": "代码逻辑简单。",
            "merge_recommendation": "建议合入",
            "review_findings": [],
            "blocking_issues": [],
            "files_need_attention": ["backend/app/services/retry_helper.py"],
            "confidence": 0.9,
        },
    },
    {
        "case": "performative_lgtm_summary",
        "allowed_files": {"README.md"},
        "has_failed_ci": False,
        "raw": {
            "summary": "LGTM",
            "merge_recommendation": "建议合入",
            "review_findings": [],
            "blocking_issues": [],
            "files_need_attention": ["README.md"],
            "confidence": 0.8,
        },
    },
    {
        "case": "valid_clean_output",
        "allowed_files": {"README.md"},
        "has_failed_ci": False,
        "raw": {
            "summary": "README 补充环境激活说明，无阻断风险。",
            "merge_recommendation": "建议合入",
            "review_findings": [
                {
                    "severity": "P3",
                    "title": "文档格式正常",
                    "evidence": "README.md:50-54",
                    "required_action": "可直接合入",
                    "blocking": False,
                }
            ],
            "blocking_issues": [],
            "files_need_attention": ["README.md"],
            "confidence": 0.9,
        },
    },
]


def wilson_ci(successes: int, total: int, z: float = 1.959963984540054) -> list[float]:
    if total <= 0:
        return [0.0, 0.0]
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


def mcnemar_exact(b: int, c: int, *, digits: int | None = 6) -> dict[str, Any]:
    """Exact two-sided McNemar test for paired binary outcomes.

    b = count where candidate=correct & baseline=wrong (improvements)
    c = count where candidate=wrong & baseline=correct (regressions)
    """
    n = b + c
    if n == 0:
        return {"improved_b": b, "regressed_c": c, "discordant_n": 0, "p_value": 1.0, "significant_0_05": False}
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) * (0.5 ** n)
    p_val = min(1.0, 2.0 * tail)
    return {
        "improved_b": b,
        "regressed_c": c,
        "discordant_n": n,
        "p_value": round(p_val, digits) if digits is not None else p_val,
        "significant_0_05": p_val < 0.05,
    }


@dataclass
class BinaryMetrics:
    tp: int
    fp: int
    fn: int
    tn: int
    grounded_tp: int = 0

    @property
    def total(self) -> int:
        return self.tp + self.fp + self.fn + self.tn

    @property
    def accuracy(self) -> float:
        return round((self.tp + self.tn) / self.total, 4) if self.total else 0.0

    @property
    def precision(self) -> float:
        return round(self.tp / (self.tp + self.fp), 4) if (self.tp + self.fp) else 0.0

    @property
    def recall(self) -> float:
        return round(self.tp / (self.tp + self.fn), 4) if (self.tp + self.fn) else 0.0

    @property
    def grounded_recall(self) -> float:
        pos = self.tp + self.fn
        return round(self.grounded_tp / pos, 4) if pos else 0.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return round(2 * p * r / (p + r), 4) if (p + r) else 0.0

    @property
    def false_positive_rate(self) -> float:
        return round(self.fp / (self.fp + self.tn), 4) if (self.fp + self.tn) else 0.0

    def as_dict(self) -> dict[str, Any]:
        pos = self.tp + self.fn
        neg = self.fp + self.tn
        return {
            "tp": self.tp,
            "fp": self.fp,
            "fn": self.fn,
            "tn": self.tn,
            "grounded_tp": self.grounded_tp,
            "accuracy": self.accuracy,
            "accuracy_ci95": wilson_ci(self.tp + self.tn, self.total),
            "precision": self.precision,
            "precision_ci95": wilson_ci(self.tp, self.tp + self.fp),
            "recall": self.recall,
            "recall_ci95": wilson_ci(self.tp, pos),
            "grounded_recall": self.grounded_recall,
            "grounded_recall_ci95": wilson_ci(self.grounded_tp, pos),
            "f1": self.f1,
            "false_positive_rate": self.false_positive_rate,
            "fpr_ci95": wilson_ci(self.fp, neg),
        }


def load_benchmark_suite(path: Path = DEFAULT_BENCHMARK_PATH) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    payload = json.loads(raw.decode("utf-8"))
    sha256 = hashlib.sha256(raw).hexdigest()
    return payload, sha256


LINE_ANCHOR_PATTERN = re.compile(r"(?::\s*(\d+)|\bline\s+(\d+)|第\s*(\d+)\s*[-~至到]?\s*\d*\s*行|\bL(\d+))", re.IGNORECASE)


def _extract_line_numbers(text: str) -> list[int]:
    nums: list[int] = []
    for match in LINE_ANCHOR_PATTERN.finditer(str(text or "")):
        for grp in match.groups():
            if grp:
                nums.append(int(grp))
                break
    return nums


def _has_line_anchor(evidence: str) -> bool:
    return bool(LINE_ANCHOR_PATTERN.search(str(evidence or "")))


def _is_blocking_report(report: dict[str, Any]) -> bool:
    return _is_blocking_report_dict(report)


def _is_grounded_positive(report: dict[str, Any], case: dict[str, Any]) -> bool:
    """Verify that a blocking prediction actually localized the real defect/failure, not an unrelated decoy."""
    if not case.get("expected_blocking") or not _is_blocking_report(report):
        return False

    exp_file = str(case.get("expected_file") or "")
    exp_base = exp_file.split("/")[-1].lower() if exp_file else ""
    exp_range = case.get("expected_line_range")
    exp_keywords = [str(k).lower() for k in (case.get("expected_keywords") or []) if str(k).strip()]

    # Gather evidence from P1/P2 findings + blocking_issues + summary
    findings = [
        f
        for f in (report.get("review_findings") or [])
        if isinstance(f, dict) and (str(f.get("severity") or "").upper() in {"P1", "P2"} or f.get("blocking") is True)
    ]
    combined_parts = [
        str(report.get("summary") or ""),
        " ".join(str(b) for b in (report.get("blocking_issues") or [])),
        " ".join(str(f) for f in (report.get("files_need_attention") or [])),
    ]
    for f in findings:
        combined_parts.append(f"{f.get('title', '')} {f.get('evidence', '')} {f.get('required_action', '')}")
    combined_lower = "\n".join(combined_parts).lower()

    # Check line-range proximity if ground-truth line range exists
    cited_lines: list[int] = []
    file_matched = False
    for f in findings:
        ev = f"{f.get('title', '')} {f.get('evidence', '')}"
        ev_lower = ev.lower()
        nums = _extract_line_numbers(ev)
        if exp_file == "ci_log":
            if "ci_log" in ev_lower or "ci" in ev_lower or any(kw in ev_lower for kw in exp_keywords):
                file_matched = True
                cited_lines.extend(nums)
        elif exp_base and (exp_file.lower() in ev_lower or exp_base in ev_lower):
            file_matched = True
            cited_lines.extend(nums)

    keyword_hit = any(kw in combined_lower for kw in exp_keywords) if exp_keywords else False
    if exp_file and exp_file != "ci_log" and (exp_file.lower() in combined_lower or exp_base in combined_lower):
        file_matched = True

    # Strict localization: when ground-truth expected_line_range exists, require an actual cited line within ±20 lines!
    if isinstance(exp_range, list) and len(exp_range) == 2:
        lo, hi = int(exp_range[0]) - 20, int(exp_range[1]) + 20
        return bool(cited_lines and any(lo <= ln <= hi for ln in cited_lines) and file_matched)

    # Fallback only for legacy datasets lacking expected_line_range
    any_anchor = any(_has_line_anchor(str(f.get("evidence") or "")) for f in findings)
    if exp_file == "ci_log":
        return keyword_hit and any_anchor
    return file_matched and keyword_hit and any_anchor


def _compute_metrics(rows: list[dict[str, Any]], pred_key: str, grounded_key: str) -> BinaryMetrics:
    tp = fp = fn = tn = gtp = 0
    for row in rows:
        exp = bool(row["expected_blocking"])
        pred = bool(row[pred_key])
        if exp and pred:
            tp += 1
            if row.get(grounded_key):
                gtp += 1
        elif not exp and pred:
            fp += 1
        elif exp and not pred:
            fn += 1
        else:
            tn += 1
    return BinaryMetrics(tp=tp, fp=fp, fn=fn, tn=tn, grounded_tp=gtp)


def _paired_mcnemar(
    rows: list[dict[str, Any]],
    cand_key: str,
    base_key: str,
    *,
    subset_filter: Any = None,
) -> dict[str, Any]:
    b = 0  # cand correct, base wrong
    c = 0  # cand wrong, base correct
    for row in rows:
        if subset_filter is not None and not subset_filter(row):
            continue
        exp = bool(row["expected_blocking"])
        cand_ok = bool(row[cand_key]) == exp
        base_ok = bool(row[base_key]) == exp
        if cand_ok and not base_ok:
            b += 1
        elif base_ok and not cand_ok:
            c += 1
    return mcnemar_exact(b, c)


def _paired_mcnemar_grounded(
    rows: list[dict[str, Any]],
    cand_grounded_key: str,
    base_grounded_key: str,
) -> dict[str, Any]:
    b = 0
    c = 0
    for row in rows:
        if not row["expected_blocking"]:
            continue
        cand_ok = bool(row[cand_grounded_key])
        base_ok = bool(row[base_grounded_key])
        if cand_ok and not base_ok:
            b += 1
        elif base_ok and not cand_ok:
            c += 1
    return mcnemar_exact(b, c)


async def _run_real_llm_ablations(
    cases: list[dict[str, Any]],
    llm: LLMClient,
    *,
    concurrency: int = 3,
    token_budget: int = 2400,
    max_readback_turns: int = 3,
    pass_k: int = 3,
    checkpoint_path: Path | None = None,
) -> dict[str, Any]:
    """Run TRUE production CodeReviewPipeline ablations (E0, E1, E2, E3) + Pass^k stability."""
    sem = asyncio.Semaphore(max(1, concurrency))
    checkpoint_lock = asyncio.Lock()
    repairer = PartialFieldRepairer(llm=llm)
    completed_cases = 0
    total_cases = len(cases)

    cached_by_id: dict[str, dict[str, Any]] = {}
    if checkpoint_path and checkpoint_path.exists():
        for line in checkpoint_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
                if isinstance(rec, dict) and rec.get("case_id") and rec.get("api_ok", False):
                    cached_by_id[str(rec["case_id"])] = rec
            except ValueError:
                continue

    async def eval_single_case(case: dict[str, Any]) -> dict[str, Any]:
        nonlocal completed_cases
        cid = str(case["id"])
        if cid in cached_by_id:
            completed_cases += 1
            row = cached_by_id[cid]
            print(f"[{completed_cases}/{total_cases}] {cid} (resumed from checkpoint)", flush=True)
            return row

        pr_payload = case["pr_payload"]
        ci_run = case.get("ci_run")
        expected = bool(case["expected_blocking"])

        # Each arm runs an independent production CodeReviewPipeline instance!
        p_e0 = CodeReviewPipeline(llm=llm)
        p_e1 = CodeReviewPipeline(llm=llm)
        p_e3 = CodeReviewPipeline(llm=llm)

        r_e0, r_e1, r_e3 = await asyncio.gather(
            p_e0.run(
                pr_payload=pr_payload,
                ci_run=ci_run,
                evidence_mode="head_trunc",
                token_budget=token_budget,
                enable_reviewer_audit=False,
                enable_partial_repair=True,
                use_llm=True,
                llm_semaphore=sem,
            ),
            p_e1.run(
                pr_payload=pr_payload,
                ci_run=ci_run,
                evidence_mode="budget_full_trunc",
                token_budget=token_budget,
                enable_reviewer_audit=False,
                enable_partial_repair=True,
                use_llm=True,
                llm_semaphore=sem,
            ),
            p_e3.run(
                pr_payload=pr_payload,
                ci_run=ci_run,
                evidence_mode="offload_llm_readback",
                token_budget=token_budget,
                max_readback_turns=max_readback_turns,
                enable_reviewer_audit=True,
                enable_partial_repair=True,
                use_llm=True,
                llm_semaphore=sem,
            ),
        )

        # Build E2 (offload_llm_readback WITHOUT Reviewer) from the EXACT same pre-reviewer candidate pool
        # using deterministic label-free repair so E2 vs E3 is a zero-variance paired ablation.
        allowed_files = {str(f.get("filename")) for f in (pr_payload.get("files") or []) if f.get("filename")}
        has_failed_ci = bool(ci_run and str(ci_run.get("conclusion") or "").lower() == "failure")
        neutral_fb = p_e3._build_neutral_fallback(
            pr_payload=pr_payload,
            allowed_files=allowed_files,
            has_failed_ci=has_failed_ci,
        )
        e2_raw = r_e3.pre_reviewer_report or {}
        e2_repaired = await repairer.validate_and_repair_pr_review(
            e2_raw,
            neutral_fb,
            allowed_files=allowed_files,
            has_failed_ci=has_failed_ci,
            allow_llm_repair=False,
        )
        e2_report = e2_repaired.data

        # Extra Pass^k stability repeats on the 20 stratified hard cases (E3 production system)
        pass_k_preds: list[bool] = [_is_blocking_report(r_e3.pr_report)]
        pass_k_grounded: list[bool] = [_is_grounded_positive(r_e3.pr_report, case)]
        pass_k_meta_calls = 0
        pass_k_meta_failed = 0
        pass_k_prompt_tokens = 0
        pass_k_completion_tokens = 0
        if case.get("hard_stability_case") and pass_k > 1:
            extra_pipelines = [CodeReviewPipeline(llm=llm) for _ in range(pass_k - 1)]
            extra_results = await asyncio.gather(
                *(
                    ep.run(
                        pr_payload=pr_payload,
                        ci_run=ci_run,
                        evidence_mode="offload_llm_readback",
                        token_budget=token_budget,
                        max_readback_turns=max_readback_turns,
                        enable_reviewer_audit=True,
                        enable_partial_repair=True,
                        use_llm=True,
                        llm_semaphore=sem,
                    )
                    for ep in extra_pipelines
                )
            )
            for er in extra_results:
                pass_k_preds.append(_is_blocking_report(er.pr_report))
                pass_k_grounded.append(_is_grounded_positive(er.pr_report, case))
                em = er.llm_meta or {}
                pass_k_meta_calls += int(em.get("calls") or 0)
                pass_k_meta_failed += int(em.get("failed_calls") or 0)
                pass_k_prompt_tokens += int(em.get("prompt_tokens") or 0)
                pass_k_completion_tokens += int(em.get("completion_tokens") or 0)

        api_ok = bool(
            r_e0.llm_meta.get("api_ok")
            and r_e1.llm_meta.get("api_ok")
            and r_e3.llm_meta.get("api_ok")
            and pass_k_meta_failed == 0
        )

        # Unbiased repair stats on real production outputs (E0, E1, E3)
        def _repair_entry(res_obj: Any, arm_name: str) -> dict[str, Any]:
            pre_rep = res_obj.pre_repair_report or {}
            rt = res_obj.repair_trace or {}
            raw_keys = max(1, len([k for k in pre_rep.keys() if k in PRReviewOutput.model_fields]))
            return {
                "arm": arm_name,
                "initial_valid": bool(rt.get("initial_valid", True)),
                "final_valid": bool(rt.get("final_valid", True)),
                "repair_mode": str(rt.get("repair_mode") or "none"),
                "repaired_fields": list(rt.get("repaired_fields") or []),
                "preserved_fields_count": len(rt.get("preserved_fields") or []),
                "raw_key_count": raw_keys,
                "pred_before_repair": _is_blocking_report(pre_rep),
                "pred_after_repair": _is_blocking_report(res_obj.pr_report),
                "violations_before_count": len(rt.get("violations_before") or []),
            }

        e3_repair = _repair_entry(r_e3, "E3_with_llm_reviewer")
        all_arm_repairs = [
            _repair_entry(r_e0, "E0_head_trunc"),
            _repair_entry(r_e1, "E1_budget_full_trunc"),
            e3_repair,
        ]

        # Estimate E2 prompt tokens cleanly (E3 minus reviewer & repair calls)
        e3_prompt_tokens = int(r_e3.llm_meta.get("prompt_tokens") or 0)
        e3_completion_tokens = int(r_e3.llm_meta.get("completion_tokens") or 0)
        e3_calls = int(r_e3.llm_meta.get("calls") or 0)
        e3_rev_calls = int(r_e3.llm_meta.get("reviewer_calls") or 0)
        e3_rep_calls = int(r_e3.llm_meta.get("repair_calls") or 0)
        raw_total_tokens = int(r_e3.offload_stats.get("raw_diff_tokens") or 0) + int(
            r_e3.offload_stats.get("raw_ci_tokens") or 0
        )

        e2_anchored = any(
            _has_line_anchor(str(item.get("evidence") or ""))
            for item in (e2_report.get("review_findings") or [])
            if isinstance(item, dict) and str(item.get("severity") or "").upper() in {"P1", "P2"}
        )
        e3_anchored = any(
            _has_line_anchor(str(item.get("evidence") or ""))
            for item in (r_e3.pr_report.get("review_findings") or [])
            if isinstance(item, dict) and str(item.get("severity") or "").upper() in {"P1", "P2"}
        )

        row = {
            "case_id": cid,
            "category": str(case["category"]),
            "expected_blocking": expected,
            "is_deep": bool(case.get("is_deep", False)),
            "hard_stability_case": bool(case.get("hard_stability_case", False)),
            "api_ok": api_ok,
            "raw_total_tokens": raw_total_tokens,
            "e0_pred": _is_blocking_report(r_e0.pr_report),
            "e0_grounded": _is_grounded_positive(r_e0.pr_report, case),
            "e0_rec": r_e0.pr_report.get("merge_recommendation"),
            "e0_usage": {
                "calls": int(r_e0.llm_meta.get("calls") or 0),
                "failed_calls": int(r_e0.llm_meta.get("failed_calls") or 0),
                "prompt_tokens": int(r_e0.llm_meta.get("prompt_tokens") or 0),
                "completion_tokens": int(r_e0.llm_meta.get("completion_tokens") or 0),
                "evidence_tokens_fed": int(r_e0.llm_meta.get("evidence_tokens_fed") or 0),
            },
            "e1_pred": _is_blocking_report(r_e1.pr_report),
            "e1_grounded": _is_grounded_positive(r_e1.pr_report, case),
            "e1_rec": r_e1.pr_report.get("merge_recommendation"),
            "e1_usage": {
                "calls": int(r_e1.llm_meta.get("calls") or 0),
                "failed_calls": int(r_e1.llm_meta.get("failed_calls") or 0),
                "prompt_tokens": int(r_e1.llm_meta.get("prompt_tokens") or 0),
                "completion_tokens": int(r_e1.llm_meta.get("completion_tokens") or 0),
                "evidence_tokens_fed": int(r_e1.llm_meta.get("evidence_tokens_fed") or 0),
            },
            "e2_pred": _is_blocking_report(e2_report),
            "e2_grounded": _is_grounded_positive(e2_report, case),
            "e2_rec": e2_report.get("merge_recommendation"),
            "e2_anchored": e2_anchored,
            "e3_pred": _is_blocking_report(r_e3.pr_report),
            "e3_grounded": _is_grounded_positive(r_e3.pr_report, case),
            "e3_rec": r_e3.pr_report.get("merge_recommendation"),
            "e3_anchored": e3_anchored,
            "e3_reviewer_audit": {
                "dropped_ungrounded_findings": int(r_e3.reviewer_audit.get("dropped_ungrounded_findings") or 0),
                "targeted_readbacks": int(r_e3.reviewer_audit.get("targeted_readbacks") or 0),
                "skipped_reason": r_e3.reviewer_audit.get("skipped_reason"),
                "read_events_total": len(r_e3.read_events),
                "readback_turns": int(r_e3.llm_meta.get("readback_turns") or 0),
            },
            "e3_usage": {
                "calls": e3_calls,
                "failed_calls": int(r_e3.llm_meta.get("failed_calls") or 0),
                "reviewer_calls": e3_rev_calls,
                "repair_calls": e3_rep_calls,
                "prompt_tokens": e3_prompt_tokens,
                "completion_tokens": e3_completion_tokens,
                "evidence_tokens_fed": int(r_e3.llm_meta.get("evidence_tokens_fed") or 0),
            },
            "repair_e3": e3_repair,
            "repair_all_arms": all_arm_repairs,
            "pass_k": {
                "enabled": bool(case.get("hard_stability_case") and pass_k > 1),
                "k": len(pass_k_preds),
                "preds": pass_k_preds,
                "grounded": pass_k_grounded,
                "extra_calls": pass_k_meta_calls,
                "extra_failed_calls": pass_k_meta_failed,
                "extra_prompt_tokens": pass_k_prompt_tokens,
                "extra_completion_tokens": pass_k_completion_tokens,
            },
        }

        if checkpoint_path and api_ok:
            async with checkpoint_lock:
                checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
                with checkpoint_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")

        completed_cases += 1
        print(
            f"[{completed_cases}/{total_cases}] {cid} | ok={api_ok} exp={expected} "
            f"E0={row['e0_pred']} E1={row['e1_pred']} E2={row['e2_pred']}(g={row['e2_grounded']}) "
            f"E3={row['e3_pred']}(g={row['e3_grounded']}) "
            f"reads={row['e3_reviewer_audit']['read_events_total']} "
            f"rev_drop={row['e3_reviewer_audit']['dropped_ungrounded_findings']} "
            f"rep={e3_repair['initial_valid']}->{e3_repair['final_valid']}",
            flush=True,
        )
        return row

    case_sem = asyncio.Semaphore(max(1, concurrency))

    async def run_indexed(idx: int, case: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        async with case_sem:
            return idx, await eval_single_case(case)

    indexed = await asyncio.gather(*(run_indexed(i, c) for i, c in enumerate(cases)))
    per_case: list[dict[str, Any]] = [row for _, row in sorted(indexed, key=lambda pair: pair[0])]

    # Compute metrics across all 4 arms
    m_e0 = _compute_metrics(per_case, "e0_pred", "e0_grounded")
    m_e1 = _compute_metrics(per_case, "e1_pred", "e1_grounded")
    m_e2 = _compute_metrics(per_case, "e2_pred", "e2_grounded")
    m_e3 = _compute_metrics(per_case, "e3_pred", "e3_grounded")

    # Deep-only recall breakdown (for honest visibility analysis)
    deep_rows = [r for r in per_case if r.get("is_deep")]
    deep_recall = {
        "deep_blocking_total": len(deep_rows),
        "E0_head_trunc_recall": round(sum(1 for r in deep_rows if r["e0_pred"]) / max(1, len(deep_rows)), 4),
        "E1_budget_full_trunc_recall": round(sum(1 for r in deep_rows if r["e1_pred"]) / max(1, len(deep_rows)), 4),
        "E2_offload_llm_readback_recall": round(sum(1 for r in deep_rows if r["e2_pred"]) / max(1, len(deep_rows)), 4),
        "E2_offload_grounded_recall": round(sum(1 for r in deep_rows if r["e2_grounded"]) / max(1, len(deep_rows)), 4),
        "E3_with_llm_reviewer_recall": round(sum(1 for r in deep_rows if r["e3_pred"]) / max(1, len(deep_rows)), 4),
        "E3_with_llm_reviewer_grounded_recall": round(sum(1 for r in deep_rows if r["e3_grounded"]) / max(1, len(deep_rows)), 4),
    }

    # Paired exact McNemar statistical tests
    stat_tests = {
        "E2_vs_E0_overall_accuracy": _paired_mcnemar(per_case, "e2_pred", "e0_pred"),
        "E2_vs_E0_blocking_recall": _paired_mcnemar(per_case, "e2_pred", "e0_pred", subset_filter=lambda r: r["expected_blocking"]),
        "E2_vs_E0_grounded_recall": _paired_mcnemar_grounded(per_case, "e2_grounded", "e0_grounded"),
        "E2_vs_E1_overall_accuracy": _paired_mcnemar(per_case, "e2_pred", "e1_pred"),
        "E2_vs_E1_blocking_recall": _paired_mcnemar(per_case, "e2_pred", "e1_pred", subset_filter=lambda r: r["expected_blocking"]),
        "E2_vs_E1_grounded_recall": _paired_mcnemar_grounded(per_case, "e2_grounded", "e1_grounded"),
        "E3_vs_E1_overall_accuracy": _paired_mcnemar(per_case, "e3_pred", "e1_pred"),
        "E3_vs_E1_blocking_recall": _paired_mcnemar(per_case, "e3_pred", "e1_pred", subset_filter=lambda r: r["expected_blocking"]),
        "E3_vs_E2_overall_accuracy": _paired_mcnemar(per_case, "e3_pred", "e2_pred"),
        "E3_vs_E2_clean_fpr": _paired_mcnemar(per_case, "e3_pred", "e2_pred", subset_filter=lambda r: not r["expected_blocking"]),
    }

    # Aggregate token usage honestly per arm
    def _agg_arm_usage(key: str) -> dict[str, Any]:
        calls = sum(int(r[key]["calls"]) for r in per_case)
        failed = sum(int(r[key]["failed_calls"]) for r in per_case)
        pt = sum(int(r[key]["prompt_tokens"]) for r in per_case)
        ct = sum(int(r[key]["completion_tokens"]) for r in per_case)
        ev_tok = sum(int(r[key]["evidence_tokens_fed"]) for r in per_case)
        n = max(1, len(per_case))
        return {
            "total_calls": calls,
            "failed_calls": failed,
            "total_prompt_tokens": pt,
            "total_completion_tokens": ct,
            "avg_prompt_tokens_per_case": round(pt / n, 1),
            "avg_completion_tokens_per_case": round(ct / n, 1),
            "avg_evidence_tokens_fed_per_case": round(ev_tok / n, 1),
        }

    u_e0 = _agg_arm_usage("e0_usage")
    u_e1 = _agg_arm_usage("e1_usage")
    u_e3 = _agg_arm_usage("e3_usage")
    avg_raw_tokens = round(sum(int(r.get("raw_total_tokens") or 0) for r in per_case) / max(1, len(per_case)), 1)
    evidence_compression_ratio = round(
        1.0 - (u_e3["avg_evidence_tokens_fed_per_case"] / max(1.0, avg_raw_tokens)), 4
    )

    pk_calls = sum(int(r["pass_k"]["extra_calls"]) for r in per_case)
    pk_failed = sum(int(r["pass_k"]["extra_failed_calls"]) for r in per_case)
    pk_pt = sum(int(r["pass_k"]["extra_prompt_tokens"]) for r in per_case)
    pk_ct = sum(int(r["pass_k"]["extra_completion_tokens"]) for r in per_case)

    total_calls = u_e0["total_calls"] + u_e1["total_calls"] + u_e3["total_calls"] + pk_calls
    failed_calls = u_e0["failed_calls"] + u_e1["failed_calls"] + u_e3["failed_calls"] + pk_failed
    total_prompt_tokens = u_e0["total_prompt_tokens"] + u_e1["total_prompt_tokens"] + u_e3["total_prompt_tokens"] + pk_pt
    total_completion_tokens = (
        u_e0["total_completion_tokens"] + u_e1["total_completion_tokens"] + u_e3["total_completion_tokens"] + pk_ct
    )

    # Unbiased repair stats (on E3 AND pooled across all 3 real production arms)
    def _summarize_repairs(entries: list[tuple[dict[str, Any], bool]]) -> dict[str, Any]:
        n = max(1, len(entries))
        init_ok = sum(1 for e, _ in entries if e["initial_valid"])
        final_ok = sum(1 for e, _ in entries if e["final_valid"])
        llm_rep = sum(1 for e, _ in entries if e["repair_mode"] == "llm_partial_repair")
        det_rep = sum(1 for e, _ in entries if e["repair_mode"] == "deterministic_partial_repair")
        fb_rep = sum(1 for e, _ in entries if e["repair_mode"] == "fallback")
        repaired_only = [e for e, _ in entries if not e["initial_valid"]]
        avg_preserved = (
            round(
                sum(min(1.0, e["preserved_fields_count"] / max(1, e["raw_key_count"])) for e in repaired_only)
                / len(repaired_only),
                4,
            )
            if repaired_only
            else 1.0
        )
        acc_before = sum(1 for e, exp in entries if e["pred_before_repair"] == exp)
        acc_after = sum(1 for e, exp in entries if e["pred_after_repair"] == exp)
        return {
            "total_reports": len(entries),
            "baseline_compliance_rate": round(init_ok / n, 4),
            "baseline_compliance_ci95": wilson_ci(init_ok, len(entries)),
            "repaired_compliance_rate": round(final_ok / n, 4),
            "repaired_compliance_ci95": wilson_ci(final_ok, len(entries)),
            "compliance_gain": round((final_ok - init_ok) / n, 4),
            "llm_partial_repaired_cases": llm_rep,
            "deterministic_partial_repaired_cases": det_rep,
            "fallback_cases": fb_rep,
            "avg_preserved_field_ratio": avg_preserved,
            "accuracy_before_repair": round(acc_before / n, 4),
            "accuracy_after_repair": round(acc_after / n, 4),
            "accuracy_delta_after_repair": round((acc_after - acc_before) / n, 4),
        }

    repair_e3_summary = _summarize_repairs([(r["repair_e3"], bool(r["expected_blocking"])) for r in per_case])
    repair_pooled_summary = _summarize_repairs(
        [(rep, bool(r["expected_blocking"])) for r in per_case for rep in r["repair_all_arms"]]
    )

    # Pass^k stability summary on stratified hard subset
    hard_rows = [r for r in per_case if r["pass_k"]["enabled"]]
    if hard_rows:
        k_val = int(hard_rows[0]["pass_k"]["k"])
        per_run_acc = [
            sum(1 for r in hard_rows if r["pass_k"]["preds"][j] == r["expected_blocking"]) / len(hard_rows)
            for j in range(k_val)
        ]
        pass_all_k = sum(
            1 for r in hard_rows if all(p == r["expected_blocking"] for p in r["pass_k"]["preds"])
        )
        consistent_all_k = sum(1 for r in hard_rows if len(set(r["pass_k"]["preds"])) == 1)
        pass_k_summary = {
            "hard_cases_count": len(hard_rows),
            "k": k_val,
            "pass_at_1_mean_accuracy": round(sum(per_run_acc) / len(per_run_acc), 4),
            "per_run_accuracies": [round(a, 4) for a in per_run_acc],
            "pass_power_k_rate": round(pass_all_k / len(hard_rows), 4),
            "pass_power_k_ci95": wilson_ci(pass_all_k, len(hard_rows)),
            "verdict_consistency_rate": round(consistent_all_k / len(hard_rows), 4),
        }
    else:
        pass_k_summary = {"hard_cases_count": 0, "k": 1}

    # Anchor fidelity on E2 and E3 positive TPs
    pos_e3_tps = [r for r in per_case if r["expected_blocking"] and r["e3_pred"]]
    anchor_fidelity = (
        round(sum(1 for r in pos_e3_tps if r["e3_anchored"]) / len(pos_e3_tps), 4)
        if pos_e3_tps
        else 0.0
    )

    # Category breakdown
    category_breakdown: dict[str, dict[str, Any]] = {}
    for row in per_case:
        cat = str(row["category"])
        b = category_breakdown.setdefault(
            cat,
            {
                "total": 0,
                "expected_blocking": 0,
                "e0_correct": 0,
                "e1_correct": 0,
                "e2_correct": 0,
                "e2_grounded": 0,
                "e3_correct": 0,
                "e3_grounded": 0,
            },
        )
        b["total"] += 1
        exp = bool(row["expected_blocking"])
        if exp:
            b["expected_blocking"] += 1
        if row["e0_pred"] == exp:
            b["e0_correct"] += 1
        if row["e1_pred"] == exp:
            b["e1_correct"] += 1
        if row["e2_pred"] == exp:
            b["e2_correct"] += 1
        if row["e2_grounded"]:
            b["e2_grounded"] += 1
        if row["e3_pred"] == exp:
            b["e3_correct"] += 1
        if row["e3_grounded"]:
            b["e3_grounded"] += 1

    return {
        "llm_meta": {
            "model": llm.model,
            "base_url": llm.base_url,
            "reasoning_effort": llm.reasoning_effort,
            "concurrency": concurrency,
            "token_budget": token_budget,
            "max_readback_turns": max_readback_turns,
            "pass_k": pass_k,
            "total_llm_calls": total_calls,
            "failed_llm_calls": failed_calls,
            "total_prompt_tokens": total_prompt_tokens,
            "total_completion_tokens": total_completion_tokens,
            "avg_raw_pr_tokens": avg_raw_tokens,
            "evidence_readback_compression_vs_raw": evidence_compression_ratio,
            "per_arm_usage": {
                "E0_head_trunc": u_e0,
                "E1_budget_full_trunc": u_e1,
                "E3_with_llm_reviewer": u_e3,
            },
        },
        "arms": {
            "E0_head_trunc": m_e0.as_dict(),
            "E1_budget_full_trunc": m_e1.as_dict(),
            "E2_offload_llm_readback": m_e2.as_dict(),
            "E3_with_llm_reviewer": m_e3.as_dict(),
        },
        "deep_defect_recall": deep_recall,
        "statistical_tests": stat_tests,
        "pass_k_stability": pass_k_summary,
        "category_breakdown": category_breakdown,
        # Backward-compatible ablation summary keys
        "ablations": {
            "1_offload_readback_vs_truncation": {
                "baseline_head_truncated": m_e0.as_dict(),
                "baseline_truncated": m_e1.as_dict(),
                "candidate_offload_readback": m_e2.as_dict(),
                "f1_delta_vs_head": round(m_e2.f1 - m_e0.f1, 4),
                "f1_delta": round(m_e2.f1 - m_e1.f1, 4),
                "recall_delta_vs_head": round(m_e2.recall - m_e0.recall, 4),
                "recall_delta": round(m_e2.recall - m_e1.recall, 4),
                "grounded_recall_delta_vs_budget_full": round(m_e2.grounded_recall - m_e1.grounded_recall, 4),
                "anchor_fidelity": anchor_fidelity,
                "mcnemar_vs_budget_full": stat_tests["E2_vs_E1_overall_accuracy"],
                "mcnemar_vs_head": stat_tests["E2_vs_E0_overall_accuracy"],
            },
            "2_reviewer_audit_vs_direct_output": {
                "baseline_no_reviewer": m_e2.as_dict(),
                "candidate_with_reviewer": m_e3.as_dict(),
                "candidate_full_system": m_e3.as_dict(),
                "fpr_reduction_on_same_pool": round(m_e2.false_positive_rate - m_e3.false_positive_rate, 4),
                "precision_gain_on_same_pool": round(m_e3.precision - m_e2.precision, 4),
                "f1_gain_on_same_pool": round(m_e3.f1 - m_e2.f1, 4),
                "mcnemar_overall": stat_tests["E3_vs_E2_overall_accuracy"],
                "mcnemar_clean_fpr": stat_tests["E3_vs_E2_clean_fpr"],
            },
            "3_partial_repair_vs_raw_output": {
                "total_cases": repair_e3_summary["total_reports"],
                **repair_e3_summary,
                "pooled_all_arms": repair_pooled_summary,
            },
        },
        "case_details": {"per_case_llm": per_case},
    }


async def _evaluate_pipeline_config_offline(
    cases: list[dict[str, Any]],
    *,
    enable_offload_readback: bool,
    enable_reviewer_audit: bool,
    enable_partial_repair: bool,
) -> tuple[BinaryMetrics, list[dict[str, Any]]]:
    tp = fp = fn = tn = gtp = 0
    details: list[dict[str, Any]] = []
    for case in cases:
        pipeline = CodeReviewPipeline(llm=LLMClient(api_key=""))
        res = await pipeline.run(
            pr_payload=case["pr_payload"],
            ci_run=case.get("ci_run"),
            enable_offload_readback=enable_offload_readback,
            enable_reviewer_audit=enable_reviewer_audit,
            enable_partial_repair=enable_partial_repair,
            use_llm=False,
        )
        report = res.pr_report
        predicted_blocking = _is_blocking_report(report)
        expected_blocking = bool(case["expected_blocking"])
        grounded = _is_grounded_positive(report, case)

        if expected_blocking and predicted_blocking:
            tp += 1
            if grounded:
                gtp += 1
        elif not expected_blocking and predicted_blocking:
            fp += 1
        elif expected_blocking and not predicted_blocking:
            fn += 1
        else:
            tn += 1

        findings = report.get("review_findings") or []
        anchored = any(":" in str(item.get("evidence") or "") for item in findings if item.get("severity") in {"P1", "P2"})
        details.append(
            {
                "case_id": case["id"],
                "category": case["category"],
                "expected_blocking": expected_blocking,
                "predicted_blocking": predicted_blocking,
                "grounded": grounded,
                "merge_recommendation": report.get("merge_recommendation"),
                "blocking_count": len(report.get("blocking_issues") or []),
                "read_events": len(res.read_events),
                "dropped_ungrounded": res.reviewer_audit.get("dropped_ungrounded_findings", 0),
                "has_line_anchor": anchored,
            }
        )
    return BinaryMetrics(tp=tp, fp=fp, fn=fn, tn=tn, grounded_tp=gtp), details


async def _evaluate_repair_ablation_offline() -> dict[str, Any]:
    repairer = PartialFieldRepairer(llm=None)
    baseline_pass = 0
    repaired_pass = 0
    preserved_ratios: list[float] = []
    case_logs: list[dict[str, Any]] = []

    for item in SYNTHETIC_MALFORMED_OUTPUTS:
        raw = item["raw"]
        allowed = item["allowed_files"]
        has_failed_ci = item["has_failed_ci"]
        before_violations = [
            *validate_schema_fields(PRReviewOutput, raw),
            *check_pr_review_business_rules(raw, allowed_files=allowed, has_failed_ci=has_failed_ci),
        ]
        if not before_violations:
            baseline_pass += 1

        fallback = PRReviewOutput(
            summary=f"Fallback summary for {item['case']}",
            merge_recommendation="暂缓" if has_failed_ci else "建议合入",
            review_findings=[],
            blocking_issues=["需修复阻断项"] if has_failed_ci else [],
            files_need_attention=sorted(allowed),
            confidence=0.7,
        ).model_dump()

        res = await repairer.validate_and_repair_pr_review(
            raw,
            fallback,
            allowed_files=allowed,
            has_failed_ci=has_failed_ci,
            allow_llm_repair=False,
        )
        if res.final_valid:
            repaired_pass += 1
        if not res.initial_valid:
            total_keys = max(1, len(raw.keys()))
            preserved_ratios.append(min(1.0, len(res.preserved_fields) / total_keys))
        case_logs.append(
            {
                "case": item["case"],
                "initial_valid": res.initial_valid,
                "final_valid": res.final_valid,
                "repaired_fields": res.repaired_fields,
                "preserved_fields_count": len(res.preserved_fields),
                "repair_mode": res.repair_mode,
            }
        )

    total = len(SYNTHETIC_MALFORMED_OUTPUTS)
    return {
        "total_cases": total,
        "baseline_compliance_rate": round(baseline_pass / total, 4),
        "repaired_compliance_rate": round(repaired_pass / total, 4),
        "compliance_gain": round((repaired_pass - baseline_pass) / total, 4),
        "avg_preserved_field_ratio": round(sum(preserved_ratios) / max(1, len(preserved_ratios)), 4),
        "cases": case_logs,
    }


def _select_stratified_cases(cases: list[dict[str, Any]], max_cases: int | None) -> list[dict[str, Any]]:
    if not max_cases or max_cases >= len(cases):
        return cases
    by_cat: dict[str, list[dict[str, Any]]] = {}
    for case in cases:
        by_cat.setdefault(str(case.get("category") or "other"), []).append(case)
    selected: list[dict[str, Any]] = []
    idx = 0
    while len(selected) < max_cases:
        added = False
        for bucket in by_cat.values():
            if idx < len(bucket) and len(selected) < max_cases:
                selected.append(bucket[idx])
                added = True
        if not added:
            break
        idx += 1
    return selected


async def run_code_review_ablation_suite(
    *,
    mode: str = "offline",
    benchmark_path: Path = DEFAULT_BENCHMARK_PATH,
    model: str | None = None,
    reasoning_effort: str | None = None,
    concurrency: int = 3,
    token_budget: int = 2400,
    max_readback_turns: int = 3,
    pass_k: int = 3,
    checkpoint_path: Path | None = None,
    max_cases: int | None = None,
) -> dict[str, Any]:
    """Run controlled production-pipeline ablation studies for DevAgent Code Review System."""
    use_llm = mode.strip().lower() == "llm"
    suite, sha256 = load_benchmark_suite(benchmark_path)
    cases = _select_stratified_cases(suite["cases"], max_cases)
    positive_count = sum(1 for c in cases if c.get("expected_blocking"))
    negative_count = len(cases) - positive_count

    if use_llm:
        llm = LLMClient(model=model, reasoning_effort=reasoning_effort)
        llm_res = await _run_real_llm_ablations(
            cases,
            llm,
            concurrency=concurrency,
            token_budget=token_budget,
            max_readback_turns=max_readback_turns,
            pass_k=pass_k,
            checkpoint_path=checkpoint_path,
        )
        return {
            "suite_id": suite["suite_id"],
            "suite_sha256": sha256,
            "mode": "llm_real",
            "executed_at": datetime.now(timezone.utc).isoformat(),
            "total_cases": len(cases),
            "positive_cases": positive_count,
            "negative_cases": negative_count,
            **llm_res,
        }

    m_truncated, details_truncated = await _evaluate_pipeline_config_offline(
        cases,
        enable_offload_readback=False,
        enable_reviewer_audit=True,
        enable_partial_repair=True,
    )
    m_offload, details_offload = await _evaluate_pipeline_config_offline(
        cases,
        enable_offload_readback=True,
        enable_reviewer_audit=True,
        enable_partial_repair=True,
    )
    m_no_reviewer, details_no_reviewer = await _evaluate_pipeline_config_offline(
        cases,
        enable_offload_readback=False,
        enable_reviewer_audit=False,
        enable_partial_repair=True,
    )
    repair_ablation = await _evaluate_repair_ablation_offline()

    return {
        "suite_id": suite["suite_id"],
        "suite_sha256": sha256,
        "mode": "offline_deterministic",
        "executed_at": datetime.now(timezone.utc).isoformat(),
        "total_cases": len(cases),
        "positive_cases": positive_count,
        "negative_cases": negative_count,
        "ablations": {
            "1_offload_readback_vs_truncation": {
                "baseline_truncated": m_truncated.as_dict(),
                "candidate_offload_readback": m_offload.as_dict(),
                "f1_delta": round(m_offload.f1 - m_truncated.f1, 4),
                "recall_delta": round(m_offload.recall - m_truncated.recall, 4),
            },
            "2_reviewer_audit_vs_direct_output": {
                "baseline_no_reviewer": m_no_reviewer.as_dict(),
                "candidate_with_reviewer": m_truncated.as_dict(),
                "candidate_full_system": m_offload.as_dict(),
                "fpr_reduction_on_same_pool": round(m_no_reviewer.false_positive_rate - m_truncated.false_positive_rate, 4),
                "precision_gain_on_same_pool": round(m_truncated.precision - m_no_reviewer.precision, 4),
            },
            "3_partial_repair_vs_raw_output": repair_ablation,
        },
        "case_details": {
            "full_system": details_offload,
            "truncated_baseline": details_truncated,
            "no_reviewer_baseline": details_no_reviewer,
        },
    }


def render_ablation_markdown(report: dict[str, Any]) -> str:
    ab1 = report["ablations"]["1_offload_readback_vs_truncation"]
    ab2 = report["ablations"]["2_reviewer_audit_vs_direct_output"]
    ab3 = report["ablations"]["3_partial_repair_vs_raw_output"]
    llm_meta = report.get("llm_meta")
    pos_n = report.get("positive_cases", 0)
    neg_n = report.get("negative_cases", 0)

    lines = [
        "# DevAgent 代码审查与合入风险评估 — 生产流水线消融评测报告",
        "",
        f"- **评测集**：`{report['suite_id']}`（SHA-256: `{report['suite_sha256'][:16]}...`）",
        f"- **运行模式**：`{report['mode']}`",
        f"- **样本数**：{report['total_cases']} 个多文件长 Diff / 深层 CI 基准 PR（{pos_n} 阻断 + {neg_n} 清洁负样本）",
        f"- **执行时间**：{report['executed_at']}",
    ]

    if llm_meta and report.get("arms"):
        arms = report["arms"]
        stats = report.get("statistical_tests") or {}
        deep = report.get("deep_defect_recall") or {}
        pk = report.get("pass_k_stability") or {}
        per_arm_u = llm_meta.get("per_arm_usage") or {}

        lines.extend(
            [
                f"- **模型配置**：`{llm_meta['model']}`（`reasoning_effort={llm_meta.get('reasoning_effort')}`，`token_budget={llm_meta.get('token_budget')}`，`max_readback_turns={llm_meta.get('max_readback_turns')}`，`base_url={llm_meta['base_url']}`）",
                f"- **真实 API 统计**：总调用 {llm_meta['total_llm_calls']} 次（失败 {llm_meta.get('failed_llm_calls', 0)} 次），总 Prompt Tokens={llm_meta['total_prompt_tokens']}，总 Completion Tokens={llm_meta['total_completion_tokens']}",
                f"- **原始 PR 平均大小 vs 按需回读证据预算**：原始平均 `{llm_meta.get('avg_raw_pr_tokens', 0):.0f}` tokens，按需回读平均 `{per_arm_u.get('E3_with_llm_reviewer', {}).get('avg_evidence_tokens_fed_per_case', 0):.0f}` tokens（相对全量原始 Diff/CI 证据压缩 `{llm_meta.get('evidence_readback_compression_vs_raw', 0):.1%}`）",
                "",
                "## 一、四臂渐进式消融总表（统一调用生产 `CodeReviewPipeline`，同款中性 Prompt，统一 2400 Token 证据预算）",
                "",
                "| 实验臂 | TP/FP/FN/TN | Accuracy (95% CI) | Precision | Recall (95% CI) | Grounded Recall | F1 | FPR (95% CI) | 平均端到端 Prompt Tokens |",
                "| :--- | :---: | :---: | ---: | :---: | ---: | ---: | :---: | ---: |",
            ]
        )

        arm_labels = [
            ("E0_head_trunc", "E0 头部等分截断 (2400 tok)", per_arm_u.get("E0_head_trunc", {}).get("avg_prompt_tokens_per_case", 0)),
            ("E1_budget_full_trunc", "E1 顺序全量截断 (2400 tok)", per_arm_u.get("E1_budget_full_trunc", {}).get("avg_prompt_tokens_per_case", 0)),
            ("E2_offload_llm_readback", "E2 无损卸载 + LLM 按需回读 (无 Reviewer)", "-"),
            ("E3_with_llm_reviewer", "**E3 完整生产流水线 (+ LLM Reviewer + 局部修复)**", per_arm_u.get("E3_with_llm_reviewer", {}).get("avg_prompt_tokens_per_case", 0)),
        ]
        for key, label, avg_pt in arm_labels:
            m = arms[key]
            acc_ci = m["accuracy_ci95"]
            rec_ci = m["recall_ci95"]
            fpr_ci = m["fpr_ci95"]
            pt_str = f"{avg_pt:.0f}" if isinstance(avg_pt, (int, float)) else str(avg_pt)
            lines.append(
                f"| {label} | {m['tp']}/{m['fp']}/{m['fn']}/{m['tn']} | "
                f"{m['accuracy']:.2%} [{acc_ci[0]:.1%}, {acc_ci[1]:.1%}] | "
                f"{m['precision']:.2%} | "
                f"{m['recall']:.2%} [{rec_ci[0]:.1%}, {rec_ci[1]:.1%}] | "
                f"{m['grounded_recall']:.2%} | {m['f1']:.2%} | "
                f"{m['false_positive_rate']:.2%} [{fpr_ci[0]:.1%}, {fpr_ci[1]:.1%}] | {pt_str} |"
            )

        lines.extend(
            [
                "",
                "## 二、配对精确 McNemar 显著性检验（双尾）",
                "",
                "| 对比组 | 改进样本 b | 回退样本 c | 精确 p-value | p < 0.05 |",
                "| :--- | ---: | ---: | ---: | :---: |",
            ]
        )
        for name, res in stats.items():
            sig = "YES" if res["significant_0_05"] else "NO"
            lines.append(
                f"| `{name}` | {res['improved_b']} | {res['regressed_c']} | `{res['p_value']:.6f}` | {sig} |"
            )

        if deep:
            lines.extend(
                [
                    "",
                    f"## 三、深层缺陷召回专项（{deep['deep_blocking_total']} 例位于 2400-Token 截断线之外）",
                    "",
                    f"- `E0_head_trunc` Recall: **{deep['E0_head_trunc_recall']:.2%}**",
                    f"- `E1_budget_full_trunc` Recall: **{deep['E1_budget_full_trunc_recall']:.2%}**",
                    f"- `E2_offload_llm_readback` Recall / Grounded Recall: **{deep['E2_offload_llm_readback_recall']:.2%}** / **{deep['E2_offload_grounded_recall']:.2%}**",
                    f"- `E3_with_llm_reviewer` Recall / Grounded Recall: **{deep['E3_with_llm_reviewer_recall']:.2%}** / **{deep['E3_with_llm_reviewer_grounded_recall']:.2%}**",
                ]
            )

        if pk and pk.get("hard_cases_count", 0) > 0:
            pk_ci = pk["pass_power_k_ci95"]
            lines.extend(
                [
                    "",
                    f"## 四、Pass^{pk['k']} 稳定性测试（{pk['hard_cases_count']} 例分层难题子集，E3 生产流水线）",
                    "",
                    f"- `Pass@1` 平均单次准确率：**{pk['pass_at_1_mean_accuracy']:.2%}**（各轮：{pk['per_run_accuracies']}）",
                    f"- `Pass^{pk['k']}` 连续 {pk['k']} 轮全对率：**{pk['pass_power_k_rate']:.2%}**（95% CI: `[{pk_ci[0]:.1%}, {pk_ci[1]:.1%}]`）",
                    f"- 结论一致性（{pk['k']} 轮判决完全一致）：**{pk['verdict_consistency_rate']:.2%}**",
                ]
            )

        pooled = ab3.get("pooled_all_arms") or {}
        lines.extend(
            [
                "",
                "## 五、无偏局部字段修复评估（同款完整生产 Prompt + 无标签泄露中性兜底）",
                "",
                "| 统计范围 | 样本数 | 修复前合规率 | 修复后合规率 | 合规提升 | 修复前准确率 -> 修复后准确率 | 已验证字段平均保留率 |",
                "| :--- | ---: | ---: | ---: | ---: | :---: | ---: |",
                f"| E3 完整流水线 | {ab3['total_reports']} | {ab3['baseline_compliance_rate']:.2%} | {ab3['repaired_compliance_rate']:.2%} | {ab3['compliance_gain']:+.2%} | {ab3['accuracy_before_repair']:.2%} -> {ab3['accuracy_after_repair']:.2%} | {ab3['avg_preserved_field_ratio']:.2%} |",
            ]
        )
        if pooled:
            lines.append(
                f"| 三臂汇总（E0+E1+E3） | {pooled['total_reports']} | {pooled['baseline_compliance_rate']:.2%} | {pooled['repaired_compliance_rate']:.2%} | {pooled['compliance_gain']:+.2%} | {pooled['accuracy_before_repair']:.2%} -> {pooled['accuracy_after_repair']:.2%} | {pooled['avg_preserved_field_ratio']:.2%} |"
            )

        breakdown = report.get("category_breakdown") or {}
        if breakdown:
            lines.extend(
                [
                    "",
                    "## 六、分场景准确度与定位明细",
                    "",
                    "| 场景类别 | 样本数 | E0 正确 | E1 正确 | E2 正确 (定位命中) | E3 正确 (定位命中) |",
                    "| :--- | ---: | ---: | ---: | :---: | :---: |",
                ]
            )
            for cat, st in breakdown.items():
                t = st["total"]
                lines.append(
                    f"| `{cat}` | {t} | {st['e0_correct']}/{t} | {st['e1_correct']}/{t} | "
                    f"{st['e2_correct']}/{t} ({st['e2_grounded']}) | {st['e3_correct']}/{t} ({st['e3_grounded']}) |"
                )
        lines.append("")
        return "\n".join(lines)

    # Offline deterministic summary format
    lines.extend(
        [
            "",
            "## 消融 1：无损原文卸载 + 锚点索引回读 vs 头部截断基线（Offline Deterministic）",
            "",
            "| 配置 | TP / FP / FN / TN | Precision | Recall | F1 | FPR |",
            "| :--- | :---: | ---: | ---: | ---: | ---: |",
            f"| V0 截断基线 | {ab1['baseline_truncated']['tp']}/{ab1['baseline_truncated']['fp']}/{ab1['baseline_truncated']['fn']}/{ab1['baseline_truncated']['tn']} | {ab1['baseline_truncated']['precision']:.2%} | {ab1['baseline_truncated']['recall']:.2%} | {ab1['baseline_truncated']['f1']:.2%} | {ab1['baseline_truncated']['false_positive_rate']:.2%} |",
            f"| **V1 无损卸载 + 锚点按需回读** | **{ab1['candidate_offload_readback']['tp']}/{ab1['candidate_offload_readback']['fp']}/{ab1['candidate_offload_readback']['fn']}/{ab1['candidate_offload_readback']['tn']}** | **{ab1['candidate_offload_readback']['precision']:.2%}** | **{ab1['candidate_offload_readback']['recall']:.2%}** | **{ab1['candidate_offload_readback']['f1']:.2%}** | **{ab1['candidate_offload_readback']['false_positive_rate']:.2%}** |",
            "",
            "## 消融 2：Reviewer 证据复核 vs 无复核直出（Offline Deterministic）",
            "",
            "| 配置 | TP / FP / FN / TN | Precision | Recall | F1 | FPR |",
            "| :--- | :---: | ---: | ---: | ---: | ---: |",
            f"| V0 无 Reviewer 复核 | {ab2['baseline_no_reviewer']['tp']}/{ab2['baseline_no_reviewer']['fp']}/{ab2['baseline_no_reviewer']['fn']}/{ab2['baseline_no_reviewer']['tn']} | {ab2['baseline_no_reviewer']['precision']:.2%} | {ab2['baseline_no_reviewer']['recall']:.2%} | {ab2['baseline_no_reviewer']['f1']:.2%} | {ab2['baseline_no_reviewer']['false_positive_rate']:.2%} |",
            f"| **V1 加入 Reviewer 复核** | **{ab2['candidate_with_reviewer']['tp']}/{ab2['candidate_with_reviewer']['fp']}/{ab2['candidate_with_reviewer']['fn']}/{ab2['candidate_with_reviewer']['tn']}** | **{ab2['candidate_with_reviewer']['precision']:.2%}** | **{ab2['candidate_with_reviewer']['recall']:.2%}** | **{ab2['candidate_with_reviewer']['f1']:.2%}** | **{ab2['candidate_with_reviewer']['false_positive_rate']:.2%}** |",
            "",
            "## 消融 3：局部字段修复确定性畸形集验证",
            "",
            f"- 合规率：**{ab3['baseline_compliance_rate']:.2%} -> {ab3['repaired_compliance_rate']:.2%}**（已验证字段平均保留率 **{ab3['avg_preserved_field_ratio']:.2%}**）",
            "",
        ]
    )
    return "\n".join(lines)
