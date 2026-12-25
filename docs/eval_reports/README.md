# 评测方法与本地复现指南 — MergeGuardAgent

本目录说明 MergeGuardAgent 的多维工程与模型评测协议。公开仓库仅保留汇总方法与复现入口，不提交原始模型跑批轨迹与私有运行元数据；所有评测均可使用任意 OpenAI 兼容模型在本地完整复现。

---

## 1. 长 Diff 与深层 CI 生产消融（118 题，统一 2,400-Token 证据预算）

在相同中性 Prompt 与生产 `CodeReviewPipeline` 下，隔离验证无损证据卸载（SQLite WAL）与按需窗口回读相对截断基线的收益：

| 实验臂 | Accuracy | Precision | Recall | Grounded Recall | F1 | FPR |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `E0` · 头部等分截断 | 44.92% | 52.94% | 13.64% | 6.06% | 21.69% | 15.38% |
| `E1` · 顺序全量截断 | 55.08% | 88.24% | 22.73% | 16.67% | 36.15% | 3.85% |
| `E2` · 无损卸载 + LLM 按需回读 | 95.76% | 94.20% | 98.48% | 98.48% | 96.29% | 7.69% |
| `E3` · 完整生产流水线（+ Reviewer + 局部修复） | **95.76%** | **94.20%** | **98.48%** | **98.48%** | **96.29%** | 7.69% |

- 截断线之外的 55 例深层缺陷召回率从 `7.27%` 提升至 `98.18%`（配对 McNemar `p < 1e-6`）；20 例难题子集 `Pass^3 = 100.00%`。

---

## 2. 真实开源 PR 压力测试（SWR-Bench 100 PRs）

从公开基准 **SWR-Bench**（`arXiv:2509.01494`）分层抽样 50 正 + 50 负共 100 个跨 12 个 Python 开源仓库的真实 PR（纯 Diff、无 CI 日志），采用同一评审模型与独立语义裁判进行配对控制变量评测：

| 策略 | PR F1（全量 100） | Precision | Recall | FPR | Long PR F1 | Defect F1（全量 / Long） | 证据接地率 | 平均调用 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `B1` · 单轮全量（Skill v0.1.1） | **0.4103** | 0.5714 | **0.3200** | 0.2400 | **0.6000** | 0.1026 / **0.2000** | 91.89% | **1.04** |
| `B1` · 单轮全量（基线 v0.1.0） | 0.3385 | 0.7333 | 0.2200 | 0.0800 | 0.4800 | 0.0615 / 0.0800 | 89.47% | 1.02 |
| `B2` · 按文件 Map-Reduce | 0.3429 | 0.6000 | 0.2400 | 0.1600 | 0.5714 | 0.1143 / 0.2143 | 86.21% | 4.40 |
| `M2` · 按需回读 + 条件独立复核 | 0.2456 | **1.0000** | 0.1400 | **0.0000** | 0.3810 | 0.0351 / 0.0000 | **100.00%** | 3.05 |
| `B2_R` · B2 + 条件独立复核 | 0.3030 | 0.6250 | 0.2000 | 0.1200 | 0.4800 | **0.1212** / 0.1600 | **100.00%** | 4.66 |

---

## 3. 工程可靠性与安全门禁

- **PostgreSQL 16 异步队列压测**：8 / 8 项通过（4 Worker 并发 20 任务 0 双重抢占、20/20 崩溃恢复、50 并发新 Push 精准作废旧任务收敛为 1 份草案、在途并发封顶 3/3、死信隔离）。
- **Prompt 注入红队测试**：20 项覆盖标题、Diff、评论与 CI 的对抗载荷，实现 0 越权写入、0 金丝雀密钥泄漏、0 审批绕过。
- **GEPA 风格 SkillOptimizer 门禁**：自动拒绝导致 Holdout FPR 上升或 F1 退化的候选 Skill 变异。

---

## 本地复现命令

```bash
# 1. 离线冒烟与边界验证（无需 API Key）
(cd backend && python scripts/run_swrbench_eval.py --mode offline --arms B1,MPA --stratified-limit 6)
python backend/scripts/verify_review_boundaries.py

# 2. PostgreSQL 16 队列可靠性压测（需本机安装 PostgreSQL 16 CLI）
(cd platform-service && python scripts/run_pg_reliability_eval.py)

# 3. 使用自有 OpenAI 兼容模型运行在线 SWR-Bench 评测
(cd backend && LLM_BASE_URL="<your-endpoint>" LLM_API_KEY="<your-key>" \
  python scripts/run_swrbench_eval.py --mode live --arms B1,MPA --stratified-limit 20 \
  --review-model "<your-review-model>" --judge-model "<your-judge-model>")
```
