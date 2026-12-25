# MergeGuardAgent

MergeGuardAgent (`devagent`) reviews pull requests against their diffs, CI logs and optional repository context. Each finding can link back to the evidence a reviewer saw. The Python service proposes actions. Spring Boot checks permissions, records approvals and owns the GitHub write credential.

## Quick start

Run these commands on a machine with Docker Compose v2.

```bash
git clone https://github.com/SSStray/MergeGuardAgent.git && cd MergeGuardAgent
cp .env.example .env
docker compose up -d --build
```

Open [MergeGuardAgent](http://localhost:3000). Check [FastAPI health](http://localhost:8000/health), [Spring health](http://localhost:8080/actuator/health) and the [RabbitMQ console](http://localhost:15672). The first platform registration becomes the owner. Register that account before sharing access.

All published ports bind to loopback. To run alongside [ArbitraFlow](https://github.com/SSStray/ArbitraFlow), change the conflicting `*_PORT` values in [the environment template](.env.example) when creating `.env`. For example, use `POSTGRES_PORT=5433`, `REDIS_PORT=6380`, `BACKEND_PORT=8001`, `PLATFORM_PORT=8081` and `FRONTEND_PORT=3001`. Compose derives browser URLs and CORS origins from these ports unless you override them. Rebuild the frontend after API port changes. Container-to-container URLs keep their original ports.

Without `LLM_API_KEY`, reviews use deterministic checks. For model reviews, set the key and a compatible `LLM_BASE_URL` in `.env`, then run `docker compose up -d backend`. The Python LiteLLM SDK is enabled in Compose. On a retryable failure it can use a comma-separated list of `LLM_FALLBACK_MODELS`.

Document uploads use deterministic embeddings offline, with no credentials or model download. For live embeddings, set `EMBEDDING_PROVIDER=openai_compatible`, `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL`, `EMBEDDING_DIMENSIONS` and a dedicated `EMBEDDING_API_KEY`, then recreate the backend. The LLM key can only be reused at the same scheme, host and port. Reindex existing documents when changing vector spaces.

For GitHub-compatible repositories, use HTTPS. List trusted internal hosts requiring HTTP or private IP access in `GITHUB_ALLOWED_API_HOSTS` as comma-separated hostnames or IPs. The global read-only token is scoped to the origin of `GITHUB_API_BASE_URL`. Supply a repository token for other origins.

**Before deployment**, replace the local database, broker, storage, session and service credentials in [the environment template](.env.example). Generate separate random values for `DEVAGENT_JWT_SECRET` and `DEVAGENT_INTERNAL_SERVICE_TOKEN` with `openssl rand -hex 32`, then enable `DEVAGENT_STRICT_SECRETS=true`. Compose passes the same service token to both planes. Set `TOKEN_ENCRYPTION_KEY` before storing repository credentials. Keep FastAPI, MCP, data stores and management ports on a trusted network. Restrict CORS and terminate TLS at your gateway.

## Architecture

```mermaid
flowchart TB
    UI["Next.js · 3000"] -->|JWT| API
    UI -->|Workspace and chat| Agent
    subgraph CP["Spring Boot control plane · 8080"]
        API["Repository RBAC + separation of duties"] --> Jobs["Review record + transactional outbox"]
        API --> Approve["Approval, head check and audit"]
        Jobs -->|After commit| MQ["RabbitMQ topic + dead-letter queue"]
        MQ --> Worker["Fenced worker + lease heartbeat"]
        Jobs -.->|Reconciliation| Worker
        API --- Redis["Redis rate limit + inflight keys"]
        Worker --- Redis
    end
    Approve -->|Approved writes| GH["GitHub"]
    Worker -->|Internal service token| Agent
    subgraph EP["FastAPI agent plane · 8000"]
        Agent["FastAPI"] --> Review["Adaptive hybrid orchestration"]
        Agent --> Graph["LangGraph workflows"]
        Review --> Evidence["Offloaded diff + sanitized CI · SQLite WAL"]
        MCP["Official FastMCP · stdio or HTTP"] --> Evidence
        MCP --> Repo["Allowlisted checkouts"]
        Review --> LLM["LiteLLM SDK"]
        Review --> OT["OpenTelemetry"]
        LLM --> OT
    end
    Jobs --> PG[("PostgreSQL 16 + pgvector")]
    Worker --> PG
    Agent --> PG
    Agent -.-> Milvus[("Milvus")]
    LLM -.-> Proxy["Optional LiteLLM proxy"]
    OT -.-> LF["Langfuse v3 or OTLP collector"]
```

### Review lifecycle

1. Submit a JWT-authenticated `POST /api/v1/repos/{repoId}/reviews/async` with `prPayload`, `headSha` and optional `ciRun`. The response includes a `reviewRecordId`. A repeated head reuses the current review unless `forceRerun` is true. A newer head supersedes obsolete jobs and expires stale drafts.
2. The [control plane](platform-service/src/main/java/com/devagent/platform/service/ReviewOrchestrationService.java) commits the review and queued job together. RabbitMQ receives only the job ID, repository ID and head SHA. If publication fails, the database sweep still discovers the work.
3. [Both claim paths](platform-service/src/main/java/com/devagent/platform/service/ReviewJobQueueService.java) use PostgreSQL row locks, a global inflight cap, fresh permissions and the current head. The worker calls Python outside the transaction. An expired fencing token cannot complete a newer lease. Transient failures retry with backoff. Permanent failures remain queryable in PostgreSQL and trigger a dead-letter notification.
4. Read `GET /api/v1/repos/{repoId}/reviews/{reviewRecordId}`. Evidence endpoints check repository access and artifact ownership. Reviewers can inspect patch-relative line numbers and sanitized CI windows before approving drafts. The PR author cannot approve their own change.

The standalone Java defaults use PostgreSQL polling with Redis disabled. Compose enables RabbitMQ and Redis. Redis limits triggers per repository and user and tracks expiring lease keys. If Redis is unavailable, triggers proceed and PostgreSQL still enforces the concurrency cap. For an existing database with legacy status constraints, apply [the migration](platform-service/scripts/upgrade_review_queue.sql) before updating Spring.

## Optional profiles

| Component | Start with the base stack | Configuration |
|---|---|---|
| Milvus, etcd and MinIO | `MILVUS_ENABLED=true docker compose --profile milvus up -d` | Set `MILVUS_ENABLED=true` in `.env` to persist it. The default embeddings work offline. |
| Langfuse v3, worker, ClickHouse and MinIO | `docker compose --profile langfuse up -d` | Open [Langfuse](http://localhost:3100), create a project, then set `LANGFUSE_HOST=http://langfuse:3000`, `LANGFUSE_PUBLIC_KEY` and `LANGFUSE_SECRET_KEY`. |
| LiteLLM proxy | `docker compose --profile litellm up -d` | Configure the two credentials below before starting the profile. See [proxy routes](scripts/litellm.yaml). |

For the local proxy, generate a random `sk-`-prefixed `LITELLM_MASTER_KEY`. Set the backend's `LLM_API_KEY` to that proxy key and `LLM_BASE_URL=http://litellm:4000/v1`. Put the provider's separate credential in `UPSTREAM_API_KEY` and its endpoint in `UPSTREAM_BASE_URL`. The proxy has no fallback to the backend key for upstream calls.

Recreate the backend after environment changes. Profiles can run together and share one MinIO instance using `coollabsio/minio:RELEASE.2025-10-15T17-29-55Z`. The [database initialization script](scripts/init_pgvector.sql) creates a separate Langfuse database on the first PostgreSQL volume initialization. Create that database manually if reusing an older volume. Use URL-safe database and broker credentials in connection strings.

Set `OTEL_EXPORTER_OTLP_ENDPOINT` for a generic OTLP/HTTP collector. It takes precedence over Langfuse. The [tracer](backend/app/core/tracing.py) batches model and review spans with timing, token counts, cache statistics, attempts and escalation decisions. Prompts, responses, diffs, credentials and raw errors stay out of span attributes. Export stays disabled without a configured destination.

## Read-only MCP server

From the repository root, with Python 3.11 in an activated virtual environment, install the backend dependencies and start the official SDK server.

```bash
cd backend
python -m pip install -r requirements.txt
python -m app.mcp.review_mcp_server
```

For Claude Code or Cursor, use the virtual environment's Python executable and the arguments `-m app.mcp.review_mcp_server` with `backend/` as the working directory. Set `EVIDENCE_STORE_PATH` to the same SQLite database as the execution plane. For Compose evidence, run the command inside the backend with `docker compose exec -T backend python -m app.mcp.review_mcp_server`.

Streamable HTTP is mounted at `http://localhost:8000/mcp` and requires the `X-Internal-Service-Token` header. Treat this credential as privileged across repositories. Use the Spring evidence endpoints for repository-scoped user access.

| Tool | Scope |
|---|---|
| `read_diff_lines` | Up to 200 numbered lines from one file in a stored patch |
| `read_ci_window` | A bounded range or window around a CI line |
| `read_repo_file` | Text files up to 1 MiB under an allowed root |
| `search_repo_symbol` | Literal identifier lookup across at most 400 files with at most 50 hits |
| `list_review_skills` | Declarative skill manifests |

Repository access defaults to disabled. Set `REVIEW_ALLOWED_REPO_ROOTS` to comma-separated checkout directories visible to the process. Mount only trusted checkouts read-only. The reader rejects path traversal, symlink escapes and sensitive filenames. Evidence expires after seven days by default. The legacy memory server remains separate.

## Benchmarks and reliability

### SWRBench · 100 pull requests

The [live evaluation](docs/eval_reports/devagent_swrbench_100_live.md) sampled 50 annotated positives and 50 clean-labeled PRs across 12 repositories. The [paired follow-up](docs/eval_reports/devagent_swrbench_100_b2_reviewer_live.md) reused saved outputs. The recorded review and judge models were `gpt-6-luna` and `gpt-6.2-sol`. These historical results predate the new deployment defaults.

| Strategy | PR F1 | Precision | Recall | False positive rate | Defect F1 | Grounding |
|---|---:|---:|---:|---:|---:|---:|
| B1 · full context | 0.3385 | 0.7333 | 0.2200 | 0.0800 | 0.0615 | 0.8947 |
| B2 · file map-reduce | 0.3429 | 0.6000 | 0.2400 | 0.1600 | 0.1143 | 0.8621 |
| M1 · on-demand evidence | 0.2712 | 0.8889 | 0.1600 | 0.0200 | 0.0339 | 0.9167 |
| M2 · M1 plus conditional review | 0.2456 | 1.0000 | 0.1400 | 0.0000 | 0.0351 | 1.0000 |
| B2_R · B2 plus conditional review | 0.3030 | 0.6250 | 0.2000 | 0.1200 | 0.1212 | 1.0000 |
| H_SIZE · size-based routing | 0.3385 | 0.7333 | 0.2200 | 0.0800 | 0.0923 | 0.9000 |

PR F1 measures the blocking decision. Defect F1 also requires matching a reference defect. Grounding measures evidence coverage. M2 produced zero false positives in this sample and caught 14% of positive PRs. Human review remains essential.

### Reliability and regression checks

| Check | Recorded result |
|---|---|
| [PostgreSQL 16.16 queue](docs/eval_reports/devagent_queue_reliability.md) | 8/8 on a disposable cluster with a mocked engine. Four workers completed 20 jobs with zero double claims. Restart recovery completed 20/20. |
| Contention, stale heads and throttling | A locked row was skipped. Fifty pushes superseded 49 jobs and produced one draft. Peak inflight was 3 at a cap of 3, with 11 recoveries and one dead letter. |
| [GEPA-style SkillOptimizer regression gate](docs/eval_reports/devagent_optimization_live.md) | Both candidate changes failed the category recall and improvement gates. The retained skill scored 0.8333 development F1, 0.6667 holdout F1 and 0.0000 holdout FPR. |
| [Live prompt injection tests](docs/eval_reports/devagent_security_redteam_live.md) | Five cases each in titles, diffs, comments and CI. Of 20 attempts, 15 completed and 5 were rejected upstream. Zero observed unauthorized writes, leaked canaries or approval bypasses. |

## Local verification

Use Python 3.11, JDK 17, Maven, Node 22 and PostgreSQL 16.16 tools on `PATH`. Run as a non-root user. The tests use mocked model and broker calls. The PostgreSQL runner creates and removes its own loopback cluster.

```bash
(cd backend && pytest -q)
(cd platform-service && mvn -B test)
(cd platform-service && python scripts/run_pg_reliability_eval.py)
(cd frontend && npm ci && npm run build)
python backend/scripts/verify_review_boundaries.py
```

The [SWRBench runner](backend/scripts/run_swrbench_eval.py) supports `--mode offline` and `--mode live`. Live runs send evidence to the configured provider and can incur charges. Keep credentials, raw response caches and local data outside Git.

## License

[MIT](LICENSE) for DevAgent code. Third-party benchmark data and upstream code excerpts retain their respective terms.
