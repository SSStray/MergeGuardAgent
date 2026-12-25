#!/usr/bin/env python3
"""Paired B2 (File-by-File Multi-Agent) + Conditional Independent Reviewer evaluation on cached SWRBench-100."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from hashlib import sha256
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT.parent / "docs/eval_reports"
CACHE_DIR = OUT / ".swrbench_cache/B2_R"


def digest(value) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()).hexdigest()


async def main():
    from app.services.agents.review_pipeline import (
        CodeReviewPipeline,
        _is_blocking_report_dict,
        _prepare_reviewer_audit,
    )
    from app.services.agents.review_strategy import load_skill
    from app.services.evals.swrbench_adapter import (
        JUDGE_PROMPT,
        atomic_write,
        blocking_findings,
        judge_defect_match,
        load_dataset,
    )
    from app.services.evidence_offload import EvidenceOffloadStore
    from app.services.llm.client import LLMClient, usage_tokens
    from app.services.structured_repair import PartialFieldRepairer
    from scripts.run_swrbench_eval import FULL_BUDGET, Session

    live_path = OUT / "devagent_swrbench_100_live.json"
    live = json.loads(live_path.read_text())
    data, fingerprint = load_dataset()
    cases_by_id = {c["id"]: c for c in data["cases"]}

    client = LLMClient(model="gpt-6-luna")
    judge = LLMClient(model="gpt-6.2-sol")
    if not client.api_key:
        raise RuntimeError("LLM_API_KEY required")

    skill = load_skill()
    store = EvidenceOffloadStore()
    limiter = asyncio.Semaphore(4)
    workers = asyncio.Semaphore(4)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)

    async def process_one(row):
        b2 = row["B2"]
        cid = b2["id"]
        case = cases_by_id[cid]
        diff_artifact = store.offload_pr_diff(case["pr_payload"])
        audit_plan = _prepare_reviewer_audit(
            "conditional",
            b2["report"],
            diff_artifact=diff_artifact,
            has_failed_ci=False,
            ci_uninspected=False,
            reviewer=None,
        )
        if not audit_plan["escalation_reasons"]:
            out = dict(b2)
            out["arm"] = "B2_R"
            out["escalated"] = False
            out["judge_calls"] = 0
            return cid, out

        cache_key = digest([cid, b2["primary_sha256"], skill.prefix, client.model, getattr(client, "reasoning_effort", None)])[:20]
        cpath = CACHE_DIR / f"{digest(cid)[:16]}.{cache_key}.json"
        if cpath.exists():
            return cid, json.loads(cpath.read_text())

        async with workers:
            t0 = time.perf_counter()
            pipeline = CodeReviewPipeline(llm=client, store=store)
            pr_meta = pipeline._build_pr_meta(case["pr_payload"], diff_artifact)
            full_view, full_tokens = pipeline._build_budget_full_trunc_view(diff_artifact, None, None, FULL_BUDGET)
            inspected_diff = []
            for fslice in full_view.get("files_diff") or []:
                if fslice.get("patch"):
                    lines_shown = len(str(fslice["patch"]).splitlines())
                    inspected_diff.append(
                        {
                            "filename": fslice["filename"],
                            "start_line": 1,
                            "end_line": lines_shown,
                            "anchor": f"{fslice['filename']}:1-{lines_shown}",
                            "content": fslice["patch"],
                        }
                    )
            read_events = []
            reviewed_report, audit_result, audit_meta = await pipeline._run_llm_reviewer_audit(
                pr_meta=pr_meta,
                candidate_report=b2["report"],
                system_prefix=skill.prefix,
                diff_artifact=diff_artifact,
                ci_run=None,
                ci_artifact=None,
                inspected_diff=inspected_diff,
                inspected_ci=[],
                inspected_repo=[],
                remaining_budget=max(0, FULL_BUDGET - full_tokens),
                llm_semaphore=limiter,
                read_events=read_events,
            )
            if audit_meta is not None and not audit_meta.get("ok"):
                raise RuntimeError(f"Reviewer call failed for {cid}: {audit_meta}")

            allowed_files = set(diff_artifact.diff_files.keys())
            neutral_fallback = pipeline._build_neutral_fallback(
                pr_payload=case["pr_payload"], allowed_files=allowed_files, has_failed_ci=False
            )
            repairer = PartialFieldRepairer(llm=client)
            async with limiter:
                repair_res = await repairer.validate_and_repair_pr_review(
                    reviewed_report,
                    neutral_fallback,
                    allowed_files=allowed_files,
                    has_failed_ci=False,
                    allow_llm_repair=True,
                    diff_artifact=diff_artifact,
                    ci_artifact=None,
                    inspected_diff_windows=inspected_diff,
                    inspected_ci_windows=[],
                    inspected_repo_windows=[],
                    require_read_window=False,
                )
            extra_metas = [m for m in (audit_meta, repair_res.llm_meta) if m is not None]
            extra_usage = [usage_tokens(m.get("usage") or m) for m in extra_metas]
            extra_ms = round((time.perf_counter() - t0) * 1000)

            final_report = repair_res.data
            pred = _is_blocking_report_dict(final_report)
            new_findings = blocking_findings(final_report)
            old_findings = blocking_findings(b2["report"])
            if not case["expected_blocking"] or not new_findings:
                verdict = {"matched": False, "matched_change_indices": [], "confidence": 1.0, "rationale": "Deterministic non-match."}
                j_calls = 0
            elif new_findings == old_findings:
                verdict = b2["judge"]
                j_calls = 0
            else:
                jsess = Session(judge, limiter)
                verdict = await judge_defect_match(jsess, case, final_report)
                j_calls = len(jsess.calls)

            b2_meta = dict(b2["llm_meta"])
            b2_meta["calls"] = b2_meta["calls"] + len(extra_metas)
            b2_meta["reviewer_calls"] = b2_meta.get("reviewer_calls", 0) + (1 if audit_meta else 0)
            b2_meta["repair_calls"] = b2_meta.get("repair_calls", 0) + (1 if repair_res.llm_meta else 0)
            for k in ("prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens", "prompt_cache_miss_tokens", "reasoning_tokens"):
                b2_meta[k] = b2_meta.get(k, 0) + sum(u[k] for u in extra_usage)

            out = {
                **b2,
                "arm": "B2_R",
                "escalated": True,
                "report": final_report,
                "predicted": pred,
                "judge": verdict,
                "judge_calls": j_calls,
                "llm_meta": b2_meta,
                "reviewer_audit": {**audit_plan, **audit_result},
                "repair_mode": repair_res.repair_mode,
                "ungrounded_findings": repair_res.grounding_stats["ungrounded_findings"],
                "latency_ms": b2["latency_ms"] + extra_ms,
                "grounding_stats": repair_res.grounding_stats,
            }
            atomic_write(cpath, json.dumps(out, ensure_ascii=False))
            print(
                f"  [B2_R] {cid} ({case['bucket']}, exp={'T' if case['expected_blocking'] else 'F'}) "
                f"B2={'T' if b2['predicted'] else 'F'}{'*' if b2['judge']['matched'] else ''} -> "
                f"B2_R={'T' if pred else 'F'}{'*' if verdict['matched'] else ''}",
                flush=True,
            )
            return cid, out

    # Run all 100
    pairs = await asyncio.gather(*(process_one(row) for row in live["results"]))
    b2r_by_id = dict(pairs)

    # Assemble augmented results including B2_R and deterministic size-routed H_SIZE (<4k -> B1, >=4k -> B2_R)
    aug_results = []
    for row in live["results"]:
        cid = row["B1"]["id"]
        b2r = b2r_by_id[cid]
        h_size = dict(row["B1"] if cases_by_id[cid]["diff_tokens"] < 4000 else b2r)
        h_size["arm"] = "H_SIZE"
        aug_results.append({**row, "B2_R": b2r, "H_SIZE": h_size})

    # Compute exact metrics & McNemar across all 6 arms
    from app.services.evals.code_review_benchmark import mcnemar_exact
    from math import comb

    arm_names = ("B1", "B2", "M1", "M2", "B2_R", "H_SIZE")

    def calc_metrics(subset, arm):
        rows = [r[arm] for r in subset]
        tp = sum(r["expected"] and r["predicted"] for r in rows)
        fp = sum((not r["expected"]) and r["predicted"] for r in rows)
        fn = sum(r["expected"] and (not r["predicted"]) for r in rows)
        tn = sum((not r["expected"]) and (not r["predicted"]) for r in rows)
        prec = tp / (tp + fp) if (tp + fp) else 0.0
        rec = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
        fpr = fp / (fp + tn) if (fp + tn) else 0.0

        d_tp = sum(r["expected"] and r["predicted"] and r["judge"]["matched"] for r in rows)
        d_fp = sum(r["predicted"] and not (r["expected"] and r["judge"]["matched"]) for r in rows)
        d_fn = sum(r["expected"] and not (r["predicted"] and r["judge"]["matched"]) for r in rows)
        d_prec = d_tp / (d_tp + d_fp) if (d_tp + d_fp) else 0.0
        d_rec = d_tp / (d_tp + d_fn) if (d_tp + d_fn) else 0.0
        d_f1 = 2 * d_prec * d_rec / (d_prec + d_rec) if (d_prec + d_rec) else 0.0

        # Grounding across final P1/P2 findings
        tot_p12 = sum(len(blocking_findings(r["report"])) for r in rows)
        ungrounded = sum(r["ungrounded_findings"] for r in rows)
        grounding = (tot_p12 - ungrounded) / tot_p12 if tot_p12 else None

        mean_prompt = sum(r["llm_meta"]["prompt_tokens"] for r in rows) / len(rows)
        mean_calls = sum(r["llm_meta"]["calls"] for r in rows) / len(rows)
        mean_ms = sum(r["latency_ms"] for r in rows) / len(rows)
        audits = sum(r["llm_meta"].get("reviewer_calls", 0) for r in rows)
        return {
            "n": len(rows), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
            "f1": f1, "precision": prec, "recall": rec, "fpr": fpr,
            "defect_f1": d_f1, "defect_precision": d_prec, "defect_recall": d_rec,
            "grounding": grounding, "mean_prompt": mean_prompt,
            "mean_calls": mean_calls, "mean_ms": mean_ms, "audits": audits,
        }

    def exact_mcnemar(subset, a, b, defect=False):
        a_only = b_only = 0
        for row in subset:
            ra, rb = row[a], row[b]
            if defect:
                ca = (ra["expected"] and ra["predicted"] and ra["judge"]["matched"]) or ((not ra["expected"]) and (not ra["predicted"]))
                cb = (rb["expected"] and rb["predicted"] and rb["judge"]["matched"]) or ((not rb["expected"]) and (not rb["predicted"]))
            else:
                ca = ra["predicted"] == ra["expected"]
                cb = rb["predicted"] == rb["expected"]
            if ca and not cb:
                a_only += 1
            elif cb and not ca:
                b_only += 1
        n = a_only + b_only
        p = 1.0 if n == 0 else min(1.0, 2 * sum(comb(n, i) for i in range(min(a_only, b_only) + 1)) / (2**n))
        return {"a_only": a_only, "b_only": b_only, "p": round(p, 6)}

    summary = {}
    lines = [
        "# DevAgent SWRBench-100 Paired B2 + Conditional Reviewer & Size-Routed Hybrid Evaluation (live)",
        "",
        "Paired on exact cached 100-PR SWRBench live outputs (`gpt-6-luna` review + `gpt-6.2-sol` semantic defect judge).",
        "- `B2_R`: Reuses exact cached `B2` (File-by-File Map-Reduce) outputs and runs production Conditional Independent Reviewer + localized repair ONLY on the 26 PRs meeting `_prepare_reviewer_audit('conditional')` triggers (20 blocking + 6 low-confidence).",
        "- `H_SIZE`: Deterministic input-size router (`raw_diff_tokens < 4000 -> B1 Full-Context`; `raw_diff_tokens >= 4000 -> B2_R`). Zero label leakage, zero extra calls.",
        "",
    ]
    for label, subset in [
        ("Overall (100 PRs)", aug_results),
        ("Short (34 PRs, <1.5k tok)", [r for r in aug_results if r["B1"]["bucket"] == "short"]),
        ("Medium (32 PRs, 1.5k-4k tok)", [r for r in aug_results if r["B1"]["bucket"] == "medium"]),
        ("Long (34 PRs, 4k-29k tok)", [r for r in aug_results if r["B1"]["bucket"] == "long"]),
    ]:
        sec = {arm: calc_metrics(subset, arm) for arm in arm_names}
        tests = {
            f"{a}_vs_{b}": {"pr": exact_mcnemar(subset, a, b, False), "defect": exact_mcnemar(subset, a, b, True)}
            for a, b in [("B2", "B2_R"), ("B1", "B2_R"), ("B1", "H_SIZE"), ("B2", "H_SIZE"), ("M2", "H_SIZE")]
        }
        summary[label] = {"metrics": sec, "mcnemar": tests}
        lines.extend([
            f"## {label}",
            "",
            "| Arm | PR F1 | Precision | Recall | FPR | Defect F1 | Defect Prec | Defect Rec | Grounding | Mean Prompt | Calls | ms | Audits |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ])
        for arm in arm_names:
            m = sec[arm]
            g = f"{m['grounding']:.4f}" if m["grounding"] is not None else "–"
            lines.append(
                f"| {arm} | {m['f1']:.4f} | {m['precision']:.4f} | {m['recall']:.4f} | {m['fpr']:.4f} | "
                f"{m['defect_f1']:.4f} | {m['defect_precision']:.4f} | {m['defect_recall']:.4f} | {g} | "
                f"{m['mean_prompt']:.1f} | {m['mean_calls']:.2f} | {m['mean_ms']:.1f} | {m['audits']} |"
            )
        lines.append("")
        lines.append("| Pair | PR discordances (L/R) | PR p | Defect discordances (L/R) | Defect p |")
        lines.append("|---|---|---:|---|---:|")
        for pair, t in tests.items():
            lines.append(
                f"| {pair} | {t['pr']['a_only']} / {t['pr']['b_only']} | {t['pr']['p']} | "
                f"{t['defect']['a_only']} / {t['defect']['b_only']} | {t['defect']['p']} |"
            )
        lines.append("")

    out_md = OUT / "devagent_swrbench_100_b2_reviewer_live.md"
    out_json = OUT / "devagent_swrbench_100_b2_reviewer_live.json"
    atomic_write(out_md, "\n".join(lines) + "\n")
    atomic_write(out_json, json.dumps({"summary": summary, "b2_r_escalated": sum(r["B2_R"]["escalated"] for r in aug_results)}, indent=2, ensure_ascii=False) + "\n")
    print(f"DONE -> {out_md}")


if __name__ == "__main__":
    asyncio.run(main())
