# DevAgent verification and deployment

## Results

| Check | Outcome |
|---|---|
| Python unit and integration suite | 288 passed with outbound sockets disabled |
| Java 17 and H2 | 31 passed, including HTTP 403 and 409, rollback, the four-role matrix and 20 Python replays |
| [PostgreSQL 16.16](devagent_queue_reliability.md) | 8 passed on a disposable cluster with the schema migration applied |
| [Injection suite](devagent_security_redteam.md) | 20 cases, zero unauthorized writes, credential canary leaks or approval bypasses |
| [Architecture comparison](devagent_architectures_offline.md) | Four modes on the same 40 held-out PRs, with paired exact tests |
| [Optimization](devagent_optimization_offline.md) | The scripted patch gave no F1 or Pareto gain. The gate retained [v0.1.0](skills_offline/v0.1.0.md) |
| [Live preflight](devagent_live_preflight.md) | HTTP 429 after six execution-model attempts. The configured provider reported exhausted quota |

The offline client can see only the same messages as a provider. Its generic code checks and scripted reflection exercise routing and scoring. Model accuracy, provider latency, cache behavior and optimization gains remain unmeasured. The tiny simulated sample cannot establish a production ranking. The restart experiment abandons claims and interrupts a baseline executor while PostgreSQL remains running.

## Reproduce

From the project root, use the specified CPU environment. Running the offline CLI refreshes the fixtures consumed by Java.

```bash
PY=python
(cd backend && "$PY" -m pytest app/tests -q)
"$PY" backend/scripts/verify_review_boundaries.py
"$PY" backend/scripts/run_devagent_four_pillar_eval.py --mode offline
(cd platform-service && mvn test)
"$PY" platform-service/scripts/run_pg_reliability_eval.py
```

The source scan checks deployed Python and Java code, configuration and Skills for credential patterns and evaluation markers. The datasets, test doubles, test fixtures and label-aware scoring code are separate. The scan cannot prove the absence of every possible secret or semantic shortcut.

Set `LLM_API_KEY` and `LLM_BASE_URL` through private environment configuration. Use an endpoint that serves both models. The live CLI checks each provider configuration before running scored cases. An exhausted or failed provider aborts the run. No offline result is substituted.

```bash
LLM_MODEL=gpt-6-luna REFLECTION_LLM_MODEL=gpt-6.2-sol \
  "$PY" backend/scripts/run_devagent_four_pillar_eval.py --mode live --rounds 1 --concurrency 4
```

## Experiment design

The [generator](../../backend/scripts/build_review_v5.py) ranks the source cases by a fixed SHA-256 ordering within each stratum. It preserves the original 80 selected payloads and adds 20 multi-module changes with eight to ten files and unit logs. The new cases include 12 cross-file security, contract or logic defects and eight controls. The [fingerprint](../../backend/app/services/evals/datasets/code_review_v5_100_cases.sha256) covers the complete serialized dataset including split membership.

| Partition | Original positive / clean | Multi-module positive / clean | Total |
|---|---:|---:|---:|
| Development | 27 / 21 | 7 / 5 | 60 |
| Holdout | 17 / 15 | 5 / 3 | 40 |

The four modes share a 2,400-token evidence budget. Parallel agents divide it across their scopes. Total prompt usage also includes instructions, indexes, accumulated readbacks, synthesis, review and repair. Every held-out PR triggered adaptive fan-out in this dataset. Unit tests cover smaller changes and each complexity boundary.

Only development failures supply reflection data. Each candidate changes one Markdown section. Greedy selection and the regression gate see the same candidate pool. After selection, each distinct frozen Skill receives one held-out evaluation. The architecture comparison reuses the baseline adaptive results. An accepted candidate is written to the mode-specific report directory as `v0.2.0.md`. It never updates production automatically.

## Service rollout

- For existing PostgreSQL deployments, drain the old in-memory workers and apply [upgrade_review_queue.sql](../../platform-service/scripts/upgrade_review_queue.sql) before starting the new service. Existing requests lost before migration have no stored payload to replay. The migration assumes Hibernate's default PostgreSQL constraint names. Fresh installations can use the existing Hibernate schema setup.
- Configure a persistent PostgreSQL data source in production. H2 remains the local test default. Set the same global cap on each instance. Worker count is per process. The database serializes capacity reservation, then each worker calls the engine outside the transaction. Lease recovery can repeat an engine call. Fencing protects review and draft commits.
- Use matching private values for Python `INTERNAL_SERVICE_TOKEN` and Java `DEVAGENT_INTERNAL_SERVICE_TOKEN`. Set a persistent `DEVAGENT_JWT_SECRET` and enable strict production secret validation. The local JWT fallback is random per process. Set `TOKEN_ENCRYPTION_KEY` for stored repository tokens.
- Supply authoritative PR numbers, author logins and head SHAs. The services use submitted metadata and the latest stored head. They do not independently fetch GitHub identity or head state. Legacy submissions with missing metadata cannot provide those checks. Once a PR has a recorded head, submissions without a head are rejected.

## File inventory

| Area | Added or updated files |
|---|---|
| Settings and internal API | `.env.example`, `backend/app/core/{config,security}.py`, `backend/app/api/routes/review_engine.py` |
| Review execution under `backend/app/services` | `agents/{review_pipeline,review_strategy}.py`, `llm/client.py`, `structured_repair.py` |
| Evaluation under `backend/app/services/evals` | `skill_optimizer.py`, `datasets/code_review_v5_100_cases.{json,sha256}` |
| Python tools and tests | `backend/scripts/{build_review_v5,review_fixtures,run_devagent_four_pillar_eval,verify_review_boundaries}.py`, `backend/app/tests/{conftest,test_code_review_pipeline,test_four_pillars}.py` |
| Java services | `ReviewOrchestrationService.java`, `ReviewJobQueueService.java`, `ReviewJobWorker.java`, `ActionDraftService.java`, `AuditService.java` |
| Java domain | `ReviewJobEntity.java`, `ReviewJobStatus.java`, `ReviewRecord.java`, `ReviewStatus.java`, `ActionDraftEntity.java`, `DraftStatus.java` |
| Java storage and configuration | `{ActionDraft,ReviewJob,ReviewRecord}Repository.java`, `AgentEngineClient.java`, `ReviewController.java`, `JwtService.java`, `application.yml`. Removed `AsyncReviewConfig.java` |
| PostgreSQL and Java tests | `platform-service/scripts/{upgrade_review_queue.sql,run_pg_reliability_eval.py}`, `GovernanceTest.java`, `ReviewLifecycleAndAsyncTest.java`, `ReviewQueuePostgresIT.java`, `injection-replays.json` |
| Reports under `docs/eval_reports` | `devagent_{architectures_offline,optimization_offline,queue_reliability,security_redteam,live_preflight}.{json,md}`, `skills_offline/v0.1.0.md`, `devagent_verification.md` |
