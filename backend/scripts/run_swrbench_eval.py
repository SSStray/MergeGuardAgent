#!/usr/bin/env python3
"""Run four paired PR reviews and a separate, reference-aware defect judge."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import sys
import time
from contextlib import ExitStack
from hashlib import sha256
from itertools import combinations, permutations
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT.parent / "docs/eval_reports"
ARMS = {
    "B1": "full_context_single",
    "B2": "file_map_reduce",
    "M1": "single_loop_offload",
    "M2": "offload_conditional_reviewer",
}
ALL_ARMS = {
    **ARMS,
    "MPA": "multi_perspective_agg",
}
FULL_BUDGET = 36000
TURNS = 4
ORDERS = tuple(permutations(("B1", "B2", "M1")))


def digest(value) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()).hexdigest()


def model_config(client) -> dict:
    return {
        "model": client.model,
        "effort": getattr(client, "reasoning_effort", None),
        "endpoint_sha256": digest(getattr(client, "base_url", None)),
    }


class OfflineJudge:
    model = "offline-no-match-stub"

    async def chat_json_with_meta(self, prompt, payload):
        return {
            "matched": False,
            "matched_change_indices": [],
            "confidence": 0.0,
            "rationale": "Offline stub. No semantic assessment.",
        }, {"ok": True}


class Session:
    """Replay only identical M1 turns so M2 reconstructs the same evidence and original usage."""

    def __init__(self, client, semaphore, *, record=False, replay=None):
        self.client = client
        self.api_key = getattr(client, "api_key", None)
        self.model = client.model
        self.semaphore = semaphore
        self.record = record
        self.replay = replay
        self.tape = []
        self.started = time.perf_counter()
        self.replay_delta_ms = 0
        self.replayed_calls = 0
        self.escalated = False
        self.calls = []

    async def chat_json_with_meta(self, prompt, payload, **kwargs):
        from app.services.llm.client import usage_tokens

        self.escalated |= "candidate_report" in payload
        if self.replay is not None and not self.escalated:
            entry = self.replay[self.replayed_calls]
            if entry["request"] != digest([prompt, payload]):
                raise ValueError("Paired primary request differs from recorded request")
            self.replayed_calls += 1
            # Replace the entire replay interval (including local readbacks) with
            # the original elapsed time to the last identical primary response.
            self.replay_delta_ms = entry["elapsed_ms"] - (time.perf_counter() - self.started) * 1000
            self.calls.append(entry["meta"])
            return entry["reply"], entry["meta"]

        async with self.semaphore:
            reply, meta = await self.client.chat_json_with_meta(prompt, payload, **kwargs)
        elapsed = (time.perf_counter() - self.started) * 1000
        # Never persist raw provider envelopes, HTTP errors or credentials.
        safe = {k: meta[k] for k in ("ok", "model", "attempts", "cache_reported", "status_code") if k in meta}
        safe["usage"] = usage_tokens(meta.get("usage") or meta)
        self.calls.append(safe)
        if self.record:
            self.tape.append(
                {"request": digest([prompt, payload]), "reply": reply, "meta": safe, "elapsed_ms": elapsed}
            )
        return reply, safe


class Experiment:
    def __init__(
        self,
        client,
        judge,
        *,
        dataset_sha256,
        concurrency=4,
        offload_budget=4000,
        paired=True,
        cache_dir=None,
        arms=None,
    ):
        from app.services.agents.review_strategy import load_skill
        from app.services.context_compression import prompt_cache_model_kwargs

        self.client, self.judge = client, judge
        self.limiter = asyncio.Semaphore(concurrency)
        self.workers = asyncio.Semaphore(concurrency)
        self.cache_dir = cache_dir
        self.offload_budget = offload_budget
        self.paired = paired
        selected = list(ARMS) if arms is None else list(arms)
        if not selected or any(a not in ALL_ARMS for a in selected):
            raise ValueError(f"Unsupported arms: {selected}")
        self.arms = {a: ALL_ARMS[a] for a in selected}
        services = ROOT / "app/services"
        code = [
            Path(__file__),
            services / "agents/review_pipeline.py",
            services / "agents/review_strategy.py",
            services / "structured_repair.py",
            services / "evidence_offload.py",
            services / "llm/client.py",
            ROOT / "app/schemas/analysis.py",
        ]
        self.config = {
            "dataset_sha256": dataset_sha256,
            "review": model_config(client),
            "judge": model_config(judge),
            "code_sha256": digest([sha256(p.read_bytes()).hexdigest() for p in code]),
            "skill_sha256": digest(load_skill().prefix),
            "cache_options_sha256": digest(prompt_cache_model_kwargs()),
            "offload_budget": offload_budget,
            "max_readback_turns": TURNS,
            "full_budget": FULL_BUDGET,
            "paired_m2": paired,
            "concurrency": concurrency,
        }

    async def checkpoint(self, arm, case_id, stage, key, compute):
        from app.services.evals.swrbench_adapter import atomic_write

        if self.cache_dir is None:
            return await compute()
        path = self.cache_dir / arm / f"{digest(case_id)[:16]}.{stage}.{digest(key)}.json"
        if path.exists():
            record = json.loads(path.read_text())
            if record["id"] != case_id or record["sha256"] != digest(record["data"]):
                raise ValueError(f"Corrupt checkpoint {path}")
            return record["data"]
        value = await compute()
        record = {"id": case_id, "sha256": digest(value), "data": value}
        atomic_write(path, json.dumps(record, ensure_ascii=False, allow_nan=False))
        return value

    async def review(self, arm, case_id, payload, primary=None):
        from app.services.agents.review_pipeline import CodeReviewPipeline

        full = arm in ("B1", "B2", "MPA")
        budget = FULL_BUDGET if full else self.offload_budget
        tape = primary["tape"] if arm == "M2" and self.paired else None
        key = [
            self.config["code_sha256"],
            self.config["skill_sha256"],
            self.config["cache_options_sha256"],
            self.config["review"],
            ALL_ARMS[arm],
            budget,
            TURNS,
            payload,
            tape,
        ]

        async def execute():
            session = Session(self.client, self.limiter, record=arm == "M1", replay=tape)
            run = await CodeReviewPipeline(llm=session).run(
                pr_payload=payload,
                orchestration_mode=ALL_ARMS[arm],
                token_budget=budget,
                max_readback_turns=TURNS,
            )
            meta = run.llm_meta
            if not meta["api_ok"] or not meta["calls"] or run.reviewer_audit.get("fallback_to_candidate"):
                raise RuntimeError(f"Unsuccessful review {case_id} {arm} (HTTP {meta.get('error_statuses')})")
            if full and (
                meta["was_truncated"] or meta["calls"] != 1 + meta["parallel_agents"] + meta["repair_calls"]
            ):
                raise ValueError("Incomplete full-context review")
            latency_ms = run.duration_ms
            if tape is not None:
                expected_calls = len(tape) - (primary["llm_meta"]["repair_calls"] if session.escalated else 0)
                if (
                    session.replayed_calls != expected_calls
                    or digest(run.pre_reviewer_report) != primary["primary_sha256"]
                    or (not session.escalated and run.pr_report != primary["report"])
                ):
                    raise ValueError("Paired primary replay failed")
                latency_ms = (
                    round(run.duration_ms + session.replay_delta_ms)
                    if session.escalated
                    else primary["latency_ms"]
                )
            result = {
                "report": run.pr_report,
                "llm_meta": meta,
                "reviewer_audit": run.reviewer_audit,
                "primary_sha256": digest(run.pre_reviewer_report),
                "repair_mode": run.repair_trace["repair_mode"],
                "ungrounded_findings": run.repair_trace["grounding_stats"]["ungrounded_findings"],
                "latency_ms": latency_ms,
                "provider_models": sorted({m.get("model") or session.model for m in session.calls}),
                "replayed_calls": session.replayed_calls,
            }
            if arm == "M1":
                result["tape"] = session.tape
            return result

        return await self.checkpoint(arm, case_id, "review", key, execute)

    async def evaluate_case(self, case, order=ORDERS[0]):
        from app.services.agents.review_pipeline import _is_blocking_report_dict
        from app.services.evals.swrbench_adapter import (
            JUDGE_PROMPT,
            blocking_findings,
            judge_defect_match,
        )

        async with self.workers:
            reviews = {}
            # Counterbalance cold-prefix effects. Keep the two paired arms adjacent.
            ordered = [arm for arm in order if arm in self.arms] + [
                arm for arm in self.arms if arm not in order and arm != "M2"
            ]
            for arm in ordered:
                reviews[arm] = await self.review(arm, case["id"], case["pr_payload"], reviews.get("M1"))
                if arm == "M1" and "M2" in self.arms:
                    reviews["M2"] = await self.review("M2", case["id"], case["pr_payload"], reviews["M1"])
            if "M2" in self.arms and "M2" not in reviews:
                reviews["M2"] = await self.review("M2", case["id"], case["pr_payload"], None)

            # Seal all reviews before reading references. Identical findings on a PR
            # receive the same verdict even when the provider is nondeterministic.
            rows, decisions = {}, {}
            for arm in self.arms:
                result = reviews[arm]
                result.pop("tape", None)
                report = result["report"]
                findings = blocking_findings(report)
                key = digest([self.config["judge"], JUDGE_PROMPT, findings, case["ground_truth_changes"]])

                async def assess(key=key, report=report):
                    if key in decisions:
                        return {**decisions[key], "judge_calls": 0, "judge_usage": {}, "judge_reused": True}
                    session = Session(self.judge, self.limiter)
                    verdict = await judge_defect_match(session, case, report)
                    return {
                        "judge": verdict,
                        "judge_calls": len(session.calls),
                        "judge_usage": session.calls[0]["usage"] if session.calls else {},
                        "judge_reused": False,
                    }

                decision = await self.checkpoint(arm, case["id"], "judge", key, assess)
                decisions[key] = decision
                rows[arm] = {
                    "id": case["id"],
                    "repo": case["repo"],
                    "bucket": case["bucket"],
                    "order": list(reviews).index(arm) + 1,
                    "expected": case["expected_blocking"],
                    "predicted": _is_blocking_report_dict(report),
                    "finding_count": len(findings),
                    **result,
                    **decision,
                }
            return rows


def summarize(results, arms=None):
    from app.services.evals.swrbench_adapter import (
        QUOTAS,
        compute_metrics,
        paired_mcnemar,
    )

    arm_names = list(arms) if arms is not None else (list(results[0]) if results else list(ARMS))
    first_arm = arm_names[0]
    groups = {}
    for bucket in ("overall", *QUOTAS):
        selected = [r for r in results if bucket == "overall" or r[first_arm]["bucket"] == bucket]
        if not selected:
            continue
        rows = {arm: [r[arm] for r in selected] for arm in arm_names}
        groups[bucket] = {
            "metrics": {arm: compute_metrics(group) for arm, group in rows.items()},
            "mcnemar": {f"{a}_vs_{b}": paired_mcnemar(rows[a], rows[b]) for a, b in combinations(arm_names, 2)},
        }
    return groups


def select_stratified(cases: list[dict], limit: int) -> list[dict]:
    """Deterministically pick balanced (short/medium/long) x (positive/clean) PRs."""
    if limit <= 0 or limit >= len(cases):
        return list(cases)
    strata = {}
    for bucket in ("short", "medium", "long"):
        for label in (True, False):
            strata[(bucket, label)] = [
                c for c in cases if c["bucket"] == bucket and c["expected_blocking"] is label
            ]
    keys = [("short", True), ("short", False), ("medium", True), ("medium", False), ("long", True), ("long", False)]
    selected, idx = [], {k: 0 for k in keys}
    while len(selected) < limit:
        progressed = False
        for k in keys:
            if len(selected) >= limit:
                break
            pool = strata[k]
            if idx[k] < len(pool):
                selected.append(pool[idx[k]])
                idx[k] += 1
                progressed = True
        if not progressed:
            break
    return selected


def markdown(report):
    cfg = report["config"]
    audit = report["audit"]
    lines = [
        f"# MergeGuardAgent SWRBench evaluation ({report['mode']}, {report['n']} PRs)",
        "",
        report["note"],
        "",
        f"Review model `{cfg['review']['model']}` · Judge `{cfg['judge']['model']}` · Seed {report['seed']}",
        "",
        f"Source {report['source']}. SHA-256 `{report['source_sha256']}`",
        "",
        f"Sample SHA-256 `{cfg['dataset_sha256']}`",
        "",
        (
            f"All {audit['positive_prs']} positive PRs checked. {audit['resolution_shas']} known resolution SHA entries, "
            f"{audit['missing_resolutions']} annotations without a supplied fix and zero overlaps with pre-review commits."
        ),
        "",
        "## Review protocol",
        "",
        (
            f"- B1 receives one complete numbered diff in one primary call. {audit['truncated']} truncated PRs. "
            f"Maximum numbered evidence {audit['max_numbered_tokens']:,} tokens within {FULL_BUDGET:,}."
        ),
        "- B2 reviews whole files in up to five parallel groups. The lead sees the original diff and all file reports.",
        "- MPA runs three parallel orthogonal perspectives (correctness/edge-cases, API/contract/security, intent/regression) sharing one static system prefix, followed by a verification aggregator over the complete numbered diff.",
        f"- M1 can read up to {cfg['offload_budget']:,} tokens over {TURNS} turns.",
        "- M2 "
        + ("replays the exact M1 primary turns" if cfg["paired_m2"] else "runs an independent primary")
        + " and adds an independent review for blockers or confidence below 0.75.",
        "- All arms use the same skill, neutral review policy, citation checks and localized repair.",
        "- The run rotates all six orders of B1, B2 and the adjacent M1/M2 pair across a seeded PR ranking.",
        "",
        "## Sample",
        "",
        (
            "Raw cl100k_base counts include one newline between file patches. Short is below 1,500, "
            "medium is 1,500 through 3,999 and long is 4,000 through 32,000."
        ),
        "",
        "| Bucket | Positive | Clean | Min | Median | Max |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for bucket, s in report["sample"]["buckets"].items():
        lines.append(
            f"| {bucket} | {s['positive']} | {s['n'] - s['positive']} | {s['min']} | {s['median']:g} | {s['max']} |"
        )
    lines += [
        "",
        ", ".join(f"{repo} ({count})" for repo, count in report["sample"]["repos"].items()),
        "",
        "## Scoring",
        "",
        (
            "A positive prediction is a blocking recommendation, blocking issue or blocking finding. "
            "A defect match additionally requires a P1/P2 finding identifying a reference defect. "
            "A mismatched positive counts as a false alarm and a miss. Clean PRs are correct in both tests only when passed."
        ),
        "",
        (
            "Grounding is the fraction of final P1/P2 findings passing source, bounds and read coverage checks. "
            "Cache rate is total hit tokens divided by total prompt tokens. A dash indicates unavailable data. "
            "Means include repair and review calls and exclude judging. Paired M2 includes replayed usage and elapsed model time."
        ),
        "",
        (
            f"After reuse of identical inputs, scoring required {report['judge_calls']} separate judge calls. "
            f"The run replayed {report['replayed_calls']} primary or unchanged repair calls."
        ),
        "",
        (
            "McNemar tests are two-sided exact paired tests without multiplicity adjustment. "
            "Each pair lists discordances in left-only correct / right-only correct order."
        ),
        "",
    ]

    def fmt(value):
        return "–" if value is None else f"{value:.4f}"

    for group, scores in report["groups"].items():
        first_metrics = next(iter(scores["metrics"].values()))
        lines += [
            f"## {group.title()} ({first_metrics['n']} PRs)",
            "",
            "| Arm | F1 | Precision | Recall | FPR | Defect F1 | Defect precision | Defect recall | Grounding |",
            "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for arm, m in scores["metrics"].items():
            fields = (
                "f1",
                "precision",
                "recall",
                "fpr",
                "defect_matched_f1",
                "defect_matched_precision",
                "defect_matched_recall",
                "grounded_citation_rate",
            )
            lines.append(f"| {arm} | " + " | ".join(fmt(m[k]) for k in fields) + " |")
        lines += [
            "",
            "| Arm | Mean prompt tokens | Cache hit rate | Mean calls | Mean ms | Audits | Repairs |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
        for arm, m in scores["metrics"].items():
            lines.append(
                f"| {arm} | {m['mean_prompt_tokens']:.1f} | {fmt(m['prompt_cache_hit_rate'])} | "
                f"{m['mean_llm_calls']:.2f} | {m['mean_latency_ms']:.1f} | "
                f"{m['totals']['reviewer_calls']} | {m['totals']['repair_calls']} |"
            )
        lines += [
            "",
            "| Pair | PR discordances | PR p | Defect discordances | Defect p |",
            "|---|---:|---:|---:|---:|",
        ]
        for pair, tests in scores["mcnemar"].items():
            values = [
                f"{test['improved_b']} / {test['regressed_c']} | {test['p_value']:.8g}"
                for test in tests.values()
            ]
            lines.append(f"| {pair} | " + " | ".join(values) + " |")
        lines.append("")
    return "\n".join(lines)


async def run(args):
    from app.services.evals.swrbench_adapter import (
        atomic_write,
        build_dataset,
        dataset_stats,
        load_dataset,
    )

    if args.source_jsonl:
        build_dataset(args.source_jsonl)
    data, fingerprint = load_dataset()
    if getattr(args, "stratified_limit", 0):
        cases = select_stratified(data["cases"], args.stratified_limit)
    else:
        cases = data["cases"][: args.limit or None]
    arm_list = (
        [a.strip().upper() for a in args.arms.split(",") if a.strip()]
        if getattr(args, "arms", None)
        else list(ARMS)
    )
    if args.mode == "offline":
        from scripts.review_fixtures import OfflineReview

        client, judge = OfflineReview(), OfflineJudge()
        note = (
            "**Offline smoke test only.** Scripted reviewers, a no-match judge stub, estimated prompt tokens "
            "and local timings exercise the harness. These numbers cannot establish model quality or cost."
        )
    else:
        from app.services.llm.client import LLMClient

        review_model = getattr(args, "review_model", None) or "gpt-6-luna"
        judge_model = getattr(args, "judge_model", None) or "gpt-6.2-sol"
        client, judge = LLMClient(model=review_model), LLMClient(model=judge_model)
        if not client.api_key:
            raise RuntimeError("Live evaluation requires LLM_API_KEY")
        note = "Live evaluation. Functional annotations are reference defects. Clean labels reflect the supplied dataset."
    experiment = Experiment(
        client,
        judge,
        dataset_sha256=fingerprint,
        concurrency=args.concurrency,
        offload_budget=args.offload_budget,
        paired=not args.independent_m2,
        cache_dir=args.cache_dir if args.mode == "live" else None,
        arms=arm_list,
    )
    ranked = sorted(data["cases"], key=lambda c: digest([data["seed"], c["id"]]))
    orders = {c["id"]: ORDERS[i % len(ORDERS)] for i, c in enumerate(ranked)}
    done = 0
    total = len(cases)

    async def tracked(case):
        nonlocal done
        res = await experiment.evaluate_case(case, orders[case["id"]])
        done += 1
        if args.mode == "live":
            summary = " ".join(
                f"{arm}={'T' if res[arm]['predicted'] else 'F'}{'*' if (res[arm].get('judge') or {}).get('matched') else ''}"
                for arm in experiment.arms
            )
            print(
                f"[{done}/{total}] {case['id']} ({case['bucket']}, exp={'T' if case['expected_blocking'] else 'F'}) {summary}",
                flush=True,
            )
        return res

    results = await asyncio.gather(*(tracked(c) for c in cases))
    shas = [sha for c in cases for sha in data["commit_audit"][c["id"]]["resolution_shas"]]
    ref_arm = "B1" if "B1" in experiment.arms else next(iter(experiment.arms))
    report = {
        "mode": args.mode,
        "note": note,
        "n": len(cases),
        "config": experiment.config,
        "arms": experiment.arms,
        "source": data["source"],
        "source_sha256": data["source_sha256"],
        "seed": data["seed"],
        "sample": dataset_stats(cases),
        "audit": {
            "positive_prs": sum(c["expected_blocking"] for c in cases),
            "resolution_shas": sum(bool(s) for s in shas),
            "missing_resolutions": shas.count(None),
            "truncated": sum(r[ref_arm]["llm_meta"]["was_truncated"] for r in results),
            "max_numbered_tokens": max(r[ref_arm]["llm_meta"]["evidence_tokens_fed"] for r in results),
        },
        "judge_calls": sum(row["judge_calls"] for result in results for row in result.values()),
        "replayed_calls": sum(result["M2"]["replayed_calls"] for result in results) if "M2" in experiment.arms else 0,
        "groups": summarize(results, experiment.arms),
        "results": results,
    }
    tag = getattr(args, "tag", "") or ""
    suffix = f"_{tag}" if tag else ""
    stem = args.output_dir / f"devagent_swrbench_{len(cases)}{suffix}_{args.mode}" if tag else args.output_dir / f"devagent_swrbench_100_{args.mode}"
    atomic_write(
        stem.with_suffix(".json"), json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    )
    atomic_write(stem.with_suffix(".md"), markdown(report))
    print(f"{len(cases)} PRs · {args.mode} · {stem}.md · {stem}.json")
    return report


def deny_network(*args, **kwargs):
    raise RuntimeError("Network access disabled during offline evaluation")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("offline", "live"), default="offline")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument(
        "--source-jsonl", type=Path, help="Regenerate the frozen sample from this source first"
    )
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--stratified-limit", type=int, default=0, help="Pick balanced short/medium/long pos+clean PRs")
    parser.add_argument("--arms", type=str, default=None, help="Comma-separated arms from B1,B2,M1,M2,MPA")
    parser.add_argument("--review-model", type=str, default=None, help="Override reviewer LLM model")
    parser.add_argument("--judge-model", type=str, default=None, help="Override judge LLM model")
    parser.add_argument("--tag", type=str, default="", help="Optional output filename suffix")
    parser.add_argument("--offload-budget", type=int, default=4000)
    parser.add_argument("--cache-dir", type=Path, default=OUT / ".swrbench_cache")
    parser.add_argument("--output-dir", type=Path, default=OUT)
    parser.add_argument("--independent-m2", action="store_true", help="Run a fresh primary for M2")
    args = parser.parse_args(argv)
    if args.concurrency < 1 or args.limit < 0 or args.offload_budget < 1:
        parser.error("Concurrency and budget must be positive and limit must be non-negative")
    with ExitStack() as stack:
        if args.mode == "offline":
            stack.enter_context(patch.dict(os.environ, {"LLM_API_KEY": ""}))
            stack.enter_context(patch.object(socket.socket, "connect", deny_network))
            stack.enter_context(patch.object(socket, "getaddrinfo", deny_network))
        return asyncio.run(run(args))


if __name__ == "__main__":
    main()
