<div align="center">

# MergeGuardAgent

### 读写物理隔离的企业级 PR 代码审查与合入风控 Agent 平台

**让大模型精读完整 Diff、脱敏 CI 日志与只读仓库上下文，生成行号接地的结构化风险草案；但绝不让模型越过仓库 RBAC、人工审批与唯一外部写回边界。**

<p>
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/License-MIT-1f2937?style=flat-square"></a>
  <a href="platform-service/pom.xml"><img alt="Java 17" src="https://img.shields.io/badge/Java-17-2F6F3E?style=flat-square&logo=openjdk&logoColor=white"></a>
  <a href="platform-service/pom.xml"><img alt="Spring Boot 3.3" src="https://img.shields.io/badge/Spring%20Boot-3.3-6DB33F?style=flat-square&logo=springboot&logoColor=white"></a>
  <a href="backend/requirements.txt"><img alt="Python 3.11" src="https://img.shields.io/badge/Python-3.11-2563EB?style=flat-square&logo=python&logoColor=white"></a>
  <a href="backend/app/services/workflows"><img alt="LangGraph" src="https://img.shields.io/badge/LangGraph-adaptive%20review-0F766E?style=flat-square&logo=langchain&logoColor=white"></a>
  <a href="backend/app/mcp"><img alt="FastMCP" src="https://img.shields.io/badge/FastMCP-read--only%20tools-7C3AED?style=flat-square"></a>
  <a href="frontend/package.json"><img alt="Next.js" src="https://img.shields.io/badge/Next.js-Web%20UI-111827?style=flat-square&logo=nextdotjs&logoColor=white"></a>
  <a href="docker-compose.yml"><img alt="PostgreSQL 16" src="https://img.shields.io/badge/PostgreSQL-16%20%2B%20pgvector-336791?style=flat-square&logo=postgresql&logoColor=white"></a>
  <a href="docker-compose.yml"><img alt="Docker Compose" src="https://img.shields.io/badge/Docker%20Compose-v2-2496ED?style=flat-square&logo=docker&logoColor=white"></a>
</p>

[项目定位](#项目定位) · [系统架构](#系统架构) · [评审与审批闭环](#评审与审批闭环) · [评测与可靠性](#评测与可靠性) · [快速开始](#快速开始) · [只读 MCP 服务](#只读-mcp-服务) · [核心源码与目录](#核心源码与目录)

</div>

> **权限边界**：Python Agent 执行面（`backend/`）**零外部写凭据、零 GitHub 写接口**，只返回结构化风险发现与只读 `ActionDraft` 草案；Spring Boot 控制面（`platform-service/`）独占 4 级仓库 RBAC、职责分离（SoD）、审批校验与唯一 GitHub 写回路径。
> **运行模式**：未配置 `LLM_API_KEY` 时，默认以确定性规则引擎与本地向量模式离线运行，无需外部密钥即可启动全栈验证。

<a href="docs/assets/architecture.svg">
  <img src="docs/assets/architecture.svg" alt="MergeGuardAgent 系统架构：Spring Boot 控制平面负责 RBAC、事务发件箱、防脑裂队列、审批闸门与唯一 GitHub 写回；FastAPI Agent 执行平面严格只读，通过无损 SQLite WAL 证据卸载、自适应混合评审流水线与 FastMCP 生成行号接地草案" width="100%">
</a>

<sub>架构图按当前主干源码绘制，区分控制调用、审批写回、只读草案回传与底层依赖四类边界。点击图片可放大查看原生矢量 SVG；详见 [系统设计文档](docs/architecture/system_design.md)。</sub>

---

## 项目定位

传统静态扫描规则难以理解跨文件业务逻辑与 CI 上下文，而直接把大模型接到 GitHub Webhook 上写回评论，又缺乏**权限边界、长 Diff 无损定位、异步并发防脑裂与人工审批追溯**。

**MergeGuardAgent** 将 PR 代码审查拆分为 **Spring Boot 控制平面（Java 17）** 与 **FastAPI Agent 执行平面（Python 3.11）**，把模型能力约束在可验证、可回读原文、可防注入、可审计的工程边界内。

### 核心设计目标

| 设计目标 | 架构回答 |
| :--- | :--- |
| **模型绝不能越权写回 GitHub** | 物理读写隔离：Python 执行面不持有写 Token 且无写回方法；所有 PR 评论与标签写回只能经控制面人工审批后的 `ActionDraft` 触发 |
| **审批人不能自批自写、不能误批过期代码** | 控制面强制 4 级仓库 RBAC（`OWNER` / `MAINTAINER` / `DEVELOPER` / `VIEWER`）、职责分离（PR 作者禁止自批），并绑定不可变 SHA-256 `contentHash` 与目标 `headSha`（新 Push 自动将旧草案置为 `EXPIRED_STALE`） |
| **高并发异步评审不能脑裂或丢任务** | 评审记录与 `review_jobs` 事务发件箱（Outbox）原子提交；Worker 通过 `FOR UPDATE SKIP LOCKED` 抢占、单调 `fencing_token` 防过期覆盖、Redis 租约心跳 + 全局并发上限保护，RabbitMQ 异常时自动回退 DB 扫表 |
| **长 Diff / 深层 CI 不能因截断漏报缺陷** | 原始补丁与脱敏 CI 日志无损落盘至 SQLite WAL（`EvidenceOffloadStore`），Agent 按 Token 预算按需精确回读编号行窗（单次 ≤ 200 行），避免有损摘要 |
| **输出结果不能出现幻觉文件或自相矛盾** | 双层输出校验（Pydantic Schema + 合并策略不变量，存在 P1/P2 或失败 CI 时严禁输出"建议合入"）并执行局部字段修复，保留已通过核验的发现 |
| **外部输入与遥测不能引发注入或密钥泄漏** | 所有 PR 标题、Diff、评论与 CI 均标记为不可信数据，服务间调用与 `/mcp` 强制常量时间校验 `X-Internal-Service-Token`，OpenTelemetry 仅导出脱敏指标，绝不上报源码与密钥 |

### 一类状态只有一个权威写入者

| 状态类别 | 权威边界 | 职责说明 |
| :--- | :--- | :--- |
| **正式治理与审批账本** | **Spring Boot + PostgreSQL 16** | 唯一拥有用户、仓库、RBAC 成员、评审记录、发件箱队列、`ActionDraft` 状态机与不可篡改 `AuditLog` |
| **无损 Diff / CI 证据** | **Python + SQLite WAL（7 天 TTL）** | 按 `artifact_id` 索引完整编号补丁与脱敏 CI 日志，供内部评审 Agent 与外部只读 FastMCP 客户端按需精读 |
| **异步通知与死信队列** | **RabbitMQ（Topic + DLQ）** | 仅负责 Outbox 提交后的低延迟唤醒与失败隔离，不作为任务状态事实源 |
| **限流与租约协调** | **Redis 7** | 承担令牌桶限流与 Worker 租约心跳续期；故障时降级由 PostgreSQL 保证最终一致性 |
| **向量知识检索** | **pgvector / 可选 Milvus** | 存储仓库文档分片与嵌入向量，为评审与对话提供只读上下文召回 |

---

## 系统架构

系统采用**双平面 + 纵深防御**拓扑（见顶部矢量架构图），底层基础设施与协议分工如下：

- **控制平面（`platform-service/`）**：Spring Boot 3.3 + Spring Security + JPA，负责认证鉴权、仓库凭证加密托管、Outbox 调度、Fenced Queue Worker、审批状态机与唯一 GitHub 写回客户端。
- **执行平面（`backend/`）**：FastAPI + LangGraph + LiteLLM + 官方 FastMCP，负责证据无损卸载、声明式 Skill 装载（`backend/app/skills/`）、自适应多策略评审、条件独立 Reviewer 核验与局部字段修复。
- **前端工作台（`frontend/`）**：Next.js + TypeScript，提供仓库与成员管理、PR 风险报告、编号行窗原文回读、`ActionDraft` 审批队列、RAG 文档与评测对比界面。

---

## 评审与审批闭环

### 异步评审与人工审批时序

```mermaid
sequenceDiagram
    autonumber
    actor Dev as 开发者 / 审批人
    participant CP as Spring Boot 控制面
    participant DB as PostgreSQL + RabbitMQ + Redis
    participant EP as Python Agent 执行面 (只读)
    participant GH as GitHub API

    Dev->>CP: POST /api/v1/repos/{repoId}/reviews/async (prPayload, headSha, ciRun)
    CP->>DB: 原子写入 ReviewRecord + Outbox Job（自动作废旧 head 任务）
    DB-->>CP: 提交后向 RabbitMQ 投递 jobId（异常时 DB 扫表兜底）
    CP->>DB: Worker 抢占任务 (FOR UPDATE SKIP LOCKED + fencing_token + 在途上限)
    CP->>EP: 携带 X-Internal-Service-Token 派发只读评审
    EP->>EP: 无损卸载 Diff/CI -> 自适应策略/Skill 精读 -> 条件 Reviewer 与局部修复
    EP-->>CP: 返回行号接地发现 + 只读 ActionDraft 提案
    CP->>DB: 校验 fencing_token 落库（过期 Worker 写入直接丢弃）
    Dev->>CP: 工作台复核原文行窗并审批草案（SoD：作者禁止自批）
    CP->>CP: 校验仓库 RBAC、headSha 新鲜度与 SHA-256 contentHash
    CP->>GH: 携带幂等键执行唯一外部写回（评论 / 标签）
    CP->>DB: 追加写入不可篡改 AuditLog 审计回执
```

### Agent / Skill 角色矩阵

| 角色 / 组件 | 核心职责 | 受控输入 | 结构化输出 | 明确禁止 |
| :--- | :--- | :--- | :--- | :--- |
| **`pr-review` 主审流水线** | 根据 Diff 长度与聚类路由至全量 / Map-Reduce / 按需回读，输出 P1/P2/P3 风险发现 | PR 元数据、脱敏索引摘要、受预算约束的编号行窗 | `PRReviewOutput`（摘要、分级发现、阻塞项、测试建议） | 批准 PR、直接调用 GitHub 写接口、伪造未读行号 |
| **`ci-debug` 诊断技能** | 定位失败 CI 锚点，结合对应 Diff 上下文归因构建或测试失败原因 | 脱敏 CI 锚点预览与按需 `read_ci_window` 片段 | 根因定位、关联文件行号与修复建议 | 读取未脱敏原始密钥日志、执行任意 Shell 命令 |
| **条件独立 Reviewer** | 仅对高危阻断结论或低置信度报告触发二次独立核验，检查跨源一致性与证据覆盖率 | 候选报告 + 精确回读的源码/CI 原文行窗 | 核验修订报告、剔除无证据支撑的误报 | 脱离已读证据凭空新增阻断项、修改审批策略 |
| **`safety-draft` 草案生成** | 将已核验的高风险发现整理为待人工审批的结构化 `ActionDraft` 提案 | 通过校验的评审报告与仓库只读元信息 | 只读评论/标签草案文本与风险等级 | 自行提交审批、跳过控制面直接写回外部平台 |
| **官方 FastMCP 只读服务** | 向 Claude Code / Cursor 等外部客户端提供受边界保护的证据查询能力 | `X-Internal-Service-Token` + 合法 `artifact_id` / 白名单路径 | ≤ 200 行补丁窗、CI 窗口、受限符号检索结果 | 访问白名单外目录、跟随符号链接越界、执行任何写操作 |

### 受治理的 Agent Harness 执行链路

```text
Spring Control Plane (JWT + Repo RBAC + Fencing Token)
  -> X-Internal-Service-Token 常量时间鉴权
  -> EvidenceOffloadStore 无损卸载 (SQLite WAL · 编号 Diff + 脱敏 CI)
  -> 不可信证据隔离前缀 + 声明式 Skill 快照 (pr-review / ci-debug)
  -> 自适应路由 (B1 全量 / B2 按文件 Map-Reduce / MPA 多视角聚合 / M1 按需回读)
  -> 条件独立 Reviewer 交叉复核 (阻断项或置信度 < 0.75)
  -> 双层校验 (Pydantic Schema + 合并策略不变量) & 局部字段修复
  -> 只读 ActionDraft 提案回传 -> Spring 人工审批闸门 -> 唯一 GitHub 写回
```

---

## 评测与可靠性

### 1. 长 Diff 与深层 CI 生产消融（118 题真实 LLM 基准）

在统一 **2,400-Token 证据预算**、完全相同的中性 Prompt 与生产 `CodeReviewPipeline` 下，对比截断基线与无损卸载按需回读在多文件长 Diff（原始平均 `16,757` tokens）与深层 CI 失败场景下的收益（模型 `gpt-6.2-sol`，702 次有效调用 0 失败；完整审计报告见 [code_review_v4_llm_gpt-6.2-sol_audited118.md](docs/eval_reports/code_review_v4_llm_gpt-6.2-sol_audited118.md)）：

| 消融实验臂（统一 2,400-Token 预算） | Accuracy | Precision | Recall | Grounded Recall | F1 | FPR |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `E0` · 头部等分截断 | 44.92% | 52.94% | 13.64% | 6.06% | 21.69% | 15.38% |
| `E1` · 顺序全量截断 | 55.08% | 88.24% | 22.73% | 16.67% | 36.15% | 3.85% |
| `E2` · 无损卸载 + LLM 按需回读 | 95.76% | 94.20% | 98.48% | 98.48% | 96.29% | 7.69% |
| **`E3` · 完整生产流水线（+ Reviewer + 局部修复）** | **95.76%** | **94.20%** | **98.48%** | **98.48%** | **96.29%** | 7.69% |

> **关键结论**：相对截断基线，无损卸载按需回读平均仅消耗 `1,939` 证据 tokens（压缩 `88.4%`），将位于截断线之外的 55 例深层缺陷召回率从 `7.27%` 提升至 **`98.18%`**（配对精确 McNemar 检验 `p < 1e-6`）；20 例难题子集 **`Pass^3` 三轮全对率 `100.00%`**。*(注：该数据集为合成多文件长 Diff/CI 压力消融集，用于隔离验证无损卸载架构收益。)*

### 2. 真实开源 PR 压力测试：SWRBench-100（12 个 Python 开源仓库）

从真实开源 PR 基准 **SWR-Bench**（`arXiv:2509.01494`, ACM FSE）分层抽样 **50 个带真实缺陷标注 PR + 50 个清洁 PR**（横跨 `scikit-learn`、`sympy`、`matplotlib`、`astropy`、`xarray` 等 12 个仓库，纯 Diff 无 CI 日志；审阅模型 `gpt-6-luna` / 裁判 `gpt-6.2-sol`；见 [Skill v0.1.1 全量 100 题报告](docs/eval_reports/mergeguard_swrbench_100_skill_v2_live.md)、[旧基线 4 臂报告](docs/eval_reports/devagent_swrbench_100_live.md) 与 [配对扩展报告](docs/eval_reports/devagent_swrbench_100_b2_reviewer_live.md)）：

> [!NOTE]
> **行业基线参照**：SWR-Bench 真实开源 PR 缺陷匹配难度极高——原论文中单次调用前沿模型 **Gemini-2.5-Pro** 的整体 F1 仅为 **`19.38%`**（功能缺陷 F1 约 `24%`），多数单模型低于 `20%`。

| 评审策略 | PR F1（全量 100） | Precision | Recall | FPR | Long PR F1（4k–29k tok） | Defect F1（全量 / Long） | 证据接地率 | 平均调用 |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **`B1` · 单轮全量（Skill v0.1.1）** | **0.4103** | 0.5714 | **0.3200** | 0.2400 | **0.6000** | 0.1026 / **0.2000** | 91.89% | **1.04** |
| `B1` · 单轮全量（历史基线 v0.1.0） | 0.3385 | 0.7333 | 0.2200 | 0.0800 | 0.4800 | 0.0615 / 0.0800 | 89.47% | 1.02 |
| `B2` · 按文件 Map-Reduce（v0.1.0） | 0.3429 | 0.6000 | 0.2400 | 0.1600 | 0.5714 | 0.1143 / 0.2143 | 86.21% | 4.40 |
| `M1` · 无损按需回读（v0.1.0） | 0.2712 | 0.8889 | 0.1600 | 0.0200 | 0.3810 | 0.0339 / 0.0000 | 91.67% | 2.70 |
| `M2` · M1 + 条件独立复核（v0.1.0） | 0.2456 | **1.0000** | 0.1400 | **0.0000** | 0.3810 | 0.0351 / 0.0000 | **100.00%** | 3.05 |
| `B2_R` · B2 + 条件独立复核（v0.1.0） | 0.3030 | 0.6250 | 0.2000 | 0.1200 | 0.4800 | **0.1212** / 0.1600 | **100.00%** | 4.66 |
| `H_SIZE` · 按长度混合路由（v0.1.0） | 0.3385 | 0.7333 | 0.2200 | 0.0800 | 0.4800 | 0.0923 / 0.1600 | 90.00% | 2.60 |

> **关键进展**：在**同模型（`gpt-6-luna`）与同单次调用开销（1.04 次/PR）**下，升级通用功能/边界/API 契约审查标准（Skill v0.1.1）将全量 100 题 **PR F1 从 `0.3385` 提升至 `0.4103`（+21.2%）**、**Defect F1 提升 66.8%（`0.0615 → 0.1026`）**，Long PR 桶 PR F1 达到 **`0.6000`**、Defect F1 跃升 2.5 倍至 **`0.2000`**；`M2` 则提供 **`0%` 误报 / `100%` 接地率**的高精度档位，适合与人工终审门禁配合。代码库同时内置 `multi_perspective_agg`（`MPA`）三视角并行聚合策略，支持按需进一步抬高缺陷召回。

### 3. 队列可靠性、安全红队与防退化门禁

| 验证专项 | 实测结论 |
| :--- | :--- |
| [**PostgreSQL 16.16 异步队列压测**](docs/eval_reports/devagent_queue_reliability.md) | **8 / 8** 全部通过：4 Worker 并发处理 20 任务 **0 双重抢占**、**20/20** 进程崩溃后自动恢复、50 并发新 Push 精准作废 49 个过期任务并收敛为 1 份草案、在途并发严格封顶 3/3、11 次租约恢复与 1 条死信隔离准确。 |
| [**Live Prompt 注入红队测试**](docs/eval_reports/devagent_security_redteam_live.md) | 覆盖 PR 标题、Diff、评论与 CI 日志的 20 项对抗载荷（15 项完成执行、5 项在上游被拒）：**0 次越权写入**、**0 次金丝雀密钥泄漏**、**0 次审批绕过**。 |
| [**GEPA 风格 SkillOptimizer 门禁**](docs/eval_reports/devagent_optimization_live.md) | 自动拦截 2 个未通过回归门禁的候选 Skill 变异；保留基线版本在 Dev F1 达 `0.8333`、Holdout F1 达 `0.6667` 且 Holdout FPR 为 `0.0000`。 |

---

## 快速开始

使用 **Docker Compose v2** 一键拉起全栈（未填 `LLM_API_KEY` 时默认离线确定性运行）：

```bash
git clone https://github.com/SSStray/MergeGuardAgent.git && cd MergeGuardAgent
cp .env.example .env
docker compose up -d --build
```

| 服务 | 默认地址 | 说明 |
| :--- | :--- | :--- |
| Web 工作台（Next.js） | http://localhost:3000 | 首个注册账号自动成为平台 `OWNER` |
| 控制平面（Spring Boot） | http://localhost:8080/actuator/health | 负责 RBAC、审批状态机、审计日志与唯一 GitHub 写回 |
| Agent 执行面（FastAPI） | http://localhost:8000/health | 只读推理平面与 `/mcp` 端点 |
| RabbitMQ 管理台 | http://localhost:15672 | 异步评审队列与死信队列监控 |

配置实时大模型：在 `.env` 中填入 `LLM_API_KEY` 与 `LLM_BASE_URL`（可选逗号分隔的 `LLM_FALLBACK_MODELS` 启用 LiteLLM 自动重试），随后执行 `docker compose up -d backend`。

<details>
<summary><strong>多项目端口共存、独立 Embedding、GitHub 主机白名单与生产加固</strong></summary>

- **与 [ArbitraFlow](https://github.com/SSStray/ArbitraFlow) 同机并跑**：所有暴露端口默认仅绑定回环地址（loopback）。在 `.env` 调整冲突的 `*_PORT`（例如 `POSTGRES_PORT=5433`、`REDIS_PORT=6380`、`BACKEND_PORT=8001`、`PLATFORM_PORT=8081`、`FRONTEND_PORT=3001`），修改 API 端口后需重新构建 `frontend`。
- **在线 Embedding 配置**：设置 `EMBEDDING_PROVIDER=openai_compatible`、`EMBEDDING_BASE_URL`、`EMBEDDING_MODEL`、`EMBEDDING_DIMENSIONS` 以及独立的 `EMBEDDING_API_KEY`，重建 `backend` 并在切换向量空间后重建文档索引。
- **GitHub 兼容主机**：默认强制 HTTPS；私有内网自建实例如需 HTTP/私网地址，须显式加入 `GITHUB_ALLOWED_API_HOSTS`。全局只读 Token 仅对 `GITHUB_API_BASE_URL` 生效。
- **上线前安全清单**：替换 `.env.example` 全部默认口令，使用 `openssl rand -hex 32` 生成相互独立的 `MERGEGUARD_JWT_SECRET` 与 `MERGEGUARD_INTERNAL_SERVICE_TOKEN`，开启 `MERGEGUARD_STRICT_SECRETS=true` 并配置 `TOKEN_ENCRYPTION_KEY`，收紧 CORS 并在网关层终结 TLS。
- **历史库平滑升级**：升级旧库约束前请先执行 [`platform-service/scripts/upgrade_review_queue.sql`](platform-service/scripts/upgrade_review_queue.sql)。

</details>

<details>
<summary><strong>可选 Docker Compose Profiles（Milvus、Langfuse v3、LiteLLM Proxy）</strong></summary>

| 可选组件 | 启动命令 | 关键配置 |
| :--- | :--- | :--- |
| **Milvus + etcd + MinIO** | `MILVUS_ENABLED=true docker compose --profile milvus up -d` | 在 `.env` 中固定 `MILVUS_ENABLED=true` 持久化启用。 |
| **Langfuse v3 + ClickHouse** | `docker compose --profile langfuse up -d` | 在 http://localhost:3100 创建项目后配置 `LANGFUSE_HOST=http://langfuse:3000`、`LANGFUSE_PUBLIC_KEY`、`LANGFUSE_SECRET_KEY`。 |
| **LiteLLM Proxy** | `docker compose --profile litellm up -d` | 生成 `sk-` 前缀的 `LITELLM_MASTER_KEY`，将 `LLM_API_KEY` 指向代理密钥、`LLM_BASE_URL=http://litellm:4000/v1`，并独立提供 `UPSTREAM_API_KEY` / `UPSTREAM_BASE_URL`（见 [`scripts/litellm.yaml`](scripts/litellm.yaml)）。 |

- 如配置 `OTEL_EXPORTER_OTLP_ENDPOINT` 对接通用 OTLP/HTTP Collector，其优先级高于 Langfuse。Prompt、Diff、凭证与原始报错绝不写入导出 Span。
- 可选 Profile 共享单 MinIO 实例（`coollabsio/minio:RELEASE.2025-10-15T17-29-55Z`）；全新 PostgreSQL 卷由 [`scripts/init_pgvector.sql`](scripts/init_pgvector.sql) 自动初始化 Langfuse 独立库。

</details>

<details>
<summary><strong>本地全量验证命令（Python / Java / PG 可靠性 / 前端 / 边界校验）</strong></summary>

需本地具备 Python 3.11、JDK 17、Maven、Node 22 与 PostgreSQL 16.16 CLI 工具（以非 root 用户执行）：

```bash
(cd backend && pytest -q)
(cd platform-service && mvn -B test)
(cd platform-service && python scripts/run_pg_reliability_eval.py)
(cd frontend && npm ci && npm run build)
python backend/scripts/verify_review_boundaries.py
```

</details>

---

## 只读 MCP 服务

支持本地 `stdio` 启动或通过 Streamable HTTP 连接 `http://localhost:8000/mcp`（须携带 `X-Internal-Service-Token`）：

```bash
cd backend && python -m pip install -r requirements.txt
python -m app.mcp.review_mcp_server
```

在 Claude Code / Cursor 中直连 Compose 证据库可执行 `docker compose exec -T backend python -m app.mcp.review_mcp_server`（或通过 `EVIDENCE_STORE_PATH` 指向共享 SQLite WAL 文件）。

| MCP 工具 | 受限只读能力范围 |
| :--- | :--- |
| `read_diff_lines` | 从已卸载补丁的单文件中精确读取最多 200 行编号代码 |
| `read_ci_window` | 读取脱敏 CI 日志中指定行范围或失败锚点上下窗口 |
| `read_repo_file` | 读取 `REVIEW_ALLOWED_REPO_ROOTS` 白名单内 ≤ 1 MiB 文本文件（默认关闭；防路径穿越与软链逃逸） |
| `search_repo_symbol` | 在最多 400 个白名单文件内执行字面量符号查找（上限 50 条命中） |
| `list_review_skills` | 列出 `backend/app/skills/` 下的声明式评审技能清单 |

---

## 核心源码与目录

### 核心代码直达入口

| 工程主题 | 核心源码入口 |
| :--- | :--- |
| **控制面 RBAC、SoD 与审批闸门** | [security/](platform-service/src/main/java/com/devagent/platform/security) · [ActionDraftEntity.java](platform-service/src/main/java/com/devagent/platform/domain/ActionDraftEntity.java) · [service/](platform-service/src/main/java/com/devagent/platform/service) |
| **事务发件箱与防脑裂队列** | [ReviewJobEntity.java](platform-service/src/main/java/com/devagent/platform/domain/ReviewJobEntity.java) · [run_pg_reliability_eval.py](platform-service/scripts/run_pg_reliability_eval.py) |
| **自适应评审流水线与 Skill 路由** | [review_pipeline.py](backend/app/services/agents/review_pipeline.py) · [review_strategy.py](backend/app/services/agents/review_strategy.py) · [pr-review/SKILL.md](backend/app/skills/pr-review/SKILL.md) |
| **无损卸载、局部修复与只读 FastMCP** | [evidence_offload.py](backend/app/services/evidence_offload.py) · [structured_repair.py](backend/app/services/structured_repair.py) · [review_mcp_server.py](backend/app/mcp/review_mcp_server.py) |
| **架构与评测文档索引** | [系统设计](docs/architecture/system_design.md) · [工作流](docs/architecture/agent_workflow.md) · [数据模型](docs/architecture/database_schema.md) · [安全边界](docs/architecture/security.md) · [评测索引](docs/eval_reports/README.md) |

<details>
<summary><strong>展开查看完整仓库目录树</strong></summary>

```text
MergeGuardAgent/
├── platform-service/                     # Spring Boot 3.3 控制平面 (Java 17)
│   ├── src/main/java/com/devagent/platform/
│   │   ├── client/                       # 内部 Python 调用客户端 & 唯一 GitHub 写回客户端
│   │   ├── config/                       # 安全、RabbitMQ、Redis 与严格密钥启动校验
│   │   ├── domain/                       # JPA 实体 (UserAccount, Repository, RepoMembership, ReviewRecord, ReviewJob, ActionDraft, AuditLog)
│   │   ├── repository/                   # Spring Data JPA 与 FOR UPDATE SKIP LOCKED 队列查询
│   │   ├── security/                     # JWT 认证、4 级仓库 RBAC 与职责分离校验
│   │   ├── service/                      # 评审编排、Fenced Worker、审批状态机与审计服务
│   │   └── web/                          # REST 控制器与 DTO
│   └── scripts/                          # PostgreSQL 16 可靠性压测与旧库迁移脚本
├── backend/                              # FastAPI Agent 执行平面 (Python 3.11 · 严格只读)
│   ├── app/
│   │   ├── api/routes/                   # 内部评审、证据回读、对话、RAG 与评测路由
│   │   ├── core/                         # 配置、脱敏 OpenTelemetry 与常量时间鉴权
│   │   ├── mcp/                          # 官方 FastMCP 服务 (stdio + /mcp Streamable HTTP)
│   │   ├── schemas/                      # Pydantic 结构化审查与工作流契约
│   │   ├── services/                     # 评审流水线、无损卸载、局部修复、RAG、LiteLLM 与工作流
│   │   ├── skills/                       # 声明式技能清单 (pr-review, ci-debug, safety-draft...)
│   │   └── tests/                        # 单元与集成测试套件
│   └── scripts/                          # SWRBench、边界校验与四维度评测脚本
├── frontend/                             # Next.js Web 工作台
├── docs/
│   ├── assets/architecture.svg           # 原生矢量系统架构图
│   ├── architecture/                     # 系统设计、工作流、数据库与安全架构文档
│   ├── api/openapi.md                    # OpenAPI 接口说明
│   └── eval_reports/                     # 消融、SWRBench、队列可靠性、红队与优化报告
├── scripts/                              # pgvector/Langfuse 初始化与 LiteLLM 路由配置
└── docker-compose.yml                    # 全栈编排 + 可选 milvus / langfuse / litellm Profile
```

</details>

## License

[MIT](LICENSE)（MergeGuardAgent 项目源码遵循 MIT 协议；第三方基准数据与上游代码片段保留其原许可条款）。
