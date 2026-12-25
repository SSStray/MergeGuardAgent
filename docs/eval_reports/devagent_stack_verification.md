# DevAgent stack verification

The 2026-12-24 verification used Python 3.11, Java 17, Maven, PostgreSQL 16.16 and Node 22.22.3. Docker and GPU workloads were excluded. The [live benchmark tables](../../README.md#benchmarks-and-reliability) come from the saved evaluations.

## Command results

Run the commands in the directories shown with the corresponding runtimes on PATH. These are the final summary lines, with build progress and machine-specific details omitted.

### Backend

`pytest -q`

```text
326 passed in 16.81s
```

### Spring H2 and broker mocks

`mvn -B test`

```text
[INFO] Tests run: 38, Failures: 0, Errors: 0, Skipped: 0
[INFO] BUILD SUCCESS
[INFO] Total time:  25.820 s
```

### PostgreSQL reliability

`python scripts/run_pg_reliability_eval.py`

```text
[INFO] Tests run: 8, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: 15.14 s -- in com.devagent.platform.ReviewQueuePostgresIT
[INFO] Tests run: 8, Failures: 0, Errors: 0, Skipped: 0
[INFO] BUILD SUCCESS
[INFO] Total time:  16.724 s
server stopped
```

### Frontend

`npm ci && npm run build`

```text
> devagent-frontend@0.1.0 build
> next build
   ▲ Next.js 15.5.31
 ✓ Compiled successfully in 2.3s
 ✓ Generating static pages (17/17)
+ First Load JS shared by all             103 kB
```

## Additional checks

- A separate Python environment resolved and installed 156 compatible packages from the default requirements. The publication copy used the environment template and these packages. Two tests had depended on a developer machine enabling Milvus. Their fake store now explicitly enables the feature for those tests. The clean copy passed all 326 cases.
- The SDK initialized over stdio and both HTTP endpoint forms across repeated lifespans. A local OpenAI-compatible test server received one request for a 400 response. A 429 followed by a 500 exercised LiteLLM fallback routing. Both the preinstalled and newly resolved SDK versions passed.
- A local end-to-end check used a packaged Spring Boot JAR, Uvicorn, PostgreSQL polling, a randomly generated shared token and deterministic reviews. It covered registration, repository creation, authenticated asynchronous submission, evidence readback and deduplication.

```text
health ok
health UP
async review COMPLETED
evidence readback main.py:1-1
same-head deduplication OK
```

- YAML parsing and the Compose schema validated 13 services. The 12 published ports were unique. Both planes use the same service-token substitution. No legacy container names were present.
- The Git ignore check excluded private material, runtime databases, local environments, raw caches, checkpoints and build outputs. The source scan checked 172 runtime files for credential and benchmark markers. Synthetic credential examples in historical benchmark data are test inputs.
- RabbitMQ, Redis and exporter behavior used mocks or in-memory tests. The image builds, live broker delivery, hosted model calls, optional profiles and pgvector extension installation were outside this run.

## File inventory

### Repository and deployment

- [`.env.example`](../../.env.example)
- [`.gitignore`](../../.gitignore)
- [`LICENSE`](../../LICENSE)
- [`README.md`](../../README.md)
- [`docker-compose.yml`](../../docker-compose.yml)

### Agent plane

- [`backend/.dockerignore`](../../backend/.dockerignore)
- [`backend/Dockerfile`](../../backend/Dockerfile)
- [`backend/app/core/config.py`](../../backend/app/core/config.py)
- [`backend/app/core/tracing.py`](../../backend/app/core/tracing.py)
- [`backend/app/main.py`](../../backend/app/main.py)
- [`backend/app/mcp/review_mcp_server.py`](../../backend/app/mcp/review_mcp_server.py)
- [`backend/app/services/agents/review_pipeline.py`](../../backend/app/services/agents/review_pipeline.py)
- [`backend/app/services/agents/review_strategy.py`](../../backend/app/services/agents/review_strategy.py)
- [`backend/app/services/evals/datasets/code_review_cases.json`](../../backend/app/services/evals/datasets/code_review_cases.json)
- [`backend/app/services/evals/datasets/code_review_v4_cases.json`](../../backend/app/services/evals/datasets/code_review_v4_cases.json)
- [`backend/app/services/evidence_offload.py`](../../backend/app/services/evidence_offload.py)
- [`backend/app/services/llm/client.py`](../../backend/app/services/llm/client.py)
- [`backend/app/services/tools/repo_context.py`](../../backend/app/services/tools/repo_context.py)
- [`backend/app/tests/conftest.py`](../../backend/app/tests/conftest.py)
- [`backend/app/tests/test_conversation_deletion.py`](../../backend/app/tests/test_conversation_deletion.py)
- [`backend/app/tests/test_production_stack.py`](../../backend/app/tests/test_production_stack.py)
- [`backend/app/tests/test_rag_source_policy.py`](../../backend/app/tests/test_rag_source_policy.py)
- [`backend/app/tests/test_repo_deletion.py`](../../backend/app/tests/test_repo_deletion.py)
- [`backend/app/tests/test_skill_registry.py`](../../backend/app/tests/test_skill_registry.py)
- [`backend/pytest.ini`](../../backend/pytest.ini)
- [`backend/requirements.txt`](../../backend/requirements.txt)
- [`backend/scripts/verify_review_boundaries.py`](../../backend/scripts/verify_review_boundaries.py)

### Saved verification

- [`docs/eval_reports/devagent_queue_reliability.json`](../../docs/eval_reports/devagent_queue_reliability.json)
- [`docs/eval_reports/devagent_queue_reliability.md`](../../docs/eval_reports/devagent_queue_reliability.md)
- [`docs/eval_reports/devagent_verification.md`](../../docs/eval_reports/devagent_verification.md)
- [`docs/eval_reports/devagent_stack_verification.md`](../../docs/eval_reports/devagent_stack_verification.md)

### Web interface

- [`frontend/.dockerignore`](../../frontend/.dockerignore)
- [`frontend/Dockerfile`](../../frontend/Dockerfile)
- [`frontend/app/action-drafts/page.tsx`](../../frontend/app/action-drafts/page.tsx)
- [`frontend/app/layout.tsx`](../../frontend/app/layout.tsx)
- [`frontend/app/page.tsx`](../../frontend/app/page.tsx)
- [`frontend/app/rag/page.tsx`](../../frontend/app/rag/page.tsx)
- [`frontend/app/repos/page.tsx`](../../frontend/app/repos/page.tsx)
- [`frontend/components/layout/app-shell.tsx`](../../frontend/components/layout/app-shell.tsx)
- [`frontend/components/ui/card.tsx`](../../frontend/components/ui/card.tsx)
- [`frontend/next-env.d.ts`](../../frontend/next-env.d.ts)
- [`frontend/package-lock.json`](../../frontend/package-lock.json)
- [`frontend/package.json`](../../frontend/package.json)

### Control plane

- [`platform-service/.dockerignore`](../../platform-service/.dockerignore)
- [`platform-service/Dockerfile`](../../platform-service/Dockerfile)
- [`platform-service/pom.xml`](../../platform-service/pom.xml)
- [`platform-service/scripts/run_pg_reliability_eval.py`](../../platform-service/scripts/run_pg_reliability_eval.py)
- [`platform-service/src/main/java/com/devagent/platform/config/RabbitReviewJobConfig.java`](../../platform-service/src/main/java/com/devagent/platform/config/RabbitReviewJobConfig.java)
- [`platform-service/src/main/java/com/devagent/platform/config/SecurityConfig.java`](../../platform-service/src/main/java/com/devagent/platform/config/SecurityConfig.java)
- [`platform-service/src/main/java/com/devagent/platform/config/SecurityStartupValidator.java`](../../platform-service/src/main/java/com/devagent/platform/config/SecurityStartupValidator.java)
- [`platform-service/src/main/java/com/devagent/platform/service/RabbitReviewJobConsumer.java`](../../platform-service/src/main/java/com/devagent/platform/service/RabbitReviewJobConsumer.java)
- [`platform-service/src/main/java/com/devagent/platform/service/RabbitReviewJobDispatcher.java`](../../platform-service/src/main/java/com/devagent/platform/service/RabbitReviewJobDispatcher.java)
- [`platform-service/src/main/java/com/devagent/platform/service/RedisRateLimitGuard.java`](../../platform-service/src/main/java/com/devagent/platform/service/RedisRateLimitGuard.java)
- [`platform-service/src/main/java/com/devagent/platform/service/ReviewJobDispatcher.java`](../../platform-service/src/main/java/com/devagent/platform/service/ReviewJobDispatcher.java)
- [`platform-service/src/main/java/com/devagent/platform/service/ReviewJobQueueService.java`](../../platform-service/src/main/java/com/devagent/platform/service/ReviewJobQueueService.java)
- [`platform-service/src/main/java/com/devagent/platform/service/ReviewJobWorker.java`](../../platform-service/src/main/java/com/devagent/platform/service/ReviewJobWorker.java)
- [`platform-service/src/main/java/com/devagent/platform/service/ReviewOrchestrationService.java`](../../platform-service/src/main/java/com/devagent/platform/service/ReviewOrchestrationService.java)
- [`platform-service/src/main/resources/application.yml`](../../platform-service/src/main/resources/application.yml)
- [`platform-service/src/test/java/com/devagent/platform/RabbitMqAndRedisIntegrationTest.java`](../../platform-service/src/test/java/com/devagent/platform/RabbitMqAndRedisIntegrationTest.java)

### Initialization and fixtures

- [`scripts/build_benchmark_100.py`](../../scripts/build_benchmark_100.py)
- [`scripts/build_code_review_v4_120.py`](../../scripts/build_code_review_v4_120.py)
- [`scripts/init_pgvector.sql`](../../scripts/init_pgvector.sql)
- [`scripts/litellm.yaml`](../../scripts/litellm.yaml)

