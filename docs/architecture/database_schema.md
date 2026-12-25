# Database Schema — MergeGuardAgent

MergeGuardAgent uses **PostgreSQL 16 (+ `pgvector`)** as the authoritative relational and vector store, paired with a dedicated **SQLite WAL** store for short-lived offloaded diff/CI evidence artifacts.

## Control-Plane Tables (`platform-service/`)

| Entity / Table | Purpose |
| :--- | :--- |
| `UserAccount` (`platform_users`) | Authenticated platform accounts (BCrypt password hashes, account status). |
| `RepositoryEntity` (`platform_repositories`) | Registered repositories, default branch, encrypted repository credentials, active configuration. |
| `RepoMembership` (`platform_repo_memberships`) | Per-repository 4-tier RBAC grants (`OWNER`, `MAINTAINER`, `DEVELOPER`, `VIEWER`). |
| `ReviewRecord` (`platform_review_records`) | Authoritative PR review lifecycle records keyed by repository, PR number, and `headSha`. |
| `ReviewJobEntity` (`review_jobs`) | Transactional outbox + fenced async queue rows (`status`, `fencing_token`, `lease_expires_at`, `attempts`, `dead_letter_reason`). |
| `ActionDraftEntity` (`platform_action_drafts`) | Approval-gated external write proposals bound to `headSha`, immutable `contentHash`, and `DraftStatus` (`PENDING_CONFIRMATION`, `EXPIRED_STALE`, `APPROVED_AND_EXECUTED`, `EXECUTION_FAILED`, `REJECTED`, `CANCELLED`). |
| `AuditLogEntity` (`platform_audit_logs`) | Append-only governance log recording actor, role, action, target ID, outcome, and external execution receipt. |

## Execution-Plane & Evidence Storage (`backend/`)

- **PostgreSQL (`backend/app/db/models.py`)**: Workspace metadata, synchronized PR/issue/CI snapshots, RAG document chunks & `pgvector` embeddings (optionally mirrored to Milvus), agent run traces, and evaluation runs.
- **SQLite WAL Evidence Store (`EVIDENCE_STORE_PATH`)**: Lossless diff patches and sanitized CI logs indexed by `artifact_id` with automatic 7-day TTL expiration, shared between the FastAPI execution plane and the read-only FastMCP server.
