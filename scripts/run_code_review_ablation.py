#!/usr/bin/env python3
"""Run DevAgent Code Review production-pipeline ablation benchmark and save JSON + Markdown reports.

Usage:
    # Offline deterministic verification (no API key required)
    python scripts/run_code_review_ablation.py --mode offline

    # Online real LLM evaluation (requires LLM_API_KEY in devagent/.env)
    python scripts/run_code_review_ablation.py --mode llm --model gpt-6.2-sol --reasoning-effort low --concurrency 3 --pass-k 3
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings  # noqa: E402
from app.services.evals.code_review_benchmark import (  # noqa: E402
    DEFAULT_BENCHMARK_PATH,
    load_benchmark_suite,
    render_ablation_markdown,
    run_code_review_ablation_suite,
)


def _slug(value: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", value).strip("_")


async def main() -> int:
    parser = argparse.ArgumentParser(description="Run DevAgent code-review ablation benchmarks")
    parser.add_argument("--mode", choices=["offline", "llm"], default="offline")
    parser.add_argument("--model", type=str, default=None, help="Override LLM model name (e.g. gpt-6.2-sol, gpt-5.4-mini)")
    parser.add_argument("--reasoning-effort", choices=["low", "medium", "high"], default=None)
    parser.add_argument("--concurrency", type=int, default=3, help="Max concurrent LLM HTTP requests")
    parser.add_argument("--token-budget", type=int, default=2400, help="Exact tiktoken evidence budget per arm")
    parser.add_argument("--max-readback-turns", type=int, default=3, help="Max on-demand readback turns in offload mode")
    parser.add_argument("--pass-k", type=int, default=3, help="Pass^k repetitions on stratified hard cases (LLM mode)")
    parser.add_argument("--max-cases", type=int, default=None, help="Optional stratified case cap for pilot runs")
    parser.add_argument("--benchmark", type=Path, default=DEFAULT_BENCHMARK_PATH, help="Benchmark dataset JSON path")
    parser.add_argument("--report-prefix", type=str, default=None, help="Optional filename prefix override")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "docs" / "eval_reports",
        help="Directory to write JSON and Markdown evaluation reports",
    )
    args = parser.parse_args()

    if args.mode == "llm" and not settings.llm_api_key:
        print("ERROR: --mode llm requires LLM_API_KEY in devagent/.env", file=sys.stderr)
        return 2

    effective_model = args.model or settings.llm_model
    suite, sha256 = load_benchmark_suite(args.benchmark)
    if args.report_prefix:
        prefix = args.report_prefix
    elif args.mode == "llm":
        prefix = f"code_review_v4_llm_{_slug(effective_model)}"
    else:
        prefix = "code_review_v4_offline"

    checkpoint = (
        args.output_dir / f"{prefix}_{suite['suite_id']}_{sha256[:8]}_checkpoint.jsonl"
        if args.mode == "llm"
        else None
    )
    report = await run_code_review_ablation_suite(
        mode=args.mode,
        benchmark_path=args.benchmark,
        model=effective_model if args.mode == "llm" else None,
        reasoning_effort=args.reasoning_effort,
        concurrency=args.concurrency,
        token_budget=args.token_budget,
        max_readback_turns=args.max_readback_turns,
        pass_k=args.pass_k,
        checkpoint_path=checkpoint,
        max_cases=args.max_cases,
    )
    markdown = render_ablation_markdown(report)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.output_dir / f"{prefix}.json"
    md_path = args.output_dir / f"{prefix}.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(markdown, encoding="utf-8")

    print(markdown)
    print(f"Saved JSON report: {json_path}")
    print(f"Saved Markdown report: {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
