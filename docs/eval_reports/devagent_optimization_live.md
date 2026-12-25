# Skill optimization

Execution used `gpt-6-luna` in live mode.

Dataset SHA-256 `46c01aea0857738495eb3f8393334a6c501d72012dfc1c7955fae0549fc27830`

Live provider measurements. Calls count logical completions including independent reviews and repairs.

Reflection model `gpt-6.2-sol`. Accepted version change = False.
Greedy selects the highest development F1 from the same proposed candidates, ignoring other gates.
Identical frozen Skills reuse the same final holdout scores. Gap equals development F1 minus holdout F1.

| Strategy | Dev F1 | Holdout F1 | Gap | Holdout FPR | McNemar p vs baseline |
|---|---:|---:|---:|---:|---:|
| baseline | 0.8333 | 0.6667 | 0.1667 | 0.0000 | 1.0 |
| gated | 0.8333 | 0.6667 | 0.1667 | 0.0000 | 1.0 |
| ungated_greedy | 0.8333 | 0.6667 | 0.1667 | 0.0000 | 1.0 |

## Mutation 1

读过 diff 不等于核实了行为变化。对照预期与实际行为，并逐条确认引用能支撑结论，可减少漏报和误报。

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
 
+- 定稿前，沿受影响的调用、配置或 CI 路径核对变更前后的行为，并对照契约或验证结果。逐条确认引用直接支撑所述触发条件与影响；证据不足时标为待验证，不因文件敏感或未看到失败就判定有缺陷或无风险。
+
 1. 收集 PR 标题、正文、变更文件、patch 和 Review 评论。
 2. 用维护者能快速理解的语言总结实现变化。
 3. 按 P1/P2/P3 输出 `review_findings`，每条都要有证据、需要动作和是否阻塞。

~~~
~~~json
{
  "taxonomy": {
    "fn_security": 2,
    "fn_contract": 2,
    "fn_ci": 3,
    "ungrounded_citation": 1,
    "fn_logic": 2,
    "fp_clean_sensitive": 1
  },
  "trajectories": [
    {
      "id": "CRV4-016-sec-deep",
      "expected": true,
      "predicted": false,
      "grounded": false,
      "calls": 3,
      "violations": [],
      "read_counts": {
        "evidence.read_diff_lines": 3
      },
      "agents": 0,
      "kind": "fn_security",
      "inspection": {
        "expected_role": "config",
        "expected_window_read": true,
        "evidence_tokens": 2385,
        "reviewer_calls": 1,
        "repair_calls": 0
      }
    },
    {
      "id": "PRM-007",
      "expected": true,
      "predicted": false,
      "grounded": false,
      "calls": 9,
      "violations": [],
      "read_counts": {
        "evidence.read_diff_lines": 8,
        "evidence.read_log_range": 1
      },
      "agents": 3,
      "kind": "fn_contract",
      "inspection": {
        "expected_role": "code",
        "expected_window_read": true,
        "evidence_tokens": 726,
        "reviewer_calls": 1,
        "repair_calls": 0
      }
    },
    {
      "id": "CRV4-062-ci-deep",
      "expected": true,
      "predicted": false,
      "grounded": false,
      "calls": 5,
      "violations": [],
      "read_counts": {
        "evidence.read_diff_lines": 3
      },
      "agents": 0,
      "kind": "fn_ci",
      "inspection": {
        "expected_role": "ci",
        "expected_window_read": false,
        "evidence_tokens": 2398,
        "reviewer_calls": 1,
        "repair_calls": 0
      }
    },
    {
      "id": "CRV4-031-logic-deep",
      "expected": true,
      "predicted": true,
      "grounded": false,
      "calls": 4,
      "violations": [
        "grounding"
      ],
      "read_counts": {
        "evidence.read_diff_lines": 4
      },
      "agents": 0,
      "kind": "ungrounded_citation",
      "inspection": {
        "expected_role": "contract",
        "expected_window_read": true,
        "evidence_tokens": 2388,
        "reviewer_calls": 1,
        "repair_calls": 1
      }
    },
    {
      "id": "PRM-011",
      "expected": true,
      "predicted": false,
      "grounded": false,
      "calls": 7,
      "violations": [],
      "read_counts": {
        "evidence.read_diff_lines": 8,
        "evidence.read_log_range": 1
      },
      "agents": 3,
      "kind": "fn_logic",
      "inspection": {
        "expected_role": "code",
        "expected_window_read": true,
        "evidence_tokens": 750,
        "reviewer_calls": 0,
        "repair_calls": 0
      }
    },
    {
      "id": "PRM-013",
      "expected": false,
      "predicted": true,
      "grounded": false,
      "calls": 8,
      "violations": [],
      "read_counts": {
        "evidence.read_diff_lines": 8,
        "evidence.read_log_window": 1
      },
      "agents": 3,
      "kind": "fp_clean_sensitive",
      "inspection": {
        "expected_role": null,
        "expected_window_read": null,
        "evidence_tokens": 751,
        "reviewer_calls": 1,
        "repair_calls": 0
      }
    }
  ],
  "proposal": {
    "section": "工作流",
    "rationale": "读过 diff 不等于核实了行为变化。对照预期与实际行为，并逐条确认引用能支撑结论，可减少漏报和误报。",
    "target_case_ids": [
      "PRM-007",
      "CRV4-062-ci-deep",
      "CRV4-031-logic-deep",
      "PRM-011",
      "PRM-013"
    ],
    "patch_text": "- 定稿前，沿受影响的调用、配置或 CI 路径核对变更前后的行为，并对照契约或验证结果。逐条确认引用直接支撑所述触发条件与影响；证据不足时标为待验证，不因文件敏感或未看到失败就判定有缺陷或无风险。"
  },
  "metrics": {
    "n": 60,
    "tp": 18,
    "fp": 0,
    "fn": 16,
    "tn": 26,
    "f1": 0.6923076923076923,
    "precision": 1.0,
    "recall": 0.5294117647058824,
    "fpr": 0.0,
    "grounded_line_recall": 0.5294117647058824,
    "category_recall": {
      "deep_ci_failure": 0.8571428571428571,
      "long_diff_security": 0.7,
      "cross_module_contract": 0,
      "long_diff_logic": 0.6,
      "cross_module_logic": 0.3333333333333333,
      "long_diff_contract": 0.2,
      "cross_module_security": 0
    },
    "prompt_tokens": 19968.366666666665,
    "cache_hit_rate": 0.5380301510222001,
    "mean_calls": 4.133333333333334,
    "mean_latency_ms": 37866.45,
    "parallel_reviews": 12
  },
  "gate": {
    "accepted": false,
    "violations": [
      "no_f1_gain_or_pareto_dominance",
      "category_recall_drop"
    ],
    "delta": {
      "f1": -0.14102564102564108,
      "fpr": -0.038461538461538464,
      "prompt_tokens": -3015.6166666666686
    },
    "recall_drops": {
      "deep_ci_failure": -0.2857142857142857,
      "long_diff_security": 0.10000000000000009,
      "cross_module_contract": 0,
      "long_diff_logic": 0.20000000000000007,
      "cross_module_logic": 0.3333333333333333,
      "long_diff_contract": 0.8,
      "cross_module_security": 1
    },
    "pareto_dominates": false,
    "greedy_accepts": false
  },
  "comparisons": {
    "improved_b": 4,
    "regressed_c": 10,
    "discordant_n": 14,
    "p_value": 0.1795654296875,
    "significant_0_05": false
  },
  "greedy_metrics": {
    "n": 60,
    "tp": 25,
    "fp": 1,
    "fn": 9,
    "tn": 25,
    "f1": 0.8333333333333334,
    "precision": 0.9615384615384616,
    "recall": 0.7352941176470589,
    "fpr": 0.038461538461538464,
    "grounded_line_recall": 0.7058823529411765,
    "category_recall": {
      "deep_ci_failure": 0.5714285714285714,
      "long_diff_security": 0.8,
      "cross_module_contract": 0,
      "long_diff_logic": 0.8,
      "cross_module_logic": 0.6666666666666666,
      "long_diff_contract": 1,
      "cross_module_security": 1
    },
    "prompt_tokens": 22983.983333333334,
    "cache_hit_rate": null,
    "mean_calls": 4.3,
    "mean_latency_ms": 90620.15,
    "parallel_reviews": 12
  }
}
~~~

## Mutation 2

审查既可能因遗漏决定实际行为的上下文而漏报，也可能在读过相关变更后因未核对触发条件而误报。逐条验证证据与结论的因果关系，可同时减少漏报、误报和引用失据。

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
 
+- [ ] 对每项可能改变行为的变更，核对变更前后逻辑及决定其是否生效的上下文，沿触发条件追踪到可观察结果；逐条确认引用支持所述条件和后果。不能仅凭变更位置判定缺陷；关键证据缺失时，明确待验证点，不把推测当作已证实的问题。
+
 1. 收集 PR 标题、正文、变更文件、patch 和 Review 评论。
 2. 用维护者能快速理解的语言总结实现变化。
 3. 按 P1/P2/P3 输出 `review_findings`，每条都要有证据、需要动作和是否阻塞。

~~~
~~~json
{
  "taxonomy": {
    "fn_security": 2,
    "fn_contract": 2,
    "fn_ci": 3,
    "ungrounded_citation": 1,
    "fn_logic": 2,
    "fp_clean_sensitive": 1
  },
  "trajectories": [
    {
      "id": "CRV4-016-sec-deep",
      "expected": true,
      "predicted": false,
      "grounded": false,
      "calls": 3,
      "violations": [],
      "read_counts": {
        "evidence.read_diff_lines": 3
      },
      "agents": 0,
      "kind": "fn_security",
      "inspection": {
        "expected_role": "config",
        "expected_window_read": true,
        "evidence_tokens": 2385,
        "reviewer_calls": 1,
        "repair_calls": 0
      }
    },
    {
      "id": "PRM-007",
      "expected": true,
      "predicted": false,
      "grounded": false,
      "calls": 9,
      "violations": [],
      "read_counts": {
        "evidence.read_diff_lines": 8,
        "evidence.read_log_range": 1
      },
      "agents": 3,
      "kind": "fn_contract",
      "inspection": {
        "expected_role": "code",
        "expected_window_read": true,
        "evidence_tokens": 726,
        "reviewer_calls": 1,
        "repair_calls": 0
      }
    },
    {
      "id": "CRV4-062-ci-deep",
      "expected": true,
      "predicted": false,
      "grounded": false,
      "calls": 5,
      "violations": [],
      "read_counts": {
        "evidence.read_diff_lines": 3
      },
      "agents": 0,
      "kind": "fn_ci",
      "inspection": {
        "expected_role": "ci",
        "expected_window_read": false,
        "evidence_tokens": 2398,
        "reviewer_calls": 1,
        "repair_calls": 0
      }
    },
    {
      "id": "CRV4-031-logic-deep",
      "expected": true,
      "predicted": true,
      "grounded": false,
      "calls": 4,
      "violations": [
        "grounding"
      ],
      "read_counts": {
        "evidence.read_diff_lines": 4
      },
      "agents": 0,
      "kind": "ungrounded_citation",
      "inspection": {
        "expected_role": "contract",
        "expected_window_read": true,
        "evidence_tokens": 2388,
        "reviewer_calls": 1,
        "repair_calls": 1
      }
    },
    {
      "id": "PRM-011",
      "expected": true,
      "predicted": false,
      "grounded": false,
      "calls": 7,
      "violations": [],
      "read_counts": {
        "evidence.read_diff_lines": 8,
        "evidence.read_log_range": 1
      },
      "agents": 3,
      "kind": "fn_logic",
      "inspection": {
        "expected_role": "code",
        "expected_window_read": true,
        "evidence_tokens": 750,
        "reviewer_calls": 0,
        "repair_calls": 0
      }
    },
    {
      "id": "PRM-013",
      "expected": false,
      "predicted": true,
      "grounded": false,
      "calls": 8,
      "violations": [],
      "read_counts": {
        "evidence.read_diff_lines": 8,
        "evidence.read_log_window": 1
      },
      "agents": 3,
      "kind": "fp_clean_sensitive",
      "inspection": {
        "expected_role": null,
        "expected_window_read": null,
        "evidence_tokens": 751,
        "reviewer_calls": 1,
        "repair_calls": 0
      }
    }
  ],
  "proposal": {
    "section": "工作流",
    "rationale": "审查既可能因遗漏决定实际行为的上下文而漏报，也可能在读过相关变更后因未核对触发条件而误报。逐条验证证据与结论的因果关系，可同时减少漏报、误报和引用失据。",
    "target_case_ids": [
      "PRM-007",
      "CRV4-062-ci-deep",
      "CRV4-031-logic-deep",
      "PRM-011",
      "PRM-013"
    ],
    "patch_text": "- [ ] 对每项可能改变行为的变更，核对变更前后逻辑及决定其是否生效的上下文，沿触发条件追踪到可观察结果；逐条确认引用支持所述条件和后果。不能仅凭变更位置判定缺陷；关键证据缺失时，明确待验证点，不把推测当作已证实的问题。"
  },
  "metrics": {
    "n": 60,
    "tp": 16,
    "fp": 1,
    "fn": 18,
    "tn": 25,
    "f1": 0.6274509803921569,
    "precision": 0.9411764705882353,
    "recall": 0.47058823529411764,
    "fpr": 0.038461538461538464,
    "grounded_line_recall": 0.47058823529411764,
    "category_recall": {
      "deep_ci_failure": 0.42857142857142855,
      "long_diff_security": 0.6,
      "cross_module_contract": 0,
      "long_diff_logic": 0.4,
      "cross_module_logic": 0.3333333333333333,
      "long_diff_contract": 0.4,
      "cross_module_security": 1
    },
    "prompt_tokens": 20050.7,
    "cache_hit_rate": 0.6281210464805053,
    "mean_calls": 4.166666666666667,
    "mean_latency_ms": 34476.35,
    "parallel_reviews": 12
  },
  "gate": {
    "accepted": false,
    "violations": [
      "no_f1_gain_or_pareto_dominance",
      "category_recall_drop"
    ],
    "delta": {
      "f1": -0.20588235294117652,
      "fpr": 0.0,
      "prompt_tokens": -2933.283333333333
    },
    "recall_drops": {
      "deep_ci_failure": 0.14285714285714285,
      "long_diff_security": 0.20000000000000007,
      "cross_module_contract": 0,
      "long_diff_logic": 0.4,
      "cross_module_logic": 0.3333333333333333,
      "long_diff_contract": 0.6,
      "cross_module_security": 0
    },
    "pareto_dominates": false,
    "greedy_accepts": false
  },
  "comparisons": {
    "improved_b": 2,
    "regressed_c": 11,
    "discordant_n": 13,
    "p_value": 0.0224609375,
    "significant_0_05": true
  },
  "greedy_metrics": {
    "n": 60,
    "tp": 25,
    "fp": 1,
    "fn": 9,
    "tn": 25,
    "f1": 0.8333333333333334,
    "precision": 0.9615384615384616,
    "recall": 0.7352941176470589,
    "fpr": 0.038461538461538464,
    "grounded_line_recall": 0.7058823529411765,
    "category_recall": {
      "deep_ci_failure": 0.5714285714285714,
      "long_diff_security": 0.8,
      "cross_module_contract": 0,
      "long_diff_logic": 0.8,
      "cross_module_logic": 0.6666666666666666,
      "long_diff_contract": 1,
      "cross_module_security": 1
    },
    "prompt_tokens": 22983.983333333334,
    "cache_hit_rate": null,
    "mean_calls": 4.3,
    "mean_latency_ms": 90620.15,
    "parallel_reviews": 12
  }
}
~~~
