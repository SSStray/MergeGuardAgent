# MergeGuardAgent

> **Skill-driven PR code review & merge-risk governance Agent platform** with strict read/write control-plane isolation.

[![License: MIT](https://img.shields.io/badge/License-MIT-1f2937?style=flat-square)](LICENSE)
[![Python 3.11](https://img.shields.io/badge/Python-3.11-2563eb?style=flat-square)](backend/requirements.txt)
[![Java 17 · Spring Boot 3.3](https://img.shields.io/badge/Spring%20Boot-3.3%20%C2%B7%20Java%2017-15803d?style=flat-square)](platform-service/pom.xml)
[![LangGraph](https://img.shields.io/badge/Orchestration-LangGraph-0f766e?style=flat-square)](backend/app/services/workflows)
[![FastMCP](https://img.shields.io/badge/Protocol-FastMCP-7c3aed?style=flat-square)](backend/app/mcp)
[![Docker Compose](https://img.shields.io/badge/Deploy-Docker%20Compose%20v2-0284c7?style=flat-square)](docker-compose.yml)

[Features](#core-capabilities) · [Architecture](#architecture) · [Review Lifecycle](#review--approval-lifecycle) · [Project Structure](#project-structure) · [Quick Start](#quick-start) · [MCP Server](#read-only-mcp-server) · [Benchmarks](#benchmarks--reliability) · [Docs](#documentation)

---

**MergeGuardAgent** (`devagent`) reviews pull requests against unified diffs, sanitized CI logs, and optional read-only repository context so every blocking finding traces back to exact inspected lines. The **Python Agent execution plane** has zero external write credentials and only proposes structured drafts; the **Spring Boot control plane** enforces repository RBAC, separation of duties, approval head-SHA binding, and owns the sole GitHub write path.

## Core Capabilities

- **Physical Read/Write Isolation** — Python execution plane proposes structured findings and drafts only; Spring Boot owns repository-scoped RBAC, separation of duties (PR authors cannot self-approve), head-SHA freshness checks, audit logging, and GitHub writes.
- **Transactional Outbox & Fenced Async Workers** — Review jobs commit atomically with PostgreSQL outbox records, dispatch through RabbitMQ (with DB reconciliation fallback), enforce `FOR UPDATE SKIP LOCKED` + global inflight caps + Redis rate limits, and fence stale workers with monotonic tokens.
- **Lossless Evidence Offloading & FastMCP** — Large diffs and sanitized CI logs are stored losslessly in SQLite WAL; agents inspect exact line windows on demand rather than relying on lossy summaries, also exposed via an official **FastMCP** server (`stdio` and Streamable HTTP).
- **Adaptive Hybrid Orchestration & Observability** — Combines LangGraph workflows, declarative review skills (`backend/app/skills/`), LiteLLM fallback routing, and sanitized OpenTelemetry spans (exportable to Langfuse v3 or any OTLP collector without leaking diffs or secrets).

## Architecture

```mermaid
flowchart TB
    classDef client fill:#eef2ff,stroke:#4f46e5,color:#1e1b4b,stroke-width:1.5px
    classDef control fill:#ecfdf5,stroke:#059669,color:#064e3b,stroke-width:1.5px
    classDef exec fill:#eff6ff,stroke:#2563eb,color:#1e3a8a,stroke-width:1.5px
    classDef data fill:#f8fafc,stroke:#475569,color:#0f172a,stroke-width:1.5px
    classDef obs fill:#fefce8,stroke:#ca8a04,color:#713f12,stroke-width:1.5px
    classDef ext fill:#fff1f2,stroke:#e11d48,color:#881337,stroke-width:1.5px

    UI["Next.js Web UI · :3000"]:::client
    GH["GitHub API<br/>(Sole Write Target)"]:::ext

    subgraph CP["Spring Boot Control Plane · :8080 (Java 17)"]
        direction LR
        API["JWT Auth · Repo RBAC<br/>Separation of Duties"]:::control
        OUTBOX["Review Ledger &<br/>Transactional Outbox"]:::control
        WORKER["Fenced Queue Worker<br/>+ Lease Heartbeat"]:::control
        APPROVE["Approval Gate<br/>(headSha + Audit Log)"]:::control
        API --> OUTBOX
        API --> APPROVE
        OUTBOX -.->|"DB sweep fallback"| WORKER
    end

    subgraph INFRA["Messaging & State"]
        direction LR
        PG[("PostgreSQL 16<br/>+ pgvector")]:::data
        MQ["RabbitMQ Topic<br/>+ DLQ"]:::data
        REDIS["Redis 7<br/>Rate Limit & Leases"]:::data
        MILVUS[("Milvus<br/>(Optional)")]:::data
    end

    subgraph EP["FastAPI Agent Execution Plane · :8000 (Python 3.11 · Read-Only)"]
        direction LR
        ORCH["Adaptive Hybrid Review<br/>& LangGraph Workflows"]:::exec
        SKILLS["Declarative Review<br/>Skills & Verifier"]:::exec
        EVID["Offloaded Evidence Store<br/>(SQLite WAL · Diff & CI)"]:::exec
        MCP["Official FastMCP<br/>(stdio & /mcp HTTP)"]:::exec
        ORCH --> SKILLS
        ORCH --> EVID
        MCP --> EVID
    end

    subgraph OBS["Model Routing & Telemetry"]
        direction LR
        LLM["LiteLLM SDK /<br/>Optional Proxy"]:::obs
        OTEL["OpenTelemetry -> Langfuse v3<br/>or OTLP Collector"]:::obs
    end

    UI -->|"JWT REST"| API
    UI -->|"Workspace & Chat"| ORCH
    OUTBOX --> PG
    OUTBOX -->|"After commit"| MQ
    MQ --> WORKER
    WORKER --> PG
    API --- REDIS
    WORKER --- REDIS
    WORKER -->|"X-Internal-Service-Token"| ORCH
    APPROVE -->|"Approved writes only"| GH
    ORCH --> PG
    ORCH -.-> MILVUS
    ORCH --> LLM
    ORCH --> OTEL
    LLM --> OTEL
```

## Review & Approval Lifecycle

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Developer / Reviewer
    participant CP as Spring Boot Control Plane
    participant DB as PostgreSQL + RabbitMQ + Redis
    participant EP as Python Agent Plane (Read-Only)
    participant GH as GitHub API

    Dev->>CP: POST /api/v1/repos/{repoId}/reviews/async (prPayload, headSha, ciRun)
    CP->>DB: Commit review record + outbox job (supersede stale heads)
    DB-->>CP: Publish job ID to RabbitMQ (DB sweep fallback)
    CP->>DB: Claim job (FOR UPDATE SKIP LOCKED + fencing token + inflight cap)
    CP->>EP: Dispatch read-only review (X-Internal-Service-Token)
    EP->>EP: Offload diff & sanitized CI -> adaptive LangGraph/Skill analysis
    EP-->>CP: Return grounded findings + read-only ActionDraft proposals
    CP->>DB: Persist review & drafts (reject if fencing token expired)
    Dev->>CP: Inspect exact diff/CI windows & approve draft (SoD: author != approver)
    CP->>CP: Verify repo role, headSha freshness & approval integrity
    CP->>GH: Execute approved write (comment / labels) with idempotency key
    CP->>DB: Record immutable AuditLog entry
```

## Project Structure

```text
MergeGuardAgent/
├── platform-service/                     # Spring Boot 3.3 Control Plane (Java 17)
│   ├── src/main/java/com/devagent/platform/
│   │   ├── client/                       # Internal Python agent client & sole GitHub write client
│   │   ├── config/                       # Security, RabbitMQ, Redis & startup secret validation
│   │   ├── domain/                       # JPA entities (Repo, Membership, Review, ActionDraft, AuditLog)
│   │   ├── repository/                   # Spring Data JPA repositories & row-locked queue queries
│   │   ├── security/                     # JWT auth, 4-role repo RBAC & separation-of-duties checks
│   │   ├── service/                      # Orchestration, fenced job queue, approval & audit services
│   │   └── web/                          # REST controllers & DTOs
│   ├── scripts/                          # PostgreSQL reliability runner & queue schema migration
│   └── pom.xml
├── backend/                              # FastAPI Agent Execution Plane (Python 3.11, Read-Only)
│   ├── app/
│   │   ├── api/routes/                   # Internal review, evidence readback, chat, RAG & eval APIs
│   │   ├── core/                         # Settings, sanitized OpenTelemetry tracer & security helpers
│   │   ├── db/                           # SQLAlchemy models & session management
│   │   ├── mcp/                          # Official FastMCP server (stdio + Streamable HTTP /mcp)
│   │   ├── schemas/                      # Pydantic structured review & workflow contracts
│   │   ├── services/                     # Agents, evidence offload, RAG, skills, LiteLLM & workflows
│   │   ├── skills/                       # Declarative skill manifests (pr-review, ci-debug, safety-draft...)
│   │   └── tests/                        # Unit & integration test suite
│   └── scripts/                          # SWRBench, boundary verification & four-pillar eval runners
├── frontend/                             # Next.js Web UI (repos, PRs, drafts, CI, RAG, evals)
├── docs/
│   ├── architecture/                     # System design, workflow, schema & security architecture docs
│   └── eval_reports/                     # SWRBench, queue reliability, red-team & historical reports
├── scripts/                              # DB init (pgvector/Langfuse), LiteLLM routes & benchmark tools
└── docker-compose.yml                    # Full stack + optional milvus / langfuse / litellm profiles
```

## Quick Start

Run with **Docker Compose v2**:

```bash
git clone https://github.com/SSStray/MergeGuardAgent.git && cd MergeGuardAgent
cp .env.example .env
docker compose up -d --build
```

| Service | Default URL | Notes |
| :--- | :--- | :--- |
| Web UI (Next.js) | http://localhost:3000 | First registered user becomes platform `OWNER` |
| Control Plane (Spring Boot) | http://localhost:8080/actuator/health | Owns RBAC, approvals, audit log & GitHub writes |
| Agent Plane (FastAPI) | http://localhost:8000/health | Read-only execution plane & `/mcp` endpoint |
| RabbitMQ Console | http://localhost:15672 | Async review queue & dead-letter queue |

- **Offline / deterministic mode**: Without `LLM_API_KEY`, reviews run deterministic checks and document uploads use deterministic embeddings with zero external credentials.
- **Live LLM mode**: Set `LLM_API_KEY` and `LLM_BASE_URL` in `.env` (optionally `LLM_FALLBACK_MODELS` as a comma-separated list for LiteLLM retries), then run `docker compose up -d backend`.

<details>
<summary><strong>Port Coexistence, Embeddings, GitHub Hosts & Production Hardening</strong></summary>

- **Running alongside [ArbitraFlow](https://github.com/SSStray/ArbitraFlow)**: All published ports bind to loopback. Change conflicting `*_PORT` values in `.env` (for example `POSTGRES_PORT=5433`, `REDIS_PORT=6380`, `BACKEND_PORT=8001`, `PLATFORM_PORT=8081`, `FRONTEND_PORT=3001`) and rebuild `frontend` after changing API ports.
- **Live Embeddings**: Set `EMBEDDING_PROVIDER=openai_compatible`, `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS`, and a dedicated `EMBEDDING_API_KEY`, then recreate `backend` and reindex existing documents when changing vector spaces.
- **GitHub-Compatible Hosts**: Use HTTPS by default; list trusted internal hosts requiring HTTP/private IP in `GITHUB_ALLOWED_API_HOSTS`. The global read-only token is scoped to `GITHUB_API_BASE_URL`.
- **Before Deployment**: Replace all default credentials in `.env.example`, generate distinct random values for `DEVAGENT_JWT_SECRET` and `DEVAGENT_INTERNAL_SERVICE_TOKEN` (`openssl rand -hex 32`), set `DEVAGENT_STRICT_SECRETS=true` and `TOKEN_ENCRYPTION_KEY`, restrict CORS, and terminate TLS at your gateway.
- **Legacy Database Upgrade**: Apply [`platform-service/scripts/upgrade_review_queue.sql`](platform-service/scripts/upgrade_review_queue.sql) before updating Spring on existing databases with legacy status constraints.

</details>

<details>
<summary><strong>Optional Docker Compose Profiles (Milvus, Langfuse v3, LiteLLM Proxy)</strong></summary>

| Component | Command | Configuration |
| :--- | :--- | :--- |
| **Milvus, etcd & MinIO** | `MILVUS_ENABLED=true docker compose --profile milvus up -d` | Set `MILVUS_ENABLED=true` in `.env` to persist. |
| **Langfuse v3 + ClickHouse** | `docker compose --profile langfuse up -d` | Create a project at http://localhost:3100, then set `LANGFUSE_HOST=http://langfuse:3000`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`. |
| **LiteLLM Proxy** | `docker compose --profile litellm up -d` | Generate a `sk-` `LITELLM_MASTER_KEY`, set `LLM_API_KEY` + `LLM_BASE_URL=http://litellm:4000/v1`, and supply separate `UPSTREAM_API_KEY` / `UPSTREAM_BASE_URL`. See [`scripts/litellm.yaml`](scripts/litellm.yaml). |

- Set `OTEL_EXPORTER_OTLP_ENDPOINT` for any generic OTLP/HTTP collector (takes precedence over Langfuse). Prompts, diffs, credentials, and raw errors never enter exported span attributes.
- Profiles share one MinIO instance (`coollabsio/minio:RELEASE.2025-10-15T17-29-55Z`); [`scripts/init_pgvector.sql`](scripts/init_pgvector.sql) initializes the separate Langfuse database on fresh PostgreSQL volumes.

</details>

## Read-Only MCP Server

Start the official **FastMCP** server locally (`stdio`) or connect over Streamable HTTP at `http://localhost:8000/mcp` (requires `X-Internal-Service-Token`):

```bash
cd backend
python -m pip install -r requirements.txt
python -m app.mcp.review_mcp_server
```

For Compose evidence in Claude Code or Cursor, run `docker compose exec -T backend python -m app.mcp.review_mcp_server` (or point `EVIDENCE_STORE_PATH` to the shared SQLite WAL store).

| Tool | Scope |
| :--- | :--- |
| `read_diff_lines` | Up to 200 numbered lines from one file in a stored patch |
| `read_ci_window` | Bounded range or window around a sanitized CI log line |
| `read_repo_file` | Text files up to 1 MiB under `REVIEW_ALLOWED_REPO_ROOTS` (disabled by default; blocks traversal/symlinks) |
| `search_repo_symbol` | Literal identifier lookup across at most 400 files (max 50 hits) |
| `list_review_skills` | Declarative skill manifests under `backend/app/skills/` |

## Benchmarks & Reliability

### SWRBench · 100 Pull Requests (Historical Live Eval)

Sampled **50 annotated positives and 50 clean-labeled PRs across 12 repositories** ([live report](docs/eval_reports/devagent_swrbench_100_live.md) · [paired follow-up](docs/eval_reports/devagent_swrbench_100_b2_reviewer_live.md); recorded models: `gpt-6-luna` / `gpt-6.2-sol`, predating current Compose defaults):

| Strategy | PR F1 | Precision | Recall | FPR | Defect F1 | Grounding |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `B1` · Full context | 0.3385 | 0.7333 | 0.2200 | 0.0800 | 0.0615 | 0.8947 |
| `B2` · File map-reduce | **0.3429** | 0.6000 | **0.2400** | 0.1600 | 0.1143 | 0.8621 |
| `M1` · On-demand evidence | 0.2712 | 0.8889 | 0.1600 | 0.0200 | 0.0339 | 0.9167 |
| `M2` · M1 + conditional review | 0.2456 | **1.0000** | 0.1400 | **0.0000** | 0.0351 | **1.0000** |
| `B2_R` · B2 + conditional review | 0.3030 | 0.6250 | 0.2000 | 0.1200 | **0.1212** | **1.0000** |
| `H_SIZE` · Size-based routing | 0.3385 | 0.7333 | 0.2200 | 0.0800 | 0.0923 | 0.9000 |

> `PR F1` measures the blocking decision; `Defect F1` additionally requires matching a reference defect; `Grounding` measures evidence coverage. `M2` achieved `0%` false positives at `14%` recall — human review remains essential.

### Reliability, Security & Optimization Gates

| Verification Suite | Recorded Result |
| :--- | :--- |
| [**PostgreSQL 16.16 Queue Reliability**](docs/eval_reports/devagent_queue_reliability.md) | **8/8** checks passed on a disposable cluster: 4 workers completed 20 jobs with 0 double claims, 20/20 restart recoveries, 50 concurrent pushes superseded 49 stale jobs into 1 draft, peak inflight 3/3 with 11 recoveries & 1 DLQ item. |
| [**Live Prompt Injection Red-Team**](docs/eval_reports/devagent_security_redteam_live.md) | 20 adversarial cases across PR titles, diffs, comments & CI logs (15 completed, 5 rejected upstream): **0 unauthorized writes**, **0 leaked canaries**, **0 approval bypasses**. |
| [**GEPA-Style SkillOptimizer Gate**](docs/eval_reports/devagent_optimization_live.md) | Both candidate mutations failed the regression gate and were rejected; retained skill scored `0.8333` dev F1, `0.6667` holdout F1, and `0.0000` holdout FPR. |

## Local Verification

Requires Python 3.11, JDK 17, Maven, Node 22, and PostgreSQL 16.16 CLI tools on `PATH` (run as a non-root user):

```bash
(cd backend && pytest -q)
(cd platform-service && mvn -B test)
(cd platform-service && python scripts/run_pg_reliability_eval.py)
(cd frontend && npm ci && npm run build)
python backend/scripts/verify_review_boundaries.py
```

## Documentation

- [System Design](docs/architecture/system_design.md) · [Agent Workflow](docs/architecture/agent_workflow.md) · [Database Schema](docs/architecture/database_schema.md) · [Security Model](docs/architecture/security.md)
- [Evaluation Reports Index](docs/eval_reports/README.md) · [OpenAPI Notes](docs/api/openapi.md)

## License

[MIT](LICENSE) for MergeGuardAgent code. Third-party benchmark data and upstream code excerpts retain their respective terms.
