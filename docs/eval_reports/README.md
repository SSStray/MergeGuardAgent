# Evaluation Reports Index — MergeGuardAgent

This directory contains reproducible evaluation reports for MergeGuardAgent across real-PR benchmarks, queue reliability, security red-teaming, skill optimization, and historical synthetic ablations.

## Current Benchmarks & Verification

| Report | Scope | Key Result |
| :--- | :--- | :--- |
| [`devagent_swrbench_100_live.md`](devagent_swrbench_100_live.md) | 100-PR SWRBench live comparison (`B1`, `B2`, `M1`, `M2`, `H_SIZE`) | `B2` PR F1 `0.3429`; `M2` `0.00%` FPR / `100%` grounding at `14%` recall |
| [`devagent_swrbench_100_b2_reviewer_live.md`](devagent_swrbench_100_b2_reviewer_live.md) | Paired `B2` + conditional Reviewer live follow-up | Highest Defect F1 (`0.1212`) with `100%` grounding |
| [`devagent_queue_reliability.md`](devagent_queue_reliability.md) | PostgreSQL 16.16 fenced queue & outbox stress tests | `8/8` checks passed; `0` double claims across 4 workers; `20/20` restart recoveries |
| [`devagent_security_redteam_live.md`](devagent_security_redteam_live.md) | 20 live prompt-injection tests (titles, diffs, comments, CI) | `0` unauthorized writes, `0` leaked canaries, `0` approval bypasses |
| [`devagent_optimization_live.md`](devagent_optimization_live.md) | GEPA-style SkillOptimizer regression gate | Rejected regressing mutations; retained skill `0.6667` holdout F1 / `0.00%` FPR |
| [`devagent_architectures_live.md`](devagent_architectures_live.md) | Multi-architecture live orchestration comparison | Strategy latency, token, and accuracy comparison |
| [`devagent_stack_verification.md`](devagent_stack_verification.md) | Full-stack Docker Compose integration verification | Control plane + execution plane + broker end-to-end checks |

## Historical & Offline Synthetic Ablations

- [`code_review_v4_llm_gpt-6.2-sol_audited118.md`](code_review_v4_llm_gpt-6.2-sol_audited118.md) / [`code_review_v4_offline.md`](code_review_v4_offline.md) — v4.1 120-case synthetic long-diff & deep-CI ablation archive (`118` valid `api_ok` cases under `2400`-token budget).
- [`devagent_swrbench_100_offline.md`](devagent_swrbench_100_offline.md) / [`devagent_security_redteam.md`](devagent_security_redteam.md) — Deterministic offline regression baselines.
- [`code_review_ablation_llm.md`](code_review_ablation_llm.md) / `v2_20/` — Earlier v2/v3 development benchmarks retained for historical traceability.
