---
name: pr-review
title: PR 审查
version: 0.1.1
description: 审查已同步的 Pull Request，聚焦真实可触发的功能逻辑缺陷、边界/类型错误、接口兼容退化、安全与并发隐患及失败 CI，输出行号接地的 P1/P2/P3 分级发现与阻塞项。
category: github-analysis
entrypoint: pr_review_agent.analyze_pr
tools:
  - pr_review_agent.analyze_pr
  - workspace.read_file
  - workspace.search_code
  - rag.search_similar_documents
input_modes:
  - latest_synced_pr
  - pr_context_from_chat
triggers:
  - pr
  - pull request
  - 合并请求
  - 代码审查
  - review
  - 能不能合并
workflow_steps:
  - collect_pr_diff_and_comments
  - trace_changed_logic_and_contracts
  - classify_findings_by_p1_p2_p3
  - verify_concrete_triggers_and_line_anchors
  - identify_risky_files
  - produce_merge_readiness_notes
output_contract: PRReviewOutput
safety_level: read_only
---

# PR 审查

当用户询问某个 PR 是否适合合并、变更了什么、有哪些缺陷或风险时，使用这个技能。

开始审查前，按需参考 `references/risk-checklist.md`，围绕本次 PR 实际改动的代码路径逐行推演；没有确凿代码/日志证据时，绝不凭空臆测风险。

## 工作流

1. 阅读 PR 标题、描述、变更文件与带行号的 patch（如有 CI 日志与 Review 评论一并纳入）。
2. 对每个关键改动函数/分支做**具体输入推演**：检查正常路径、边界输入、异常路径、返回值与状态变化是否符合预期语义。
3. 按 P1/P2/P3 输出 `review_findings`：每条 P1/P2 必须给出精确的 `filename:line`（或 `ci_log:line`）及**可触发该缺陷的具体输入条件或失败机制**。
4. P1/P2 必须进入 `blocking_issues`，且 `merge_recommendation` 不能为「建议合入」；若未发现确凿可触发的 P1/P2 缺陷且 CI 未失败，应明确放行（「建议合入」，`blocking_issues: []`）。
5. 标出高风险文件，并给出有针对性的测试验证建议。

## 分级标准

- **P1（严重阻断）**：确凿可触发的严重功能错误或错误计算/错误返回值、崩溃或数据损坏、破坏性公开 API/Schema/迁移变更、安全鉴权/注入/越权/凭据泄漏漏洞，或真实失败的 CI 构建与测试。
- **P2（明确功能与可靠性缺陷）**：明确且可在代码路径中触发的逻辑/条件反转、边界与空值/零值/NaN/类型/维度处理错误、参数遗漏/透传错误/向后兼容退化、兄弟分支或调用点遗漏同步修改、异常处理吞错或抛出错误异常类型、并发竞态/状态污染/资源泄漏或非幂等重试。
- **P3（非阻断改进）**：代码风格、命名、注释文档、可选重构、性能微调，或缺乏具体触发路径的防御性建议。不得将 P3 充当阻断项，也不得将明确可触发的功能 Bug 误降级为 P3。

不能用「looks good」「没什么大问题」替代审查结论。无 P1/P2 阻断项时，仍需给出清晰改动摘要、放行依据与人工复核要点。

## 边界

这个技能只生成只读审查建议，不能在 GitHub 上批准、要求修改、合并或直接发表评论。
