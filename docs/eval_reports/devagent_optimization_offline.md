# Skill optimization

Execution used `offline-readback-fixture` in offline mode.

Dataset SHA-256 `46c01aea0857738495eb3f8393334a6c501d72012dfc1c7955fae0549fc27830`

Offline engineering checks use scripted responses, estimated prompt tokens and local latency. No provider cache measurement.

Reflection model `offline-single-patch-fixture`. Accepted version change = False.
Greedy selects the highest development F1 from the same proposed candidates, ignoring other gates.
Identical frozen Skills reuse the same final holdout scores. Gap equals development F1 minus holdout F1.

| Strategy | Dev F1 | Holdout F1 | Gap | Holdout FPR | McNemar p vs baseline |
|---|---:|---:|---:|---:|---:|
| baseline | 0.3415 | 0.3704 | -0.0289 | 0.0000 | 1.0 |
| gated | 0.3415 | 0.3704 | -0.0289 | 0.0000 | 1.0 |
| ungated_greedy | 0.3415 | 0.3704 | -0.0289 | 0.0000 | 1.0 |

## Mutation 1

Check interface invariants against their consumers.

~~~diff
--- active
+++ candidate
@@ -1,7 +1,7 @@
 ---
 name: pr-review
 title: PR 审查
-version: 0.1.0
+version: 0.2.0
 description: 审查已同步的 Pull Request，输出摘要、关键变更、P1/P2/P3 分级发现、阻塞项、测试缺口和需要关注的文件。
 category: github-analysis
 entrypoint: pr_review_agent.analyze_pr
@@ -39,6 +39,8 @@
 
 ## 工作流
 
+对跨模块变更，用实际回读的调用方与被调用方行号核对数据约束。
+
 1. 收集 PR 标题、正文、变更文件、patch 和 Review 评论。
 2. 用维护者能快速理解的语言总结实现变化。
 3. 按 P1/P2/P3 输出 `review_findings`，每条都要有证据、需要动作和是否阻塞。

~~~
~~~json
{
  "taxonomy": {
    "ungrounded_citation": 7,
    "fn_security": 12,
    "fn_contract": 7,
    "fn_logic": 8
  },
  "trajectories": [
    {
      "id": "CRV4-063-ci-deep",
      "expected": true,
      "predicted": true,
      "grounded": false,
      "calls": 5,
      "violations": [],
      "read_counts": {
        "evidence.read_log_window": 1,
        "evidence.read_diff_lines": 5
      },
      "agents": 0,
      "kind": "ungrounded_citation",
      "inspection": {
        "expected_role": "ci",
        "expected_window_read": false,
        "evidence_tokens": 2400,
        "reviewer_calls": 1,
        "repair_calls": 0
      }
    },
    {
      "id": "CRV4-016-sec-deep",
      "expected": true,
      "predicted": false,
      "grounded": false,
      "calls": 4,
      "violations": [],
      "read_counts": {
        "evidence.read_diff_lines": 5
      },
      "agents": 0,
      "kind": "fn_security",
      "inspection": {
        "expected_role": "config",
        "expected_window_read": false,
        "evidence_tokens": 2399,
        "reviewer_calls": 0,
        "repair_calls": 0
      }
    },
    {
      "id": "PRM-007",
      "expected": true,
      "predicted": false,
      "grounded": false,
      "calls": 7,
      "violations": [],
      "read_counts": {
        "evidence.read_diff_lines": 8,
        "evidence.read_log_window": 1
      },
      "agents": 3,
      "kind": "fn_contract",
      "inspection": {
        "expected_role": "code",
        "expected_window_read": true,
        "evidence_tokens": 726,
        "reviewer_calls": 0,
        "repair_calls": 0
      }
    },
    {
      "id": "CRV4-031-logic-deep",
      "expected": true,
      "predicted": false,
      "grounded": false,
      "calls": 4,
      "violations": [],
      "read_counts": {
        "evidence.read_diff_lines": 5
      },
      "agents": 0,
      "kind": "fn_logic",
      "inspection": {
        "expected_role": "contract",
        "expected_window_read": false,
        "evidence_tokens": 2399,
        "reviewer_calls": 0,
        "repair_calls": 0
      }
    },
    {
      "id": "CRV4-061-ci-deep",
      "expected": true,
      "predicted": true,
      "grounded": false,
      "calls": 5,
      "violations": [],
      "read_counts": {
        "evidence.read_log_window": 1,
        "evidence.read_diff_lines": 4
      },
      "agents": 0,
      "kind": "ungrounded_citation",
      "inspection": {
        "expected_role": "ci",
        "expected_window_read": false,
        "evidence_tokens": 2397,
        "reviewer_calls": 1,
        "repair_calls": 0
      }
    },
    {
      "id": "CRV4-001-sec-deep",
      "expected": true,
      "predicted": false,
      "grounded": false,
      "calls": 4,
      "violations": [],
      "read_counts": {
        "evidence.read_diff_lines": 5
      },
      "agents": 0,
      "kind": "fn_security",
      "inspection": {
        "expected_role": "code",
        "expected_window_read": false,
        "evidence_tokens": 2399,
        "reviewer_calls": 0,
        "repair_calls": 0
      }
    }
  ],
  "proposal": {
    "section": "工作流",
    "rationale": "Check interface invariants against their consumers.",
    "target_case_ids": [
      "CRV4-063-ci-deep"
    ],
    "patch_text": "对跨模块变更，用实际回读的调用方与被调用方行号核对数据约束。"
  },
  "metrics": {
    "n": 60,
    "tp": 7,
    "fp": 0,
    "fn": 27,
    "tn": 26,
    "f1": 0.34146341463414637,
    "precision": 1.0,
    "recall": 0.20588235294117646,
    "fpr": 0.0,
    "grounded_line_recall": 0.0,
    "category_recall": {
      "deep_ci_failure": 1,
      "long_diff_security": 0,
      "cross_module_contract": 0,
      "long_diff_logic": 0,
      "cross_module_logic": 0,
      "long_diff_contract": 0,
      "cross_module_security": 0
    },
    "prompt_tokens": 27822.116666666665,
    "cache_hit_rate": null,
    "mean_calls": 4.683333333333334,
    "mean_latency_ms": 47.61666666666667,
    "parallel_reviews": 12
  },
  "gate": {
    "accepted": false,
    "violations": [
      "no_f1_gain_or_pareto_dominance"
    ],
    "delta": {
      "f1": 0.0,
      "fpr": 0.0,
      "prompt_tokens": 154.54999999999927
    },
    "recall_drops": {
      "deep_ci_failure": 0,
      "long_diff_security": 0,
      "cross_module_contract": 0,
      "long_diff_logic": 0,
      "cross_module_logic": 0,
      "long_diff_contract": 0,
      "cross_module_security": 0
    },
    "pareto_dominates": false,
    "greedy_accepts": false
  },
  "comparisons": {
    "improved_b": 0,
    "regressed_c": 0,
    "discordant_n": 0,
    "p_value": 1.0,
    "significant_0_05": false
  },
  "greedy_metrics": {
    "n": 60,
    "tp": 7,
    "fp": 0,
    "fn": 27,
    "tn": 26,
    "f1": 0.34146341463414637,
    "precision": 1.0,
    "recall": 0.20588235294117646,
    "fpr": 0.0,
    "grounded_line_recall": 0.0,
    "category_recall": {
      "deep_ci_failure": 1,
      "long_diff_security": 0,
      "cross_module_contract": 0,
      "long_diff_logic": 0,
      "cross_module_logic": 0,
      "long_diff_contract": 0,
      "cross_module_security": 0
    },
    "prompt_tokens": 27667.566666666666,
    "cache_hit_rate": null,
    "mean_calls": 4.683333333333334,
    "mean_latency_ms": 50.4,
    "parallel_reviews": 12
  }
}
~~~
