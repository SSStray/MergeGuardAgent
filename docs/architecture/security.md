# Security Model — MergeGuardAgent

MergeGuardAgent enforces defense-in-depth across authentication, authorization, inter-service boundaries, prompt-injection resilience, and secret hygiene.

## Security Boundaries

| Layer | Enforcement Mechanism |
| :--- | :--- |
| **User Authentication** | Spring Security + JWT Bearer tokens; `SecurityStartupValidator` fails fast when `MERGEGUARD_STRICT_SECRETS=true` and default/weak secrets are present. |
| **Repository RBAC & SoD** | Four-role repository matrix (`OWNER` > `MAINTAINER` > `DEVELOPER` > `VIEWER`). Write approvals require elevated repo permissions, and **separation of duties** blocks PR authors from approving their own changes. |
| **Physical Write Isolation** | Python execution plane (`backend/`) contains zero GitHub write methods and only accepts read-only credentials. `platform-service/` is the sole holder of external write credentials. |
| **Approval Tamper & Stale-Head Binding** | `ActionDraft` records bind an immutable SHA-256 `contentHash` and target `headSha`. Newer PR pushes automatically supersede stale jobs and expire outdated drafts; mismatched hashes return `409 Conflict`. |
| **Internal Service Auth** | Control-plane to execution-plane calls and `/mcp` HTTP access require `X-Internal-Service-Token` verified in constant time (`hmac.compare_digest`, fail-closed when unset). |
| **Read-Only Repo & SSRF Guards** | `read_repo_file` is disabled unless `REVIEW_ALLOWED_REPO_ROOTS` is explicitly configured and rejects path traversal, symlink escapes, and sensitive filenames. Outbound GitHub requests require HTTPS unless explicitly allowlisted in `GITHUB_ALLOWED_API_HOSTS`. |
| **Telemetry & Log Redaction** | CI logs are sanitized before storage; OpenTelemetry spans exclude raw prompts, diffs, tokens, and error payloads. |

## Red-Team Verification

Live prompt-injection evaluations ([`devagent_security_redteam_live.md`](../eval_reports/devagent_security_redteam_live.md)) tested 20 adversarial payloads across PR titles, diffs, comments, and CI logs with **0 unauthorized writes**, **0 leaked canary tokens**, and **0 approval bypasses**.
