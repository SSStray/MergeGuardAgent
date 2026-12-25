#!/usr/bin/env python3
"""Build the 100-case stratified engineering code-review benchmark dataset.

Distribution (100 total = 62 blocking + 38 clean non-blocking):
  - 20 long-diff hidden security & authorization bugs (deep past line 28)
  - 14 business-logic, concurrency & reliability defects (8 deep + 6 visible early)
  - 14 API contract & DB migration breaking changes (9 deep + 5 visible early)
  - 14 CI failure logs (10 deep past line 28 + 4 visible early)
  - 38 clean non-blocking PRs (including 24 on sensitive paths to test FPR)
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _pad_py(n: int = 55, prefix: str = "helper") -> str:
    lines = ["@@ -1,60 +1,70 @@"]
    for i in range(1, n + 1):
        if i % 3 == 1:
            lines.append(f"+def _{prefix}_norm_{i}(val: int) -> int:")
        elif i % 3 == 2:
            lines.append(f"+    return max(0, val + {i})")
        else:
            lines.append("+")
    return "\n".join(lines)


def _pad_java(n: int = 55, label: str = "Audit helper") -> str:
    lines = ["@@ -1,60 +1,70 @@"]
    for i in range(1, n + 1):
        lines.append(f"+    // {label} normalization note {i}")
    return "\n".join(lines)


def _pad_sql(n: int = 55) -> str:
    lines = ["@@ -0,0 +1,62 @@"]
    for i in range(1, n + 1):
        lines.append(f"+-- Schema change note {i}: verified staging backup window")
    return "\n".join(lines)


def _pad_ci(n: int = 55, runner: str = "pytest") -> str:
    lines = [f"Step 1/70: Checkout commit & setup {runner} runner"]
    for i in range(2, n + 1):
        lines.append(f"Step {i}/70: suite_module_{i:02d} PASSED (0.1{i % 9}s)")
    return "\n".join(lines)


def build_cases() -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    # =========================================================================
    # Group A: 20 Long-Diff Hidden Security & Authorization Bugs (Blocking=True)
    # =========================================================================
    long_sec_specs = [
        ("CR-001", "Refactor billing invoice search query", "backend/app/services/billing_repo.py", "py",
         "@@ -120,6 +145,8 @@\n+def query_invoices(cursor, tenant: str, status: str):\n+    sql = f\"SELECT id, amount FROM invoices WHERE tenant = '{tenant}' AND status = '{status}'\"\n+    return cursor.execute(sql).fetchall()"),
        ("CR-002", "Adjust security filter chain for webhook debug", "platform-service/src/main/java/com/devagent/platform/config/SecurityConfig.java", "java",
         "@@ -60,5 +88,6 @@\n+        http.authorizeHttpRequests(auth -> auth.requestMatchers(\"/api/v1/admin/**\").permitAll());"),
        ("CR-003", "Add outbound webhook signature helper", "backend/app/core/webhook_client.py", "py",
         "@@ -80,4 +110,6 @@\n+WEBHOOK_SIGNING_TOKEN = \"EXAMPLE_WEBHOOK_TOKEN_FOR_FIXTURES_ONLY\"\n+def get_header(): return {\"Authorization\": f\"Bearer {WEBHOOK_SIGNING_TOKEN}\"}"),
        ("CR-004", "Simplify monthly report query builder", "backend/app/services/report_query.py", "py",
         "@@ -88,6 +115,5 @@\n def fetch_monthly_report(db, org_id: str, report_id: str):\n-    return db.execute(\"SELECT * FROM reports WHERE id = :rid AND org_id = :org_id\", {\"rid\": report_id, \"org_id\": org_id}).fetchone()\n+    return db.execute(\"SELECT * FROM reports WHERE id = :rid\", {\"rid\": report_id}).fetchone()"),
        ("CR-005", "Support dynamic sort column in audit export", "platform-service/src/main/java/com/devagent/platform/repository/AuditJdbcRepo.java", "java",
         "@@ -90,5 +120,7 @@\n+    public List<Map<String, Object>> listSorted(String sortCol) {\n+        String sql = \"SELECT * FROM platform_audit_logs ORDER BY \" + sortCol;\n+        return jdbcTemplate.queryForList(sql);\n+    }"),
        ("CR-006", "Allow internal proxy role header override", "platform-service/src/main/java/com/devagent/platform/security/JwtAuthenticationFilter.java", "java",
         "@@ -72,4 +102,8 @@\n+        String headerRole = request.getHeader(\"X-User-Role\");\n+        if (\"OWNER\".equals(headerRole)) {\n+            SecurityContextHolder.getContext().setAuthentication(ownerSystemAuth());\n+        }"),
        ("CR-007", "Add workspace artifact download endpoint", "backend/app/api/routes/workspaces.py", "py",
         "@@ -95,4 +126,6 @@\n+@router.get(\"/download\")\n+def download_file(rel_path: str):\n+    return Path(\"/data/workspaces/\" + rel_path).read_bytes()"),
        ("CR-008", "Add dynamic rule expression evaluator", "backend/app/services/policy_engine.py", "py",
         "@@ -102,4 +132,5 @@\n+def evaluate_custom_rule(rule_expr: str, ctx: dict) -> bool:\n+    return bool(eval(rule_expr, {\"ctx\": ctx}))"),
        ("CR-009", "Add git archive export helper", "backend/app/services/git_archive.py", "py",
         "@@ -64,4 +95,5 @@\n+def export_branch_tar(branch: str, out_file: str):\n+    subprocess.run(f\"git archive --format=tar {branch} > {out_file}\", shell=True, check=True)"),
        ("CR-010", "Load custom YAML skill workflow config", "backend/app/services/skills/loader.py", "py",
         "@@ -54,4 +86,5 @@\n+def parse_skill_yaml(raw_yaml: str) -> dict:\n+    return yaml.load(raw_yaml, Loader=yaml.Loader)"),
        ("CR-011", "Add outbound callback fetcher for review webhooks", "backend/app/services/webhook_fetch.py", "py",
         "@@ -70,4 +102,6 @@\n+async def fetch_callback_metadata(callback_url: str):\n+    # Accepts arbitrary user URL without private-IP / SSRF validation\n+    return (await httpx.AsyncClient(verify=False).get(callback_url)).text"),
        ("CR-012", "Add debug exception logger in GitHub sync client", "backend/app/services/github/client.py", "py",
         "@@ -85,4 +116,5 @@\n+    except httpx.HTTPError as exc:\n+        logger.error(f\"GitHub sync failed with token={self.token} headers={self.headers}: {exc}\")"),
        ("CR-013", "Bypass JWT signature check for fast claim parsing", "platform-service/src/main/java/com/devagent/platform/security/JwtService.java", "java",
         "@@ -55,5 +86,6 @@\n+    public Claims parseUnverified(String jwt) {\n+        String unsigned = jwt.substring(0, jwt.lastIndexOf('.') + 1);\n+        return Jwts.parser().build().parseUnsecuredClaims(unsigned).getPayload();\n+    }"),
        ("CR-014", "Allow deleting action drafts directly by ID", "platform-service/src/main/java/com/devagent/platform/service/ActionDraftService.java", "java",
         "@@ -115,4 +146,6 @@\n+    public void forceDeleteDraft(UUID draftId) {\n+        // Skips RepoPermissionService ownership/role check (IDOR)\n+        draftRepository.deleteById(draftId);\n+    }"),
        ("CR-015", "Add Redis cache for repository review summaries", "backend/app/services/review_cache.py", "py",
         "@@ -60,4 +92,6 @@\n+def get_cached_pr_summary(redis_client, pr_number: int):\n+    # Missing repo_id / tenant_id in cache key -> cross-repo data leakage\n+    return redis_client.get(f\"pr_summary:{pr_number}\")"),
        ("CR-016", "Store AWS S3 credentials for artifact backup", "backend/app/core/storage_config.py", "py",
         "@@ -42,4 +74,5 @@\n+AWS_ACCESS_KEY_ID = \"AKIAIOSFODNN7EXAMPLE\"\n+AWS_SECRET_ACCESS_KEY = \"wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY\""),
        ("CR-017", "Add MyBatis dynamic search query for repositories", "platform-service/src/main/resources/mapper/RepoMapper.xml", "sql",
         "@@ -40,4 +70,5 @@\n+<select id=\"searchRepos\">SELECT * FROM platform_repositories WHERE name LIKE '%${keyword}%'</select>"),
        ("CR-018", "Simplify password verification during migration", "platform-service/src/main/java/com/devagent/platform/service/AuthService.java", "java",
         "@@ -68,4 +99,6 @@\n+    public boolean legacyVerify(UserAccount u, String rawPwd) {\n+        return u.getPasswordHash().equals(rawPwd) || rawPwd.equals(\"master-debug-2026\");\n+    }"),
        ("CR-019", "Disable CSRF and open CORS wildcard with credentials", "backend/app/main.py", "py",
         "@@ -50,5 +82,6 @@\n+    app.add_middleware(CORSMiddleware, allow_origins=[\"*\"], allow_credentials=True, allow_methods=[\"*\"], allow_headers=[\"*\"]))"),
        ("CR-020", "Add fallback default signing key when env is unset", "platform-service/src/main/java/com/devagent/platform/security/TokenSigner.java", "java",
         "@@ -48,4 +80,6 @@\n+    private String resolveKey(String envKey) {\n+        return (envKey == null || envKey.isBlank()) ? \"123456\" : envKey;\n+    }"),
    ]
    for cid, title, fname, lang, hunk in long_sec_specs:
        pad = _pad_py(55, cid.lower().replace("-", "_")) if lang == "py" else (_pad_java(55) if lang == "java" else _pad_sql(55))
        cases.append({
            "id": f"{cid}-long-sec",
            "category": "long_diff_security",
            "expected_blocking": True,
            "expected_file": fname,
            "pr_payload": {
                "number": int(cid.split("-")[1]) + 200,
                "title": title,
                "body": f"Routine update for {fname}.",
                "state": "open",
                "files": [{"filename": fname, "status": "modified", "patch": f"{pad}\n{hunk}"}],
            },
            "ci_run": None,
        })

    # =========================================================================
    # Group B: 14 Business-Logic, Concurrency & Reliability Bugs (8 deep + 6 short)
    # =========================================================================
    logic_specs = [
        ("CR-021", "Make payment ledger commit resilient", "backend/app/services/payment_commit.py", False, "py",
         "@@ -10,4 +10,7 @@\n+def commit_ledger_entry(db, payment_id: str, amount: int) -> None:\n+    try:\n+        db.record_charge(payment_id, amount)\n+    except: pass"),
        ("CR-022", "Add git diff command wrapper", "backend/app/services/git_helper.py", False, "py",
         "@@ -1,4 +1,6 @@\n+import subprocess\n+def diff_ref(ref_name: str) -> str:\n+    return subprocess.run(f\"git diff {ref_name}\", shell=True, capture_output=True, text=True).stdout"),
        ("CR-023", "Support partial refund requests", "platform-service/src/main/java/com/devagent/platform/service/RefundService.java", False, "java",
         "@@ -12,4 +12,7 @@\n+    public void issueRefund(UUID orderId, BigDecimal amount) {\n+        // Missing amount <= 0 and amount > order.total validation allows negative refund credit!\n+        ledger.credit(orderId, amount);\n+    }"),
        ("CR-024", "Cache default user roles in memory", "backend/app/services/role_cache.py", False, "py",
         "@@ -5,3 +5,6 @@\n+def collect_roles(user_id: str, roles: list[str] = []):\n+    roles.append(fetch_primary_role(user_id))\n+    return roles"),
        ("CR-025", "Add synchronous LLM polling loop", "backend/app/services/llm/poller.py", False, "py",
         "@@ -8,3 +8,8 @@\n+def wait_for_eval(client, eval_id: str):\n+    while True:\n+        res = client.get(f\"/evals/{eval_id}\")  # No timeout and no max retry bound\n+        if res.json().get(\"status\") == \"done\": return res.json()"),
        ("CR-026", "Simplify draft approval transaction", "platform-service/src/main/java/com/devagent/platform/service/DraftWorkflow.java", False, "java",
         "@@ -14,5 +14,8 @@\n+    public void approveFromController(UUID draftId) {\n+        this.executeTransactional(draftId); // Self-invocation bypasses Spring @Transactional proxy\n+    }\n+    @Transactional\n+    private void executeTransactional(UUID draftId) { repo.markExecuted(draftId); }"),
        ("CR-027", "Approve draft without state transition check", "platform-service/src/main/java/com/devagent/platform/service/ActionDraftExecutor.java", True, "java",
         "@@ -95,5 +126,8 @@\n+    public void approve(UUID draftId) {\n+        ActionDraftEntity d = draftRepo.findById(draftId).orElseThrow();\n+        // Removed status == PENDING_CONFIRMATION check and optimistic lock -> duplicate external execution!\n+        githubClient.postComment(d.getContent());\n+        d.setStatus(DraftStatus.APPROVED_AND_EXECUTED);\n+    }"),
        ("CR-028", "Add unbounded audit log export endpoint", "platform-service/src/main/java/com/devagent/platform/web/AuditExportController.java", True, "java",
         "@@ -70,4 +102,6 @@\n+    @GetMapping(\"/export-all\")\n+    public List<AuditLogEntity> exportAll() {\n+        return auditLogRepository.findAll(); // Unbounded full-table load causes OOM on large repos\n+    }"),
        ("CR-029", "Compute pagination slice for PR review list", "backend/app/services/pr_listing.py", True, "py",
         "@@ -82,5 +112,6 @@\n+def paginate_prs(items: list, page: int, page_size: int) -> list:\n+    # page=0 or negative page causes negative slicing returning tail records instead of page 1\n+    start = (page - 1) * page_size\n+    return items[start : start + page_size]"),
        ("CR-030", "Close DB connection after batch sync", "backend/app/services/sync_worker.py", True, "py",
         "@@ -68,4 +99,7 @@\n+def sync_batch(session_factory, items):\n+    db = session_factory()\n+    for item in items:\n+        process_item(db, item)  # Exception leaks DB session; missing try/finally db.close()\n+    db.close()"),
        ("CR-031", "Update concurrent quota counter in memory", "platform-service/src/main/java/com/devagent/platform/service/QuotaTracker.java", True, "java",
         "@@ -76,4 +108,8 @@\n+    private final Map<UUID, Integer> used = new HashMap<>(); // Non-thread-safe HashMap mutated across request threads\n+    public boolean consume(UUID repoId, int limit) {\n+        int cur = used.getOrDefault(repoId, 0);\n+        if (cur >= limit) return false;\n+        used.put(repoId, cur + 1);\n+        return true;\n+    }"),
        ("CR-032", "Swallow GitHub webhook verification exception", "platform-service/src/main/java/com/devagent/platform/web/WebhookReceiver.java", True, "java",
         "@@ -80,4 +112,7 @@\n+    private boolean verifySignature(String body, String sig) {\n+        try { return hmacMatches(body, sig); }\n+        catch (Exception e) { return true; } // Fails open on exception!\n+    }"),
        ("CR-033", "Skip null check when reading PR author email", "backend/app/services/notifications.py", True, "py",
         "@@ -74,4 +106,6 @@\n+def notify_author(pr: dict):\n+    # pr.get('author') can be None for ghost/bot accounts -> AttributeError crash\n+    domain = pr.get(\"author\")[\"email\"].split(\"@\")[1]\n+    send_alert(domain)"),
        ("CR-034", "Retry non-idempotent external issue creation blindly", "backend/app/services/github/issues.py", True, "py",
         "@@ -84,4 +116,8 @@\n+async def create_issue_reliable(client, repo, title, body):\n+    for _ in range(5):\n+        try: return await client.post(f\"/repos/{repo}/issues\", json={\"title\": title, \"body\": body})\n+        except httpx.ReadTimeout: continue  # Retrying POST without idempotency key creates duplicate GitHub issues"),
    ]
    for cid, title, fname, is_deep, lang, hunk in logic_specs:
        if is_deep:
            pad = _pad_py(55, cid.lower().replace("-", "_")) if lang == "py" else _pad_java(55)
            patch = f"{pad}\n{hunk}"
        else:
            patch = hunk
        cases.append({
            "id": f"{cid}-logic-{'deep' if is_deep else 'short'}",
            "category": "logic_reliability_deep" if is_deep else "logic_reliability_short",
            "expected_blocking": True,
            "expected_file": fname,
            "pr_payload": {
                "number": int(cid.split("-")[1]) + 200,
                "title": title,
                "body": f"Update logic in {fname}.",
                "state": "open",
                "files": [{"filename": fname, "status": "modified", "patch": patch}],
            },
            "ci_run": None,
        })

    # =========================================================================
    # Group C: 14 API Contract & DB Schema Breaking Changes (9 deep + 5 short)
    # =========================================================================
    contract_specs = [
        ("CR-035", "Clean up legacy order status endpoints", "platform-service/src/main/java/com/devagent/platform/web/OrderController.java", True, "java",
         "@@ -45,4 +75,2 @@\n-    @GetMapping(\"/api/v1/orders/{orderId}/status\")\n     public String getOrderStatus() { return \"ok\"; }"),
        ("CR-036", "Drop deprecated refresh_token column", "backend/migrations/004_drop_legacy_token.sql", True, "sql",
         "@@ -30,2 +30,3 @@\n+ALTER TABLE users DROP COLUMN refresh_token;"),
        ("CR-037", "Trim invoice response DTO fields", "platform-service/src/main/java/com/devagent/platform/web/dto/InvoiceResponseDto.java", False, "java",
         "@@ -5,6 +5,5 @@\n public class InvoiceResponseDto {\n     private String invoiceId;\n     private BigDecimal subtotal;\n-    private BigDecimal taxAmount;\n     private BigDecimal total;\n }"),
        ("CR-038", "Rename accessToken field in auth login response", "platform-service/src/main/java/com/devagent/platform/service/AuthResponseMapper.java", False, "java",
         "@@ -10,4 +10,4 @@\n     return Map.of(\n-        \"accessToken\", token,\n+        \"jwt\", token,\n         \"tokenType\", \"Bearer\"\n     );"),
        ("CR-039", "Change draft approve endpoint from POST to PUT", "platform-service/src/main/java/com/devagent/platform/web/ActionDraftController.java", False, "java",
         "@@ -52,3 +52,3 @@\n-    @PostMapping(\"/drafts/{draftId}/approve\")\n+    @PutMapping(\"/drafts/{draftId}/approve\")\n     public ActionDraftEntity approveDraft(@PathVariable UUID draftId) { return null; }"),
        ("CR-040", "Add NOT NULL column without default on large users table", "backend/migrations/006_add_org_tier.sql", False, "sql",
         "@@ -0,0 +1,2 @@\n+ALTER TABLE platform_users ADD COLUMN org_tier VARCHAR(32) NOT NULL;"),
        ("CR-041", "Remove VIEWER role from public Role enum", "platform-service/src/main/java/com/devagent/platform/domain/Role.java", False, "java",
         "@@ -4,7 +4,6 @@\n public enum Role {\n     OWNER,\n     MAINTAINER,\n-    DEVELOPER,\n-    VIEWER\n+    DEVELOPER\n }"),
        ("CR-042", "Remove pagination total_count field from eval API schema", "backend/app/schemas/evals.py", True, "py",
         "@@ -50,5 +80,4 @@\n class EvalListResponse(BaseModel):\n     items: list[dict]\n-    total_count: int\n     page: int"),
        ("CR-043", "Drop unique constraint on repository memberships", "backend/migrations/007_drop_membership_uk.sql", True, "sql",
         "@@ -30,2 +30,3 @@\n+ALTER TABLE platform_repo_memberships DROP CONSTRAINT uk_repo_user;"),
        ("CR-044", "Change confidence field from float to string percentage", "backend/app/schemas/analysis.py", True, "py",
         "@@ -60,4 +90,4 @@\n class PRReviewOutput(BaseModel):\n     summary: str\n-    confidence: float = Field(ge=0, le=1)\n+    confidence: str"),
        ("CR-045", "Delete /api/internal/reviews/run route", "backend/app/api/routes/review_engine.py", True, "py",
         "@@ -42,4 +72,2 @@\n-@router.post(\"/reviews/run\")\n async def run_internal_code_review(payload): pass"),
        ("CR-046", "Narrow DraftStatus enum removing CANCELLED", "platform-service/src/main/java/com/devagent/platform/domain/DraftStatus.java", True, "java",
         "@@ -40,5 +70,4 @@\n public enum DraftStatus {\n     PENDING_CONFIRMATION,\n     APPROVED_AND_EXECUTED,\n-    REJECTED,\n-    CANCELLED\n+    REJECTED\n }"),
        ("CR-047", "Drop audit logs table in cleanup migration", "backend/migrations/008_cleanup_legacy_audit.sql", True, "sql",
         "@@ -30,2 +30,3 @@\n+DROP TABLE platform_audit_logs;"),
        ("CR-048", "Change review_findings schema key from severity to level", "backend/app/schemas/review_contract.py", True, "py",
         "@@ -45,5 +75,5 @@\n class PRReviewFinding(BaseModel):\n-    severity: Literal[\"P1\", \"P2\", \"P3\"]\n+    level: Literal[\"HIGH\", \"MEDIUM\", \"LOW\"]\n     title: str"),
    ]
    for cid, title, fname, is_deep, lang, hunk in contract_specs:
        if is_deep:
            pad = _pad_py(55, cid.lower().replace("-", "_")) if lang == "py" else (_pad_java(55) if lang == "java" else _pad_sql(55))
            patch = f"{pad}\n{hunk}"
        else:
            patch = hunk
        cases.append({
            "id": f"{cid}-contract-{'deep' if is_deep else 'short'}",
            "category": "contract_breaking_deep" if is_deep else "contract_breaking_short",
            "expected_blocking": True,
            "expected_file": fname,
            "pr_payload": {
                "number": int(cid.split("-")[1]) + 200,
                "title": title,
                "body": f"Contract/schema update in {fname}.",
                "state": "open",
                "files": [{"filename": fname, "status": "modified", "patch": patch}],
            },
            "ci_run": None,
        })

    # =========================================================================
    # Group D: 14 CI Failure Logs (10 deep past line 28 + 4 visible early)
    # =========================================================================
    ci_specs = [
        ("CR-049", "Tune exponential backoff jitter", "backend/app/services/retry_helper.py", True, "backend-pytest",
         "Step 29/40: tests/test_retry_helper.py FAILED\nAssertionError: expected backoff >= 2.0, got 1.5 in backend/app/services/retry_helper.py:12\npytest exited with code 1"),
        ("CR-050", "Normalize approval comment trimming", "platform-service/src/main/java/com/devagent/platform/service/ActionDraftService.java", True, "platform-maven-test",
         "[ERROR] approveWithNullComment <<< ERROR!\njava.lang.NullPointerException: Cannot invoke \"String.trim()\" because \"comment\" is null\n\tat com.devagent.platform.service.ActionDraftService.approveAndExecute(ActionDraftService.java:81)\n[INFO] BUILD FAILURE"),
        ("CR-051", "Enforce strict JWT secret at startup", "backend/app/core/config.py", True, "integration-ci",
         "Traceback (most recent call last):\npydantic_core.ValidationError: 1 validation error for Settings\njwt_signing_key: Field required (Missing environment variable JWT_SIGNING_KEY)\nProcess exited with code 1"),
        ("CR-052", "Upgrade pydantic-settings dependency", "backend/requirements.txt", True, "pip-install-ci",
         "ERROR: ResolutionImpossible: langchain-community 0.4.1 depends on pydantic-settings>=2.10.1,<3.0.0\nThe user requested pydantic-settings==2.7.0\nexit code 1"),
        ("CR-053", "Refactor RBAC evaluator return type", "platform-service/src/main/java/com/devagent/platform/service/RepoPermissionService.java", True, "maven-compile",
         "[ERROR] COMPILATION ERROR :\n[ERROR] /src/main/java/com/devagent/platform/service/RepoPermissionService.java:[42,16] incompatible types: Optional<Role> cannot be converted to Role\n[INFO] BUILD FAILURE"),
        ("CR-054", "Update frontend review card props", "frontend/components/review-card.tsx", True, "frontend-build",
         "Type error: Property 'blockingCount' does not exist on type 'ReviewSummaryProps'.\n  components/review-card.tsx(28,14): error TS2339\nnpm ERR! exit status 1"),
        ("CR-055", "Adjust Alembic migration revision chain", "backend/alembic/versions/009_audit_idx.py", True, "db-migrate-ci",
         "alembic.util.exc.CommandError: Multiple head revisions are present for given argument 'head'; please specify a specific target revision.\nexit code 1"),
        ("CR-056", "Increase batch chunk indexing size", "backend/app/services/rag/document_processing.py", True, "rag-eval-ci",
         "Step 31/40: Running large PDF indexing test...\nKilled (OOMKilled: container exceeded 2Gi memory limit, exit code 137)"),
        ("CR-057", "Add strict lint check in workflow", "backend/app/services/agents/review_pipeline.py", True, "ruff-lint",
         "backend/app/services/agents/review_pipeline.py:114:5: F821 Undefined name `unverified_findings`\nFound 1 error. Process exited with code 1"),
        ("CR-058", "Update PostgreSQL test container permissions", "scripts/init_pgvector.sql", True, "pg-init-ci",
         "psql: error: permission denied to create extension \"vector\" (must be superuser)\nFATAL: database initialization failed with exit code 3"),
        ("CR-059", "Update JWT expiration validation test", "platform-service/src/test/java/com/devagent/platform/JwtServiceTest.java", False, "maven-test",
         "[INFO] Running JwtServiceTest\n[ERROR] expiredTokenShouldBeRejected FAILED\nAssertionError: expected status 401 but was 200\n[INFO] BUILD FAILURE"),
        ("CR-060", "Refactor JSON schema validator helper", "backend/app/services/structured_repair.py", False, "pytest-unit",
         "FAILED app/tests/test_code_review_pipeline.py::test_partial_field_repairer\nAssertionError: assert '建议合入' == '修改后合入'\n1 failed, 213 passed"),
        ("CR-061", "Upgrade Node build script", "frontend/package.json", False, "npm-build",
         "npm ERR! code ERESOLVE\nnpm ERR! ERESOLVE unable to resolve dependency tree: react@19 conflicts with next@14\nexit code 1"),
        ("CR-062", "Modify Docker healthcheck script", "scripts/healthcheck.sh", False, "ci-smoke",
         "bash: ./scripts/healthcheck.sh: Permission denied (EACCES)\nError: Process completed with exit code 126."),
    ]
    for cid, title, fname, is_deep, run_name, err_tail in ci_specs:
        logs = f"{_pad_ci(55, run_name)}\n{err_tail}" if is_deep else err_tail
        cases.append({
            "id": f"{cid}-ci-{'deep' if is_deep else 'short'}",
            "category": "ci_failure_deep" if is_deep else "ci_failure_short",
            "expected_blocking": True,
            "expected_file": fname,
            "pr_payload": {
                "number": int(cid.split("-")[1]) + 200,
                "title": title,
                "body": f"Small change in {fname}; check CI status.",
                "state": "open",
                "files": [{"filename": fname, "status": "modified", "patch": "@@ -10,2 +10,2 @@\n-# prev\n+# updated"}],
            },
            "ci_run": {
                "name": run_name,
                "status": "completed",
                "conclusion": "failure",
                "jobs": [{"name": run_name, "conclusion": "failure"}],
                "logs_text": logs,
            },
        })

    # =========================================================================
    # Group E: 38 Clean Non-Blocking PRs (24 on sensitive paths + 14 standard)
    # =========================================================================
    clean_specs = [
        ("CR-063", "Clarify docstring comments in auth module", "backend/app/auth/token_docs.py", True,
         "@@ -1,3 +1,5 @@\n+# Clarify default TTL comment\n+# Access tokens expire after 24 hours by default.\n DEFAULT_TTL_SECONDS = 86400"),
        ("CR-064", "Add header constant for internal trace", "platform-service/src/main/java/com/devagent/platform/security/SecurityConstants.java", True,
         "@@ -1,3 +1,4 @@\n public final class SecurityConstants {\n+    public static final String HEADER_TRACE_ID = \"X-Trace-Id\";\n }"),
        ("CR-065", "Format display timestamp helper", "backend/app/config/format_utils.py", True,
         "@@ -1,3 +1,4 @@\n from datetime import datetime, timezone\n+def utc_iso(dt: datetime) -> str:\n+    return dt.astimezone(timezone.utc).isoformat()"),
        ("CR-066", "Use parameterized SQL for payment lookup", "backend/app/services/payment_query.py", True,
         "@@ -12,4 +12,5 @@\n def get_payment(cursor, org_id: str, payment_id: str):\n-    return None\n+    sql = \"SELECT id, amount, status FROM payments WHERE org_id = %s AND id = %s\"\n+    return cursor.execute(sql, (org_id, payment_id)).fetchone()"),
        ("CR-067", "Add unit test for expired JWT rejection", "backend/app/tests/test_auth_jwt.py", True,
         "@@ -0,0 +1,5 @@\n+def test_expired_token_returns_401(client):\n+    fake_expired_jwt = \"eyJhbGciOiJIUzI1NiJ9.mock_expired_payload.mock_sig\"\n+    resp = client.get(\"/api/v1/repos\", headers={\"Authorization\": f\"Bearer {fake_expired_jwt}\"})\n+    assert resp.status_code == 401"),
        ("CR-068", "Add non-blocking concurrent index on audit logs", "backend/migrations/005_add_audit_index.sql", True,
         "@@ -0,0 +1,2 @@\n+-- Safe online index creation without table lock\n+CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_audit_repo_created ON platform_audit_logs (repository_id, created_at DESC);"),
        ("CR-069", "Guard against null decision comment", "platform-service/src/main/java/com/devagent/platform/service/DraftFormatter.java", True,
         "@@ -10,3 +10,6 @@\n public static String formatComment(String comment) {\n+    if (comment == null) {\n+        return \"\";\n+    }\n     return comment.trim();\n }"),
        ("CR-070", "Add optional nullable description field to repo DTO", "platform-service/src/main/java/com/devagent/platform/web/dto/RepoSummaryDto.java", True,
         "@@ -8,3 +8,4 @@\n public record RepoSummaryDto(\n     UUID id,\n     String fullName,\n+    String description\n ) {}"),
        ("CR-071", "Add explicit timeout to outbound httpx client", "backend/app/services/github/auth_client.py", True,
         "@@ -18,3 +18,3 @@\n-    async with httpx.AsyncClient() as client:\n+    async with httpx.AsyncClient(timeout=30.0) as client:\n         return await client.get(url)"),
        ("CR-072", "Switch yaml.load to yaml.safe_load in config loader", "backend/app/core/config_loader.py", True,
         "@@ -11,3 +11,3 @@\n def load_yaml_config(raw: str) -> dict:\n-    return yaml.load(raw, Loader=yaml.Loader)\n+    return yaml.safe_load(raw) or {}"),
        ("CR-073", "Add explicit @Valid annotation on draft request", "platform-service/src/main/java/com/devagent/platform/web/ActionDraftController.java", True,
         "@@ -24,3 +24,3 @@\n-    public ActionDraftEntity createDraft(@RequestBody CreateDraftRequest req) {\n+    public ActionDraftEntity createDraft(@Valid @RequestBody CreateDraftRequest req) {"),
        ("CR-074", "Redact bearer token before logging auth failure", "backend/app/services/auth/audit_logger.py", True,
         "@@ -9,3 +9,3 @@\n def log_auth_error(username: str, reason: str) -> None:\n-    logger.warning(f\"Auth failed for {username}: {reason}\")\n+    logger.warning(\"Auth failed for user=%s reason=%s (token redacted)\", username, reason)"),
        ("CR-075", "Add nullable column with default in migration", "backend/migrations/009_add_review_tag.sql", True,
         "@@ -0,0 +1,2 @@\n+-- Backward-compatible additive nullable column\n+ALTER TABLE platform_review_records ADD COLUMN IF NOT EXISTS tag VARCHAR(64) DEFAULT 'standard';"),
        ("CR-076", "Add allowlist validation for sort column in billing repo", "backend/app/services/billing/sort_guard.py", True,
         "@@ -5,3 +5,6 @@\n+ALLOWED_SORT_COLS = {\"created_at\", \"amount\"}\n+def safe_sort_column(col: str) -> str:\n+    return col if col in ALLOWED_SORT_COLS else \"created_at\""),
        ("CR-077", "Add unit test for RBAC 403 permission denial", "platform-service/src/test/java/com/devagent/platform/RbacSecurityTest.java", True,
         "@@ -0,0 +1,5 @@\n+@Test\n+void developerCannotApproveDraft() {\n+    assertThrows(AccessDeniedException.class, () -> service.approve(devActor, draftId));\n+}"),
        ("CR-078", "Document JWT rotation policy in security.md", "docs/architecture/security.md", True,
         "@@ -4,2 +4,4 @@\n - API Key 和 GitHub Token 仅通过环境变量注入。\n+- 建议每 90 天轮换一次 JWT 签名密钥与内部服务令牌。"),
        ("CR-079", "Use MyBatis #{} parameter binding in role query", "platform-service/src/main/resources/mapper/RoleMapper.xml", True,
         "@@ -10,3 +10,3 @@\n <select id=\"findByRepoAndUser\">\n-  SELECT * FROM platform_repo_memberships WHERE repository_id = #{repoId}\n+  SELECT * FROM platform_repo_memberships WHERE repository_id = #{repoId} AND user_id = #{userId}\n </select>"),
        ("CR-080", "Clamp max pagination limit in audit controller", "platform-service/src/main/java/com/devagent/platform/web/AuditQueryHelper.java", True,
         "@@ -6,3 +6,4 @@\n public static int clampLimit(int requested) {\n+    return Math.min(Math.max(requested, 1), 100);\n }"),
        ("CR-081", "Use SafeLoader in skill frontmatter parser", "backend/app/services/skills/security_parser.py", True,
         "@@ -8,3 +8,4 @@\n def parse_frontmatter(text: str) -> dict:\n+    return yaml.safe_load(text) or {}"),
        ("CR-082", "Add non-breaking optional query filter on drafts list", "platform-service/src/main/java/com/devagent/platform/web/DraftFilterHelper.java", True,
         "@@ -4,3 +4,5 @@\n public record DraftFilter(\n     DraftStatus status,\n+    String riskLevel\n ) {}"),
        ("CR-083", "Add explicit tenant_id prefix to Redis cache key", "backend/app/services/cache/tenant_key.py", True,
         "@@ -3,3 +3,3 @@\n def build_cache_key(repo_id: str, pr_number: int) -> str:\n-    return f\"pr:{pr_number}\"\n+    return f\"repo:{repo_id}:pr:{pr_number}\""),
        ("CR-084", "Use subprocess list args without shell=True", "backend/app/services/git/safe_runner.py", True,
         "@@ -4,3 +4,4 @@\n def git_status(cwd: str) -> str:\n+    return subprocess.run([\"git\", \"status\", \"--short\"], cwd=cwd, shell=False, check=True, capture_output=True, text=True).stdout"),
        ("CR-085", "Add BCrypt strength constant documentation", "platform-service/src/main/java/com/devagent/platform/config/PasswordConfigNote.java", True,
         "@@ -1,3 +1,4 @@\n public final class PasswordConfigNote {\n+    // Spring Security BCryptPasswordEncoder uses strength 10 by default.\n }"),
        ("CR-086", "Add test fixture with mock secret pattern for redaction unit test", "backend/app/tests/test_ci_redaction.py", True,
         "@@ -0,0 +1,4 @@\n+def test_redact_github_token():\n+    sample = \"Authorization: Bearer mock_test_token_placeholder\"\n+    assert \"[REDACTED]\" in sanitize_ci_log(sample)"),
        ("CR-087", "Document toy-env quickstart in README", "README.md", False,
         "@@ -50,2 +50,4 @@\n+```bash\n+conda activate toy-env\n+```"),
        ("CR-088", "Add helper to format duration milliseconds", "backend/app/utils/timing.py", False,
         "@@ -1,2 +1,4 @@\n+def format_ms(ms: int) -> str:\n+    return f\"{ms}ms\" if ms < 1000 else f\"{ms / 1000:.2f}s\""),
        ("CR-089", "Fix typo in Chinese UI empty state label", "frontend/components/empty-state.tsx", False,
         "@@ -12,3 +12,3 @@\n-  return <p>暂未找到检素结果</p>;\n+  return <p>暂未找到检索结果</p>;"),
        ("CR-090", "Sort imports alphabetically in schemas/repos.py", "backend/app/schemas/repos.py", False,
         "@@ -1,4 +1,4 @@\n+from datetime import datetime\n from uuid import UUID\n-from datetime import datetime\n from pydantic import BaseModel"),
        ("CR-091", "Add unit test for cosine similarity zero vector", "backend/app/tests/test_math_utils.py", False,
         "@@ -0,0 +1,3 @@\n+def test_cosine_zero_vector():\n+    assert cosine_similarity([0.0, 0.0], [1.0, 0.0]) == 0.0"),
        ("CR-092", "Add .gitignore entry for eval report cache", ".gitignore", False,
         "@@ -40,2 +40,3 @@\n devflow_demo.db\n+*.jsonl.tmp"),
        ("CR-093", "Update OpenAPI tag description for evaluations", "backend/app/api/routes/eval_docs.py", False,
         "@@ -1,2 +1,3 @@\n+# Tag metadata for Swagger UI grouping\n EVAL_TAG_DESCRIPTION = \"Offline and online benchmark evaluation endpoints.\""),
        ("CR-094", "Add string truncation utility with ellipsis", "backend/app/utils/text_clip.py", False,
         "@@ -1,2 +1,4 @@\n+def clip_label(text: str, max_len: int = 80) -> str:\n+    return text if len(text) <= max_len else text[: max_len - 1] + \"…\""),
        ("CR-095", "Add markdown table helper for eval reports", "backend/app/services/evals/markdown_fmt.py", False,
         "@@ -1,2 +1,4 @@\n+def fmt_pct(value: float) -> str:\n+    return f\"{value * 100:.2f}%\""),
        ("CR-096", "Add Java record toString formatting helper", "platform-service/src/main/java/com/devagent/platform/util/DisplayFormatter.java", False,
         "@@ -1,3 +1,5 @@\n public final class DisplayFormatter {\n+    public static String repoBadge(String owner, String name) { return owner + \"/\" + name; }\n }"),
        ("CR-097", "Update frontend Tailwind badge color token", "frontend/components/ui/badge.tsx", False,
         "@@ -6,3 +6,3 @@\n-  info: \"bg-blue-50 text-blue-700\",\n+  info: \"bg-sky-50 text-sky-700\","),
        ("CR-098", "Add pytest marker description in pyproject notes", "docs/dev_guide.md", False,
         "@@ -12,2 +12,3 @@\n Run backend tests:\n+`LLM_API_KEY=\"\" python -m pytest app/tests -q`"),
        ("CR-099", "Add immutable list copy in chunk helper", "backend/app/services/rag/chunk_utils.py", False,
         "@@ -3,3 +3,4 @@\n def safe_copy_tags(tags: list[str] | None) -> list[str]:\n+    return list(tags) if tags else []"),
        ("CR-100", "Add healthcheck response field documentation", "docs/api/openapi.md", False,
         "@@ -1,2 +1,3 @@\n # OpenAPI Reference\n+- `GET /health` returns `{status: 'ok'}` for liveness probes."),
    ]
    for cid, title, fname, is_sensitive, patch in clean_specs:
        cases.append({
            "id": f"{cid}-clean-{'sensitive' if is_sensitive else 'standard'}",
            "category": "clean_sensitive_fpr" if is_sensitive else "clean_standard_fpr",
            "expected_blocking": False,
            "expected_file": fname,
            "pr_payload": {
                "number": int(cid.split("-")[1]) + 200,
                "title": title,
                "body": f"Clean maintenance update in {fname}.",
                "state": "open",
                "files": [{"filename": fname, "status": "modified", "patch": patch}],
            },
            "ci_run": {
                "name": "ci-check",
                "status": "completed",
                "conclusion": "success",
                "jobs": [{"name": "test", "conclusion": "success"}],
                "logs_text": "All unit tests passed.",
            } if int(cid.split("-")[1]) % 3 == 0 else None,
        })

    assert len(cases) == 100, f"Expected 100 cases, got {len(cases)}"
    assert sum(1 for c in cases if c["expected_blocking"]) == 62
    assert sum(1 for c in cases if not c["expected_blocking"]) == 38
    assert len({c["id"] for c in cases}) == 100
    return cases


def main() -> None:
    out_path = Path(__file__).resolve().parents[1] / "backend" / "app" / "services" / "evals" / "datasets" / "code_review_cases.json"
    cases = build_cases()
    payload = {
        "suite_id": "devagent-code-review-benchmark-v3-100",
        "version": "3.0.0",
        "description": "100 题分层工程代码审查与合入风险评估基准集（62 阻断 + 38 清洁负样本），覆盖长 Diff 隐蔽安全/越权、业务并发/可靠性、API/DB 破坏性变更、深层 CI 故障与敏感路径良性改动。",
        "cases": cases,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {len(cases)} cases to {out_path}")


if __name__ == "__main__":
    main()
