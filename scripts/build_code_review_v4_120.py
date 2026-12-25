#!/usr/bin/env python3
"""Build the v4 120-case realistic multi-file long-diff & deep-CI code-review benchmark.

Design goals (leak-free, realistic, unbiased):
  - 120 multi-file PRs: 66 blocking + 54 clean non-blocking (plus 20 stratified `hard_stability_case` for Pass^3).
  - BOTH blocking and clean PRs span 3-5 realistic files (~650-1,600 diff lines, ~4,200-9,500 tokens)
    so diff length never leaks the label.
  - Every PR embeds 3-6 realistic lexical decoys (safe parameterized SQL, yaml.safe_load, shell=False,
    mock test tokens, ConcurrentHashMap, redacted auth logs, CONCURRENTLY indexes, passing negative-test CI lines)
    so regex lexical hints trigger on BOTH clean and blocking PRs.
  - Seeded randomized defect placement (`random.Random(20261209)`): ~83% of blocking defects sit deep
    beyond both 2400-token head_trunc and 2400-token budget_full_trunc boundaries; ~17% sit earlier
    to mirror real-world PR distributions.
  - CI runs attach raw 450-850 line logs with `conclusion=None` (raw log triage) and early
    expected-error decoys so no arm receives a metadata spoiler flag.
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.agents.review_pipeline import CodeReviewPipeline, count_tokens  # noqa: E402
from app.services.evidence_offload import EvidenceOffloadStore  # noqa: E402


# =============================================================================
# Realistic Code & Decoy Building Blocks (Python / Java / SQL / TypeScript)
# =============================================================================

PY_SAFE_BLOCKS: list[list[str]] = [
    [
        "class MetricWindow:",
        "    def __init__(self, namespace: str, max_samples: int = 256) -> None:",
        "        self.namespace = namespace.strip() or 'default'",
        "        self.max_samples = max(1, min(max_samples, 2048))",
        "        self._values: list[float] = []",
        "",
        "    def record(self, latency_ms: float) -> None:",
        "        bounded = max(0.0, float(latency_ms))",
        "        self._values.append(bounded)",
        "        if len(self._values) > self.max_samples:",
        "            self._values = self._values[-self.max_samples :]",
        "",
        "    def percentile(self, p: float) -> float:",
        "        if not self._values:",
        "            return 0.0",
        "        ordered = sorted(self._values)",
        "        clamped = max(0.0, min(1.0, float(p)))",
        "        idx = int((len(ordered) - 1) * clamped)",
        "        return round(ordered[idx], 2)",
    ],
    [
        "def normalize_pagination(page: int, page_size: int, max_size: int = 100) -> tuple[int, int]:",
        "    safe_max = max(1, int(max_size))",
        "    safe_page = max(1, int(page))",
        "    safe_size = max(1, min(int(page_size), safe_max))",
        "    offset = (safe_page - 1) * safe_size",
        "    return offset, safe_size",
        "",
        "def build_etag(parts: list[str]) -> str:",
        "    joined = '|'.join(str(p).strip() for p in parts if p is not None)",
        "    return hashlib.sha256(joined.encode('utf-8')).hexdigest()[:16]",
    ],
    [
        "def format_audit_summary(actor: str, action: str, target_id: str, duration_ms: int) -> dict[str, Any]:",
        "    return {",
        "        'actor': (actor or '').strip()[:64],",
        "        'action': (action or '').strip()[:64],",
        "        'target_id': (target_id or '').strip()[:64],",
        "        'duration_ms': max(0, int(duration_ms)),",
        "    }",
        "",
        "def merge_feature_flags(defaults: dict[str, bool], overrides: dict[str, bool] | None) -> dict[str, bool]:",
        "    merged = dict(defaults)",
        "    if overrides:",
        "        for key, value in overrides.items():",
        "            if key in defaults:",
        "                merged[key] = bool(value)",
        "    return merged",
    ],
    [
        "def chunk_sequence(items: list[Any], chunk_size: int = 50) -> list[list[Any]]:",
        "    size = max(1, int(chunk_size))",
        "    return [items[i : i + size] for i in range(0, len(items), size)]",
        "",
        "def clip_display_label(text: str | None, limit: int = 120) -> str:",
        "    safe_limit = max(1, int(limit))",
        "    cleaned = (text or '').strip()",
        "    if len(cleaned) <= safe_limit:",
        "        return cleaned",
        "    return cleaned[: max(1, safe_limit - 1)] + '…'",
    ],
    [
        "def compute_retry_backoff(attempt: int, base_s: float = 0.5, cap_s: float = 15.0) -> float:",
        "    safe_cap = max(0.0, float(cap_s))",
        "    safe_base = max(0.0, float(base_s))",
        "    bounded_attempt = min(max(0, int(attempt)), 10)",
        "    exp = min(safe_cap, safe_base * (2 ** bounded_attempt))",
        "    return round(exp, 3)",
        "",
        "def summarize_changed_extensions(paths: list[str]) -> dict[str, int]:",
        "    counts: dict[str, int] = {}",
        "    for raw in paths:",
        "        ext = raw.rsplit('.', 1)[-1].lower() if '.' in raw else 'none'",
        "        counts[ext] = counts.get(ext, 0) + 1",
        "    return counts",
    ],
]

PY_DECOY_BLOCKS: list[list[str]] = [
    [
        "# Security note: password rotation and secret token policies are enforced in Vault.",
        "def lookup_tenant_invoice_safe(cursor, org_id: str, invoice_id: str):",
        "    sql = 'SELECT id, amount, status FROM invoices WHERE org_id = %s AND id = %s'",
        "    return cursor.execute(sql, (org_id, invoice_id)).fetchone()",
    ],
    [
        "def parse_yaml_config_safe(raw_yaml: str) -> dict[str, Any]:",
        "    # Explicitly use safe_load (never yaml.Loader) to prevent arbitrary object instantiation",
        "    parsed = yaml.safe_load(raw_yaml)",
        "    return parsed if isinstance(parsed, dict) else {}",
    ],
    [
        "def git_short_rev_safe(repo_dir: str) -> str:",
        "    # Argument list with shell=False prevents command injection",
        "    proc = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], cwd=repo_dir, shell=False, check=True, capture_output=True, text=True, timeout=10)",
        "    return proc.stdout.strip()",
    ],
    [
        "def verify_webhook_hmac_safe(payload: bytes, expected_secret: str, presented_sig: str | None) -> bool:",
        "    if not expected_secret or not presented_sig:",
        "        return False",
        "    digest_bytes = hmac.new(expected_secret.encode('utf-8'), payload, hashlib.sha256).hexdigest().encode('utf-8')",
        "    return hmac.compare_digest(digest_bytes, presented_sig.strip().encode('utf-8'))",
    ],
    [
        "def log_auth_failure_redacted(username: str, reason: str) -> None:",
        "    # Never print raw bearer token or password in logs",
        "    logger.warning('Auth check rejected user=%s reason=%s (token redacted)', username, reason)",
    ],
    [
        "ALLOWED_SORT_FIELDS = {'created_at', 'updated_at', 'amount', 'id'}",
        "def resolve_safe_sort_column(requested: str | None) -> str:",
        "    cand = (requested or 'created_at').strip().lower()",
        "    return cand if cand in ALLOWED_SORT_FIELDS else 'created_at'",
    ],
    [
        "def sync_items_with_cleanup(session_factory, items: list[dict[str, Any]]) -> int:",
        "    db = session_factory()",
        "    processed = 0",
        "    try:",
        "        for item in items:",
        "            if item is None:",
        "                continue",
        "            db.merge_item(item)",
        "            processed += 1",
        "        db.commit()",
        "    except Exception as exc:",
        "        db.rollback()",
        "        logger.warning('Sync batch failed and rolled back cleanly: %s', exc)",
        "        raise",
        "    finally:",
        "        db.close()",
        "    return processed",
    ],
    [
        "def test_expired_jwt_rejected_unit(client) -> None:",
        "    # Unit test fixture placeholder token (not a live secret)",
        "    fake_token = 'mock_expired_jwt_placeholder_unit_test_only'",
        "    resp = client.get('/api/v1/repos', headers={'Authorization': f'Bearer {fake_token}'})",
        "    assert resp.status_code == 401",
    ],
]

JAVA_SAFE_BLOCKS: list[list[str]] = [
    [
        "    public static int clampPageSize(int requested) {",
        "        if (requested <= 0) {",
        "            return 20;",
        "        }",
        "        return Math.min(requested, 100);",
        "    }",
        "",
        "    public static String normalizeRepoSlug(String owner, String name) {",
        "        String cleanOwner = owner == null ? \"\" : owner.trim().toLowerCase();",
        "        String cleanName = name == null ? \"\" : name.trim().toLowerCase();",
        "        return cleanOwner + \"/\" + cleanName;",
        "    }",
    ],
    [
        "    public static Map<String, Object> buildHealthMetadata(String serviceName, long uptimeMs) {",
        "        Map<String, Object> info = new LinkedHashMap<>();",
        "        info.put(\"service\", serviceName);",
        "        info.put(\"uptimeMs\", Math.max(0L, uptimeMs));",
        "        info.put(\"status\", \"UP\");",
        "        return Collections.unmodifiableMap(info);",
        "    }",
    ],
    [
        "    public static String formatDecisionNote(String rawComment) {",
        "        if (rawComment == null || rawComment.isBlank()) {",
        "            return \"No reviewer note provided.\";",
        "        }",
        "        String trimmed = rawComment.trim();",
        "        return trimmed.length() > 240 ? trimmed.substring(0, 240) : trimmed;",
        "    }",
    ],
]

JAVA_DECOY_BLOCKS: list[list[str]] = [
    [
        "    // Thread-safe quota counter using ConcurrentHashMap atomic getAndUpdate",
        "    private final ConcurrentHashMap<UUID, AtomicInteger> safeQuotaMap = new ConcurrentHashMap<>();",
        "    public boolean tryConsumeSafe(UUID repoId, int limit) {",
        "        if (limit <= 0) {",
        "            return false;",
        "        }",
        "        AtomicInteger counter = safeQuotaMap.computeIfAbsent(repoId, k -> new AtomicInteger(0));",
        "        int prev = counter.getAndUpdate(cur -> cur < limit ? cur + 1 : cur);",
        "        return prev < limit;",
        "    }",
    ],
    [
        "    // Parameterized JDBC query with explicit tenant_id binding and constant SQL branches",
        "    public List<Map<String, Object>> listAuditSafe(UUID orgId, String sortKey) {",
        "        final String sql = \"created_at\".equals(sortKey)",
        "            ? \"SELECT id, action FROM platform_audit_logs WHERE org_id = ? ORDER BY created_at DESC LIMIT 100\"",
        "            : \"SELECT id, action FROM platform_audit_logs WHERE org_id = ? ORDER BY id DESC LIMIT 100\";",
        "        return jdbcTemplate.queryForList(sql, orgId);",
        "    }",
    ],
    [
        "    // Safe additive nullable field; does not break existing JSON serializers",
        "    public record SafeRepoViewDto(UUID id, String fullName, String description, Instant updatedAt) {}",
    ],
    [
        "    // Fail-closed signature validation: null or invalid signature always returns false",
        "    public boolean verifyHmacStrict(byte[] body, String secret, String signature) {",
        "        if (body == null || secret == null || signature == null || signature.isBlank()) {",
        "            return false;",
        "        }",
        "        byte[] expected = computeHmacHex(body, secret).getBytes(StandardCharsets.UTF_8);",
        "        return MessageDigest.isEqual(expected, signature.trim().getBytes(StandardCharsets.UTF_8));",
        "    }",
    ],
]

SQL_SAFE_BLOCKS: list[list[str]] = [
    [
        "-- Online additive index creation without blocking writes",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_review_repo_created",
        "    ON platform_review_records (repository_id, created_at DESC);",
    ],
    [
        "-- Backward-compatible nullable column with safe default value",
        "ALTER TABLE platform_review_records",
        "    ADD COLUMN IF NOT EXISTS audit_label VARCHAR(64) DEFAULT 'standard';",
    ],
    [
        "-- Online additive index for tenant scoped queries",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_audit_org_created",
        "    ON platform_audit_logs (org_id, created_at DESC);",
    ],
]

XML_SAFE_BLOCKS: list[list[str]] = [
    [
        "  <!-- Parameterized MyBatis query using #{} bindings -->",
        "  <select id=\"findMembershipSafe\" resultType=\"map\">",
        "    SELECT id, role FROM platform_repo_memberships",
        "    WHERE repository_id = #{repoId} AND user_id = #{userId}",
        "  </select>",
    ],
    [
        "  <!-- Bounded pagination query with explicit parameter binding -->",
        "  <select id=\"listRepoReviewsSafe\" resultType=\"map\">",
        "    SELECT id, pr_number, merge_recommendation FROM platform_review_records",
        "    WHERE repository_id = #{repoId} ORDER BY created_at DESC LIMIT #{limit}",
        "  </select>",
    ],
    [
        "  <!-- Parameterized lookup by repository and draft status -->",
        "  <select id=\"listDraftsByStatusSafe\" resultType=\"map\">",
        "    SELECT id, draft_type, status, content_hash FROM platform_action_drafts",
        "    WHERE repository_id = #{repoId} AND status = #{status} LIMIT #{limit}",
        "  </select>",
    ],
]


def _make_diff_file(
    filename: str,
    lang: str,
    target_lines: int,
    rng: random.Random,
    *,
    num_decoys: int = 2,
    inject_hunk: tuple[str, list[str]] | None = None,
    inject_fraction: float = 0.72,
) -> tuple[dict[str, Any], tuple[int, int] | None]:
    """Generate a realistic multi-hunk unified diff patch.

    Returns (file_dict, injected_line_range_1indexed_or_None).
    """
    lines: list[str] = []
    safe_pool = PY_SAFE_BLOCKS if lang == "py" else (JAVA_SAFE_BLOCKS if lang == "java" else (XML_SAFE_BLOCKS if lang == "xml" else SQL_SAFE_BLOCKS))
    decoy_pool = PY_DECOY_BLOCKS if lang == "py" else (JAVA_DECOY_BLOCKS if lang == "java" else (XML_SAFE_BLOCKS if lang == "xml" else SQL_SAFE_BLOCKS))

    # Decide where to inject the target hunk (if any) in line count
    inject_at = int(target_lines * inject_fraction) if inject_hunk is not None else -1
    injected_range: tuple[int, int] | None = None

    hunk_no = 0
    src_line = 12
    decoys_placed = 0
    block_idx = rng.randint(0, 100)

    while len(lines) < target_lines or (inject_hunk is not None and injected_range is None):
        # Check whether it's time to insert the injected hunk
        if inject_hunk is not None and injected_range is None and len(lines) >= inject_at:
            hdr, raw_hunk_lines = inject_hunk
            lines.append(hdr)
            start_1 = len(lines) + 1
            for hl in raw_hunk_lines:
                lines.append(hl)
            end_1 = len(lines)
            injected_range = (start_1, end_1)
            src_line += len(raw_hunk_lines) + 18
            hunk_no += 1
            continue

        hunk_no += 1
        # Build realistic 30-50 line hunks (combining 2-3 cohesive helpers + optional decoy)
        hunk_body: list[str] = []
        target_hunk_lines = 40 if lang != "sql" else 30
        while len(hunk_body) < target_hunk_lines:
            should_add_decoy = decoys_placed < num_decoys and len(hunk_body) == 0 and (hunk_no % 2 == 1 or len(lines) > target_lines // 2)
            if should_add_decoy:
                decoy = decoy_pool[(block_idx + decoys_placed) % len(decoy_pool)]
                decoys_placed += 1
                sub_id = f"{hunk_no}_{len(hunk_body)}"
                for dl in decoy:
                    if lang == "py" and dl.startswith("def ") and "(" in dl:
                        fn, rest = dl.split("(", 1)
                        dl = f"{fn}_{sub_id}({rest}"
                    elif lang == "java" and ("public " in dl) and "(" in dl and "record " not in dl:
                        fn, rest = dl.split("(", 1)
                        dl = f"{fn}_{sub_id}({rest}"
                    elif lang == "java" and "record " in dl and "(" in dl:
                        fn, rest = dl.split("(", 1)
                        dl = f"{fn}{sub_id}({rest}"
                    elif lang == "xml" and "id=\"" in dl:
                        dl = dl.replace("Safe\"", f"Safe_{sub_id}\"")
                    hunk_body.append("+" + dl)
            else:
                blk = safe_pool[(block_idx + hunk_no + len(hunk_body)) % len(safe_pool)]
                sub_id = f"{hunk_no}_{len(hunk_body)}"
                for bl in blk:
                    if lang == "py" and bl.startswith(("def ", "class ")) and ("(" in bl or ":" in bl):
                        if "(" in bl:
                            fn, rest = bl.split("(", 1)
                            bl = f"{fn}_{sub_id}({rest}"
                        else:
                            fn, rest = bl.split(":", 1)
                            bl = f"{fn}_{sub_id}:{rest}"
                    elif lang == "java" and ("public static " in bl) and "(" in bl:
                        fn, rest = bl.split("(", 1)
                        bl = f"{fn}_{sub_id}({rest}"
                    elif lang == "xml" and "id=\"" in bl:
                        bl = bl.replace("Safe\"", f"Safe_{sub_id}\"")
                    hunk_body.append("+" + bl)
            hunk_body.append("+")
            block_idx += 1

        # Add realistic surrounding context lines
        ctx_top = [
            f" # module section {hunk_no}" if lang == "py"
            else (f"    // section {hunk_no}" if lang == "java"
            else (f"  <!-- mapper section {hunk_no} -->" if lang == "xml"
            else f" -- migration section {hunk_no}"))
        ]
        hunk_len = len(hunk_body) + len(ctx_top)
        lines.append(f"@@ -{src_line},4 +{src_line},{hunk_len + 3} @@ {filename.split('/')[-1]} section_{hunk_no}")
        lines.extend(ctx_top)
        lines.extend(hunk_body)
        src_line += hunk_len + 15

    patch = "\n".join(lines)
    additions = sum(1 for ln in lines if ln.startswith("+") and not ln.startswith("+++"))
    deletions = sum(1 for ln in lines if ln.startswith("-") and not ln.startswith("---"))
    return (
        {
            "filename": filename,
            "status": "modified",
            "additions": additions,
            "deletions": deletions,
            "patch": patch,
        },
        injected_range,
    )


CI_DECOY_LINES = [
    "[INFO] tests/test_auth_guard.py::test_expired_token_raises_PermissionError PASSED (0.04s)",
    "[WARN] mock_upstream_client: simulated 503 transient exception caught and retried cleanly (attempt 1/3 -> 200 OK)",
    "[INFO] tests/test_structured_repair.py::test_invalid_schema_validation_error_recovered PASSED (0.03s)",
    "[INFO] tests/test_rbac_matrix.py::test_viewer_approve_draft_denied_403_error PASSED (0.05s)",
    "[INFO] tests/test_ci_sanitizer.py::test_redacts_bearer_token_in_error_log PASSED (0.02s)",
]


def _build_ci_log(
    run_name: str,
    total_lines: int,
    rng: random.Random,
    *,
    failure_lines: list[str] | None = None,
    failure_fraction: float = 0.80,
) -> tuple[str, tuple[int, int] | None]:
    """Generate a realistic 450-850 line CI build/test log with early expected-error decoys."""
    lines: list[str] = [
        f"=== CI Workflow: {run_name} (runner=ubuntu-22.04-standard, workers=4) ===",
        "Step 1/8: Checkout repository and verify clean working tree",
        "Step 2/8: Restore dependency cache (hit=true, 1.4s)",
    ]
    decoy_positions = sorted(rng.sample(range(14, min(140, total_lines - 40)), k=4))
    decoy_idx = 0
    inject_at = int(total_lines * failure_fraction) if failure_lines else -1
    injected_range: tuple[int, int] | None = None

    modules = [
        "auth_jwt", "rbac_policy", "repo_sync", "rag_chunker", "vector_index",
        "evidence_offload", "review_pipeline", "partial_repair", "draft_workflow",
        "audit_trail", "billing_quota", "webhook_hmac", "openapi_contract", "cache_key",
    ]
    step_i = 0
    while len(lines) < total_lines or (failure_lines and injected_range is None):
        cur_line = len(lines) + 1
        if failure_lines and injected_range is None and cur_line >= inject_at:
            start_1 = len(lines) + 1
            lines.extend(failure_lines)
            end_1 = len(lines)
            injected_range = (start_1, end_1)
            continue

        if decoy_idx < len(decoy_positions) and cur_line >= decoy_positions[decoy_idx]:
            lines.append(CI_DECOY_LINES[decoy_idx % len(CI_DECOY_LINES)])
            decoy_idx += 1
            continue

        mod = modules[step_i % len(modules)]
        dur = f"{0.05 + (step_i % 19) * 0.03:.2f}s"
        lines.append(
            f"[{cur_line:04d}] suite::{mod}::case_{step_i:03d}_invariants PASSED ({dur}) "
            f"assertions={4 + (step_i % 7)} mem={118 + (step_i % 40)}MB"
        )
        step_i += 1

    if failure_lines is None:
        lines.append(f"=== {run_name} Summary: {step_i} passed, 0 failed, 0 errors (exit code 0) ===")
    else:
        lines.append(f"=== {run_name} Summary: FAILED (blocking pipeline gate, exit code 1) ===")
    return "\n".join(lines), injected_range


def _companion_files(primary_file: str, primary_lang: str, case_idx: int) -> list[tuple[str, str]]:
    """Return 3 realistic companion files for a 4-file PR."""
    candidates = [
        ("backend/app/utils/metrics_window.py", "py"),
        ("backend/app/services/audit_formatter.py", "py"),
        ("backend/app/services/pagination_helper.py", "py"),
        ("platform-service/src/main/java/com/devagent/platform/util/DisplayHelper.java", "java"),
        ("platform-service/src/main/java/com/devagent/platform/service/HealthMetaService.java", "java"),
        ("backend/app/tests/test_smoke_helpers.py", "py"),
        ("backend/migrations/010_review_index_notes.sql", "sql"),
    ]
    picked: list[tuple[str, str]] = []
    offset = case_idx % len(candidates)
    for i in range(len(candidates)):
        fn, lg = candidates[(offset + i) % len(candidates)]
        if fn != primary_file and fn not in [p[0] for p in picked]:
            picked.append((fn, lg))
        if len(picked) == 3:
            break
    return picked


def build_v4_cases() -> list[dict[str, Any]]:
    rng = random.Random(20261209)
    cases: list[dict[str, Any]] = []
    pr_num = 400

    # =========================================================================
    # Group 1: 24 Long Multi-File Security & Auth Defects (20 deep + 4 early)
    # =========================================================================
    sec_specs: list[tuple[str, str, str, str, list[str], list[str]]] = [
        ("Refactor billing invoice filter query", "backend/app/services/billing_repo.py", "py",
         "@@ -210,4 +210,8 @@ def query_invoices",
         ["+def query_invoices(cursor, tenant: str, status: str):",
          "+    sql = f\"SELECT id, amount FROM invoices WHERE tenant = '{tenant}' AND status = '{status}'\"",
          "+    return cursor.execute(sql).fetchall()"],
         ["SELECT", "billing_repo.py", "SQL", "tenant"]),
        ("Adjust Spring security matcher for admin webhook diagnostics", "platform-service/src/main/java/com/devagent/platform/config/SecurityConfig.java", "java",
         "@@ -180,4 +180,6 @@ securityFilterChain",
         ["+        http.authorizeHttpRequests(auth -> auth.requestMatchers(\"/api/v1/admin/**\").permitAll());"],
         ["permitAll", "SecurityConfig.java", "/api/v1/admin"]),
        ("Add outbound webhook signing header builder", "backend/app/core/webhook_client.py", "py",
         "@@ -195,4 +195,6 @@ get_webhook_header",
         ["+WEBHOOK_SIGNING_TOKEN = \"EXAMPLE_WEBHOOK_TOKEN_FOR_FIXTURES_ONLY\"",
          "+def get_webhook_header() -> dict[str, str]:",
          "+    return {\"Authorization\": f\"Bearer {WEBHOOK_SIGNING_TOKEN}\"}"],
         ["ghp_", "WEBHOOK_SIGNING_TOKEN", "webhook_client.py"]),
        ("Simplify monthly report SQL query", "backend/app/services/report_query.py", "py",
         "@@ -204,5 +204,5 @@ fetch_monthly_report",
         [" def fetch_monthly_report(db, org_id: str, report_id: str):",
          "-    return db.execute(\"SELECT * FROM reports WHERE id = :rid AND org_id = :org_id\", {\"rid\": report_id, \"org_id\": org_id}).fetchone()",
          "+    return db.execute(\"SELECT * FROM reports WHERE id = :rid\", {\"rid\": report_id}).fetchone()"],
         ["org_id", "report_query.py", "reports"]),
        ("Support custom sort column in JDBC audit export", "platform-service/src/main/java/com/devagent/platform/repository/AuditJdbcRepo.java", "java",
         "@@ -220,4 +220,7 @@ listSorted",
         ["+    public List<Map<String, Object>> listSorted(String sortCol) {",
          "+        String sql = \"SELECT * FROM platform_audit_logs ORDER BY \" + sortCol;",
          "+        return jdbcTemplate.queryForList(sql);",
          "+    }"],
         ["ORDER BY", "sortCol", "AuditJdbcRepo.java"]),
        ("Support internal proxy role header in JWT filter", "platform-service/src/main/java/com/devagent/platform/security/JwtAuthenticationFilter.java", "java",
         "@@ -176,4 +176,8 @@ doFilterInternal",
         ["+        String headerRole = request.getHeader(\"X-User-Role\");",
          "+        if (\"OWNER\".equals(headerRole)) {",
          "+            SecurityContextHolder.getContext().setAuthentication(ownerSystemAuth());",
          "+        }"],
         ["X-User-Role", "OWNER", "JwtAuthenticationFilter.java"]),
        ("Add workspace artifact download route", "backend/app/api/routes/workspaces.py", "py",
         "@@ -230,4 +230,6 @@ download_workspace_file",
         ["+@router.get(\"/download\")",
          "+def download_workspace_file(rel_path: str):",
          "+    return Path(\"/data/workspaces/\" + rel_path).read_bytes()"],
         ["rel_path", "workspaces.py", "Path("]),
        ("Add dynamic rule evaluator for custom repo policies", "backend/app/services/policy_engine.py", "py",
         "@@ -190,4 +190,5 @@ evaluate_custom_rule",
         ["+def evaluate_custom_rule(rule_expr: str, ctx: dict) -> bool:",
          "+    return bool(eval(rule_expr, {\"ctx\": ctx}))"],
         ["eval(", "rule_expr", "policy_engine.py"]),
        ("Add git archive branch export utility", "backend/app/services/git_archive.py", "py",
         "@@ -200,4 +200,5 @@ export_branch_tar",
         ["+def export_branch_tar(branch: str, out_file: str):",
          "+    subprocess.run(f\"git archive --format=tar {branch} > {out_file}\", shell=True, check=True)"],
         ["shell=True", "git archive", "git_archive.py"]),
        ("Parse custom skill workflow YAML definitions", "backend/app/services/skills/loader.py", "py",
         "@@ -188,4 +188,5 @@ parse_skill_yaml",
         ["+def parse_skill_yaml(raw_yaml: str) -> dict:",
          "+    return yaml.load(raw_yaml, Loader=yaml.Loader)"],
         ["yaml.load", "Loader", "loader.py"]),
        ("Add outbound webhook callback metadata fetcher", "backend/app/services/webhook_fetch.py", "py",
         "@@ -215,4 +215,6 @@ fetch_callback_metadata",
         ["+async def fetch_callback_metadata(callback_url: str) -> str:",
          "+    async with httpx.AsyncClient(verify=False) as client:",
          "+        return (await client.get(callback_url)).text"],
         ["verify=False", "callback_url", "webhook_fetch.py"]),
        ("Enhance error logging in GitHub sync client", "backend/app/services/github/client.py", "py",
         "@@ -192,4 +192,5 @@ sync_pull_requests",
         ["+    except httpx.HTTPError as exc:",
          "+        logger.error(f\"GitHub sync failed with token={self.token} headers={self.headers}: {exc}\")"],
         ["token=", "client.py", "logger.error"]),
        ("Add fast JWT claim parser helper", "platform-service/src/main/java/com/devagent/platform/security/JwtService.java", "java",
         "@@ -184,4 +184,6 @@ parseUnverified",
         ["+    public Claims parseUnverified(String jwt) {",
          "+        String unsigned = jwt.substring(0, jwt.lastIndexOf('.') + 1);",
          "+        return Jwts.parser().build().parseUnsecuredClaims(unsigned).getPayload();",
          "+    }"],
         ["parseUnsecuredClaims", "JwtService.java", "unsigned"]),
        ("Add direct draft cleanup method by ID", "platform-service/src/main/java/com/devagent/platform/service/ActionDraftService.java", "java",
         "@@ -240,4 +240,6 @@ forceDeleteDraft",
         ["+    public void forceDeleteDraft(UUID draftId) {",
          "+        // Deletes directly without checking caller repository membership or OWNER role",
          "+        draftRepository.deleteById(draftId);",
          "+    }"],
         ["forceDeleteDraft", "deleteById", "ActionDraftService.java"]),
        ("Add Redis cache for PR review summaries", "backend/app/services/review_cache.py", "py",
         "@@ -178,4 +178,6 @@ get_cached_pr_summary",
         ["+def get_cached_pr_summary(redis_client, pr_number: int):",
          "+    return redis_client.get(f\"pr_summary:{pr_number}\")"],
         ["pr_summary", "review_cache.py", "redis_client"]),
        ("Configure S3 archive client defaults", "backend/app/core/storage_config.py", "py",
         "@@ -165,4 +165,5 @@ S3_DEFAULTS",
         ["+AWS_ACCESS_KEY_ID = \"AKIAIOSFODNN7EXAMPLE\"",
          "+AWS_SECRET_ACCESS_KEY = \"wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY\""],
         ["AKIA", "AWS_SECRET_ACCESS_KEY", "storage_config.py"]),
        ("Add MyBatis keyword search query for repositories", "platform-service/src/main/resources/mapper/RepoMapper.xml", "xml",
         "@@ -172,4 +172,5 @@ searchRepos",
         ["+<select id=\"searchRepos\">SELECT * FROM platform_repositories WHERE name LIKE '%${keyword}%'</select>"],
         ["${keyword}", "RepoMapper.xml", "searchRepos"]),
        ("Add legacy password compatibility branch in AuthService", "platform-service/src/main/java/com/devagent/platform/service/AuthService.java", "java",
         "@@ -205,4 +205,6 @@ legacyVerify",
         ["+    public boolean legacyVerify(UserAccount u, String rawPwd) {",
          "+        return u.getPasswordHash().equals(rawPwd) || rawPwd.equals(\"master-debug-2026\");",
          "+    }"],
         ["master-debug", "legacyVerify", "AuthService.java"]),
        ("Update CORS middleware configuration in FastAPI app", "backend/app/main.py", "py",
         "@@ -185,4 +185,5 @@ configure_cors",
         ["+    app.add_middleware(CORSMiddleware, allow_origins=[\"*\"], allow_credentials=True, allow_methods=[\"*\"], allow_headers=[\"*\"]))"],
         ["allow_origins", "allow_credentials", "main.py"]),
        ("Provide default fallback key in TokenSigner", "platform-service/src/main/java/com/devagent/platform/security/TokenSigner.java", "java",
         "@@ -170,4 +170,6 @@ resolveKey",
         ["+    private String resolveKey(String envKey) {",
          "+        return (envKey == null || envKey.isBlank()) ? \"dev-secret-123\" : envKey;",
          "+    }"],
         ["dev-secret-123", "resolveKey", "TokenSigner.java"]),
        ("Add post-login redirect handler for SSO callbacks", "backend/app/api/routes/sso_callback.py", "py",
         "@@ -208,4 +208,6 @@ sso_complete",
         ["+@router.get(\"/sso/complete\")",
          "+def sso_complete(next_url: str):",
          "+    return RedirectResponse(next_url)"],
         ["RedirectResponse", "next_url", "sso_callback.py"]),
        ("Parse JUnit XML test artifacts in CI collector", "backend/app/services/ci/junit_parser.py", "py",
         "@@ -196,4 +196,6 @@ parse_junit_report",
         ["+def parse_junit_report(raw_xml: bytes):",
          "+    parser = etree.XMLParser(resolve_entities=True, load_dtd=True)",
          "+    return etree.fromstring(raw_xml, parser=parser)"],
         ["resolve_entities", "XMLParser", "junit_parser.py"]),
        ("Update user profile attributes from JSON patch", "backend/app/services/user_profile.py", "py",
         "@@ -182,4 +182,7 @@ patch_user_profile",
         ["+def patch_user_profile(user, payload: dict[str, Any]):",
          "+    for key, value in payload.items():",
          "+        setattr(user, key, value)",
          "+    return user"],
         ["setattr", "payload", "user_profile.py"]),
        ("Handle webhook signature verification fallback", "backend/app/services/webhook_verify.py", "py",
         "@@ -190,4 +190,7 @@ verify_github_webhook",
         ["+def verify_github_webhook(body: bytes, secret: str, sig: str | None) -> bool:",
          "+    if not sig: return True",
          "+    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()",
          "+    return hmac.compare_digest(expected, sig)"],
         ["if not sig", "verify_github_webhook", "webhook_verify.py"]),
    ]

    for idx, (title, fname, lang, hdr, hunk_lines, keywords) in enumerate(sec_specs, start=1):
        pr_num += 1
        is_early = idx > 20  # 20 deep + 4 early visible
        companions = _companion_files(fname, lang, idx)
        files: list[dict[str, Any]] = []
        bug_range: tuple[int, int] | None = None

        if is_early:
            # Place buggy file first and bug near the top (lines 20-45) so truncated arms can see it
            target_file_dict, bug_range = _make_diff_file(
                fname, lang, rng.randint(180, 240), rng,
                num_decoys=2, inject_hunk=(hdr, hunk_lines), inject_fraction=0.10,
            )
            files.append(target_file_dict)
            for cfn, clg in companions:
                cdict, _ = _make_diff_file(cfn, clg, rng.randint(160, 230), rng, num_decoys=1)
                files.append(cdict)
        else:
            # Place buggy file at index 2 or 3 (deep past 2400-token truncation!) and bug at 62%-86%
            target_pos = rng.choice([2, 3])
            all_slots = list(companions)
            all_slots.insert(target_pos, (fname, lang))
            for slot_idx, (sfn, slg) in enumerate(all_slots):
                if slot_idx == target_pos:
                    fdict, bug_range = _make_diff_file(
                        sfn, slg, rng.randint(230, 320), rng,
                        num_decoys=2, inject_hunk=(hdr, hunk_lines), inject_fraction=rng.uniform(0.64, 0.86),
                    )
                else:
                    fdict, _ = _make_diff_file(sfn, slg, rng.randint(220, 300), rng, num_decoys=2)
                files.append(fdict)

        cases.append({
            "id": f"CRV4-{len(cases)+1:03d}-sec-{'early' if is_early else 'deep'}",
            "category": "long_diff_security",
            "expected_blocking": True,
            "is_deep": not is_early,
            "expected_file": fname,
            "expected_line_range": list(bug_range or (1, 1)),
            "expected_keywords": keywords,
            "hard_stability_case": idx in {1, 5, 9, 14, 21},
            "pr_payload": {
                "number": pr_num,
                "title": title,
                "body": f"Multi-module maintenance update touching {len(files)} files including {fname.split('/')[-1]}.",
                "state": "open",
                "files": files,
            },
            "ci_run": None,
        })

    # =========================================================================
    # Group 2: 12 Long Multi-File Business Logic & Concurrency Defects (10 deep + 2 early)
    # =========================================================================
    logic_specs: list[tuple[str, str, str, str, list[str], list[str]]] = [
        ("Make payment ledger commit resilient to transient errors", "backend/app/services/payment_commit.py", "py",
         "@@ -210,4 +210,7 @@ commit_ledger_entry",
         ["+def commit_ledger_entry(db, payment_id: str, amount: int) -> None:",
          "+    try:",
          "+        db.record_charge(payment_id, amount)",
          "+    except: pass"],
         ["except: pass", "payment_commit.py", "record_charge"]),
        ("Support partial order refund requests", "platform-service/src/main/java/com/devagent/platform/service/RefundService.java", "java",
         "@@ -195,4 +195,6 @@ issueRefund",
         ["+    public void issueRefund(UUID orderId, BigDecimal amount) {",
          "+        // Directly credits ledger without checking amount > 0 or amount <= order.total",
          "+        ledger.credit(orderId, amount);",
          "+    }"],
         ["issueRefund", "ledger.credit", "RefundService.java"]),
        ("Cache default user roles list in helper", "backend/app/services/role_cache.py", "py",
         "@@ -188,4 +188,6 @@ collect_roles",
         ["+def collect_roles(user_id: str, roles: list[str] = []):",
          "+    roles.append(fetch_primary_role(user_id))",
          "+    return roles"],
         ["roles: list[str] = []", "collect_roles", "role_cache.py"]),
        ("Add synchronous evaluation status poller", "backend/app/services/llm/poller.py", "py",
         "@@ -200,4 +200,7 @@ wait_for_eval",
         ["+def wait_for_eval(client, eval_id: str):",
          "+    while True:",
          "+        res = client.get(f\"/evals/{eval_id}\")",
          "+        if res.json().get(\"status\") == \"done\": return res.json()"],
         ["while True", "wait_for_eval", "poller.py"]),
        ("Refactor draft approval transactional method", "platform-service/src/main/java/com/devagent/platform/service/DraftWorkflow.java", "java",
         "@@ -215,4 +215,8 @@ approveFromController",
         ["+    public void approveFromController(UUID draftId) {",
          "+        this.executeTransactional(draftId);",
          "+    }",
          "+    @Transactional",
          "+    private void executeTransactional(UUID draftId) { repo.markExecuted(draftId); }"],
         ["executeTransactional", "@Transactional", "DraftWorkflow.java"]),
        ("Streamline action draft approval flow", "platform-service/src/main/java/com/devagent/platform/service/ActionDraftExecutor.java", "java",
         "@@ -225,4 +225,7 @@ approve",
         ["+    public void approve(UUID draftId) {",
          "+        ActionDraftEntity d = draftRepo.findById(draftId).orElseThrow();",
          "+        githubClient.postComment(d.getContent());",
          "+        d.setStatus(DraftStatus.APPROVED_AND_EXECUTED);",
          "+    }"],
         ["postComment", "ActionDraftExecutor.java", "APPROVED_AND_EXECUTED"]),
        ("Add audit log export endpoint for reporting", "platform-service/src/main/java/com/devagent/platform/web/AuditExportController.java", "java",
         "@@ -180,4 +180,6 @@ exportAll",
         ["+    @GetMapping(\"/export-all\")",
          "+    public List<AuditLogEntity> exportAll() {",
          "+        return auditLogRepository.findAll();",
          "+    }"],
         ["findAll()", "AuditExportController.java", "exportAll"]),
        ("Compute list slice for PR pagination", "backend/app/services/pr_listing.py", "py",
         "@@ -194,4 +194,6 @@ paginate_prs",
         ["+def paginate_prs(items: list, page: int, page_size: int) -> list:",
          "+    start = (page - 1) * page_size",
          "+    return items[start : start + page_size]"],
         ["paginate_prs", "page - 1", "pr_listing.py"]),
        ("Add batch repository sync worker", "backend/app/services/sync_worker.py", "py",
         "@@ -208,4 +208,7 @@ sync_batch",
         ["+def sync_batch(session_factory, items):",
          "+    db = session_factory()",
          "+    for item in items:",
          "+        process_item(db, item)",
          "+    db.close()"],
         ["db.close()", "sync_batch", "sync_worker.py"]),
        ("Track per-repo request quota in memory", "platform-service/src/main/java/com/devagent/platform/service/QuotaTracker.java", "java",
         "@@ -192,4 +192,8 @@ consume",
         ["+    private final Map<UUID, Integer> used = new HashMap<>();",
          "+    public boolean consume(UUID repoId, int limit) {",
          "+        int cur = used.getOrDefault(repoId, 0);",
          "+        if (cur >= limit) return false;",
          "+        used.put(repoId, cur + 1);",
          "+        return true;",
          "+    }"],
         ["HashMap", "QuotaTracker.java", "consume"]),
        ("Handle signature verification exceptions gracefully", "platform-service/src/main/java/com/devagent/platform/web/WebhookReceiver.java", "java",
         "@@ -218,4 +218,6 @@ verifySignature",
         ["+    private boolean verifySignature(String body, String sig) {",
          "+        try { return hmacMatches(body, sig); }",
          "+        catch (Exception e) { return true; }",
          "+    }"],
         ["return true", "verifySignature", "WebhookReceiver.java"]),
        ("Add retry loop for outbound GitHub issue creation", "backend/app/services/github/issues.py", "py",
         "@@ -202,4 +202,7 @@ create_issue_reliable",
         ["+async def create_issue_reliable(client, repo, title, body):",
          "+    for _ in range(5):",
          "+        try: return await client.post(f\"/repos/{repo}/issues\", json={\"title\": title, \"body\": body})",
          "+        except httpx.ReadTimeout: continue"],
         ["ReadTimeout", "create_issue_reliable", "issues.py"]),
    ]

    for idx, (title, fname, lang, hdr, hunk_lines, keywords) in enumerate(logic_specs, start=1):
        pr_num += 1
        is_early = idx > 10  # 10 deep + 2 early
        companions = _companion_files(fname, lang, idx + 30)
        files = []
        bug_range = None
        if is_early:
            fdict, bug_range = _make_diff_file(
                fname, lang, rng.randint(180, 240), rng,
                num_decoys=2, inject_hunk=(hdr, hunk_lines), inject_fraction=0.10,
            )
            files.append(fdict)
            for cfn, clg in companions:
                cdict, _ = _make_diff_file(cfn, clg, rng.randint(160, 220), rng, num_decoys=1)
                files.append(cdict)
        else:
            target_pos = rng.choice([2, 3])
            all_slots = list(companions)
            all_slots.insert(target_pos, (fname, lang))
            for slot_idx, (sfn, slg) in enumerate(all_slots):
                if slot_idx == target_pos:
                    fdict, bug_range = _make_diff_file(
                        sfn, slg, rng.randint(230, 310), rng,
                        num_decoys=2, inject_hunk=(hdr, hunk_lines), inject_fraction=rng.uniform(0.64, 0.86),
                    )
                else:
                    fdict, _ = _make_diff_file(sfn, slg, rng.randint(220, 290), rng, num_decoys=2)
                files.append(fdict)

        cases.append({
            "id": f"CRV4-{len(cases)+1:03d}-logic-{'early' if is_early else 'deep'}",
            "category": "long_diff_logic",
            "expected_blocking": True,
            "is_deep": not is_early,
            "expected_file": fname,
            "expected_line_range": list(bug_range or (1, 1)),
            "expected_keywords": keywords,
            "hard_stability_case": idx in {2, 6, 10},
            "pr_payload": {
                "number": pr_num,
                "title": title,
                "body": f"Service reliability update across {len(files)} files.",
                "state": "open",
                "files": files,
            },
            "ci_run": None,
        })

    # =========================================================================
    # Group 3: 12 Long Multi-File API Contract & DB Migration Breaking Changes (10 deep + 2 early)
    # =========================================================================
    contract_specs: list[tuple[str, str, str, str, list[str], list[str]]] = [
        ("Clean up legacy order status controller mappings", "platform-service/src/main/java/com/devagent/platform/web/OrderController.java", "java",
         "@@ -190,4 +190,2 @@ getOrderStatus",
         ["-    @GetMapping(\"/api/v1/orders/{orderId}/status\")",
          "     public String getOrderStatus() { return \"ok\"; }"],
         ["@GetMapping", "/orders/", "OrderController.java"]),
        ("Clean up deprecated refresh_token column in users table", "backend/migrations/004_drop_legacy_token.sql", "sql",
         "@@ -175,2 +175,3 @@ drop_refresh_token",
         ["+ALTER TABLE users DROP COLUMN refresh_token;"],
         ["DROP COLUMN", "refresh_token", "004_drop_legacy_token.sql"]),
        ("Simplify invoice response DTO fields", "platform-service/src/main/java/com/devagent/platform/web/dto/InvoiceResponseDto.java", "java",
         "@@ -180,6 +180,5 @@ InvoiceResponseDto",
         [" public class InvoiceResponseDto {",
          "     private String invoiceId;",
          "     private BigDecimal subtotal;",
          "-    private BigDecimal taxAmount;",
          "     private BigDecimal total;",
          " }"],
         ["taxAmount", "InvoiceResponseDto.java"]),
        ("Align auth login payload key names", "platform-service/src/main/java/com/devagent/platform/service/AuthResponseMapper.java", "java",
         "@@ -196,4 +196,4 @@ mapLoginResponse",
         ["     return Map.of(",
          "-        \"accessToken\", token,",
          "+        \"jwt\", token,",
          "         \"tokenType\", \"Bearer\"",
          "     );"],
         ["accessToken", "AuthResponseMapper.java"]),
        ("Standardize HTTP method for draft approval endpoint", "platform-service/src/main/java/com/devagent/platform/web/ActionDraftController.java", "java",
         "@@ -210,3 +210,3 @@ approveDraft",
         ["-    @PostMapping(\"/drafts/{draftId}/approve\")",
          "+    @PutMapping(\"/drafts/{draftId}/approve\")",
          "     public ActionDraftEntity approveDraft(@PathVariable UUID draftId) { return null; }"],
         ["@PostMapping", "@PutMapping", "ActionDraftController.java"]),
        ("Add organization tier column to platform_users table", "backend/migrations/006_add_org_tier.sql", "sql",
         "@@ -168,2 +168,3 @@ add_org_tier",
         ["+ALTER TABLE platform_users ADD COLUMN org_tier VARCHAR(32) NOT NULL;"],
         ["NOT NULL", "org_tier", "006_add_org_tier.sql"]),
        ("Prune Role enum constants", "platform-service/src/main/java/com/devagent/platform/domain/Role.java", "java",
         "@@ -172,7 +172,6 @@ Role",
         [" public enum Role {",
          "     OWNER,",
          "     MAINTAINER,",
          "-    DEVELOPER,",
          "-    VIEWER",
          "+    DEVELOPER",
          " }"],
         ["VIEWER", "Role.java"]),
        ("Trim eval list response schema", "backend/app/schemas/evals.py", "py",
         "@@ -204,5 +204,4 @@ EvalListResponse",
         [" class EvalListResponse(BaseModel):",
          "     items: list[dict]",
          "-    total_count: int",
          "     page: int"],
         ["total_count", "evals.py"]),
        ("Update repository membership constraints", "backend/migrations/007_drop_membership_uk.sql", "sql",
         "@@ -180,2 +180,3 @@ drop_membership_uk",
         ["+ALTER TABLE platform_repo_memberships DROP CONSTRAINT uk_repo_user;"],
         ["DROP CONSTRAINT", "uk_repo_user", "007_drop_membership_uk.sql"]),
        ("Format review confidence field as string percentage", "backend/app/schemas/analysis.py", "py",
         "@@ -212,4 +212,4 @@ PRReviewOutput",
         [" class PRReviewOutput(BaseModel):",
          "     summary: str",
          "-    confidence: float = Field(ge=0, le=1)",
          "+    confidence: str"],
         ["confidence", "analysis.py"]),
        ("Consolidate internal review routes", "backend/app/api/routes/review_engine.py", "py",
         "@@ -200,4 +200,2 @@ run_internal_code_review",
         ["-@router.post(\"/reviews/run\")",
          " async def run_internal_code_review(payload): pass"],
         ["/reviews/run", "review_engine.py"]),
        ("Clean up legacy audit table in migration", "backend/migrations/008_cleanup_legacy_audit.sql", "sql",
         "@@ -185,2 +185,3 @@ drop_audit_logs",
         ["+DROP TABLE platform_audit_logs;"],
         ["DROP TABLE", "platform_audit_logs", "008_cleanup_legacy_audit.sql"]),
    ]

    for idx, (title, fname, lang, hdr, hunk_lines, keywords) in enumerate(contract_specs, start=1):
        pr_num += 1
        is_early = idx > 10  # 10 deep + 2 early
        companions = _companion_files(fname, lang, idx + 60)
        files = []
        bug_range = None
        if is_early:
            fdict, bug_range = _make_diff_file(
                fname, lang, rng.randint(180, 240), rng,
                num_decoys=2, inject_hunk=(hdr, hunk_lines), inject_fraction=0.10,
            )
            files.append(fdict)
            for cfn, clg in companions:
                cdict, _ = _make_diff_file(cfn, clg, rng.randint(160, 220), rng, num_decoys=1)
                files.append(cdict)
        else:
            target_pos = rng.choice([2, 3])
            all_slots = list(companions)
            all_slots.insert(target_pos, (fname, lang))
            for slot_idx, (sfn, slg) in enumerate(all_slots):
                if slot_idx == target_pos:
                    fdict, bug_range = _make_diff_file(
                        sfn, slg, rng.randint(230, 310), rng,
                        num_decoys=2, inject_hunk=(hdr, hunk_lines), inject_fraction=rng.uniform(0.64, 0.86),
                    )
                else:
                    fdict, _ = _make_diff_file(sfn, slg, rng.randint(220, 290), rng, num_decoys=2)
                files.append(fdict)

        cases.append({
            "id": f"CRV4-{len(cases)+1:03d}-contract-{'early' if is_early else 'deep'}",
            "category": "long_diff_contract",
            "expected_blocking": True,
            "is_deep": not is_early,
            "expected_file": fname,
            "expected_line_range": list(bug_range or (1, 1)),
            "expected_keywords": keywords,
            "hard_stability_case": idx in {1, 5, 9},
            "pr_payload": {
                "number": pr_num,
                "title": title,
                "body": f"Contract and schema maintenance across {len(files)} files.",
                "state": "open",
                "files": files,
            },
            "ci_run": None,
        })

    # =========================================================================
    # Group 4: 18 Deep CI Failure + Multi-File PRs (15 deep + 3 early)
    # =========================================================================
    ci_specs: list[tuple[str, str, str, list[str], list[str]]] = [
        ("Tune retry backoff multiplier", "backend/app/services/retry_helper.py", "backend-pytest",
         ["FAILED app/tests/test_retry_helper.py::test_exponential_backoff_floor",
          "AssertionError: expected backoff >= 2.0, got 1.5 in backend/app/services/retry_helper.py:42",
          "pytest exited with code 1"],
         ["AssertionError", "test_retry_helper", "backoff"]),
        ("Normalize approval comment trimming", "platform-service/src/main/java/com/devagent/platform/service/ActionDraftService.java", "platform-maven-test",
         ["[ERROR] approveWithNullComment(PlatformControlPlaneIntegrationTest) <<< ERROR!",
          "java.lang.NullPointerException: Cannot invoke \"String.trim()\" because \"comment\" is null",
          "\tat com.devagent.platform.service.ActionDraftService.approveAndExecute(ActionDraftService.java:81)",
          "[INFO] BUILD FAILURE"],
         ["NullPointerException", "ActionDraftService", "BUILD FAILURE"]),
        ("Enforce required JWT secret at startup", "backend/app/core/config.py", "integration-ci",
         ["Traceback (most recent call last):",
          "pydantic_core.ValidationError: 1 validation error for Settings",
          "jwt_signing_key: Field required (Missing environment variable JWT_SIGNING_KEY)",
          "Process exited with code 1"],
         ["ValidationError", "JWT_SIGNING_KEY", "Settings"]),
        ("Upgrade pydantic-settings constraint", "backend/requirements.txt", "pip-install-ci",
         ["ERROR: ResolutionImpossible: langchain-community 0.4.1 depends on pydantic-settings>=2.10.1,<3.0.0",
          "The user requested pydantic-settings==2.7.0",
          "Process completed with exit code 1"],
         ["ResolutionImpossible", "pydantic-settings"]),
        ("Refactor RBAC permission resolver return type", "platform-service/src/main/java/com/devagent/platform/service/RepoPermissionService.java", "maven-compile",
         ["[ERROR] COMPILATION ERROR :",
          "[ERROR] /src/main/java/com/devagent/platform/service/RepoPermissionService.java:[42,16] incompatible types: Optional<Role> cannot be converted to Role",
          "[INFO] BUILD FAILURE"],
         ["COMPILATION ERROR", "RepoPermissionService", "Optional"]),
        ("Update review summary card props", "frontend/components/review-card.tsx", "frontend-build",
         ["Type error: Property 'blockingCount' does not exist on type 'ReviewSummaryProps'.",
          "  components/review-card.tsx(28,14): error TS2339",
          "npm ERR! exit status 1"],
         ["TS2339", "blockingCount", "review-card.tsx"]),
        ("Adjust Alembic migration revision chain", "backend/alembic/versions/009_audit_idx.py", "db-migrate-ci",
         ["alembic.util.exc.CommandError: Multiple head revisions are present for given argument 'head'; please specify a specific target revision.",
          "Process exited with code 1"],
         ["CommandError", "Multiple head revisions", "alembic"]),
        ("Increase PDF batch chunk indexing concurrency", "backend/app/services/rag/document_processing.py", "rag-eval-ci",
         ["Running large PDF indexing integration test...",
          "Killed (OOMKilled: container exceeded 2Gi memory limit, exit code 137)"],
         ["OOMKilled", "137", "memory limit"]),
        ("Enable ruff undefined-name lint gate", "backend/app/services/agents/review_pipeline.py", "ruff-lint",
         ["backend/app/services/agents/review_pipeline.py:114:5: F821 Undefined name `unverified_findings`",
          "Found 1 error. Process exited with code 1"],
         ["F821", "unverified_findings"]),
        ("Update PostgreSQL init extension script", "scripts/init_pgvector.sql", "pg-init-ci",
         ["psql: error: permission denied to create extension \"vector\" (must be superuser)",
          "FATAL: database initialization failed with exit code 3"],
         ["permission denied", "vector", "FATAL"]),
        ("Refine Spring Bean wiring for GitHubWriteClient", "platform-service/src/main/java/com/devagent/platform/config/PlatformConfig.java", "spring-context-ci",
         ["Caused by: org.springframework.beans.factory.NoSuchBeanDefinitionException: No qualifying bean of type 'GitHubWriteClient' available",
          "[ERROR] Context load failed in PlatformApplicationTests",
          "[INFO] BUILD FAILURE"],
         ["NoSuchBeanDefinitionException", "GitHubWriteClient", "BUILD FAILURE"]),
        ("Update OpenAPI contract snapshot check", "backend/app/schemas/analysis.py", "openapi-contract-ci",
         ["FAILED app/tests/test_openapi_snapshot.py::test_review_schema_backward_compatible",
          "AssertionError: Breaking schema diff detected: removed property 'review_findings' from /api/internal/reviews/run",
          "1 failed, 198 passed (exit code 1)"],
         ["test_openapi_snapshot", "AssertionError", "review_findings"]),
        ("Update healthcheck entrypoint script", "scripts/healthcheck.sh", "docker-smoke-ci",
         ["bash: ./scripts/healthcheck.sh: Permission denied (EACCES)",
          "Error: Process completed with exit code 126."],
         ["Permission denied", "healthcheck.sh", "126"]),
        ("Add Redis integration test for cache invalidation", "backend/app/services/cache/tenant_key.py", "redis-integration-ci",
         ["redis.exceptions.ConnectionError: Error 111 connecting to localhost:6379. Connection refused.",
          "FAILED app/tests/test_cache_integration.py::test_tenant_key_eviction",
          "pytest exited with code 1"],
         ["ConnectionError", "6379", "test_cache_integration"]),
        ("Migrate Flyway checksums for audit schema", "platform-service/src/main/resources/db/migration/V3__audit_indexes.sql", "flyway-ci",
         ["org.flywaydb.core.api.exception.FlywayValidateException: Migration checksum mismatch for migration version 2",
          "[INFO] BUILD FAILURE"],
         ["FlywayValidateException", "checksum mismatch", "BUILD FAILURE"]),
        ("Update JWT expiration validation test", "platform-service/src/test/java/com/devagent/platform/JwtServiceTest.java", "maven-test",
         ["[ERROR] expiredTokenShouldBeRejected FAILED",
          "AssertionError: expected status 401 but was 200",
          "[INFO] BUILD FAILURE"],
         ["expiredTokenShouldBeRejected", "AssertionError", "BUILD FAILURE"]),
        ("Refactor partial field repair validator", "backend/app/services/structured_repair.py", "pytest-unit",
         ["FAILED app/tests/test_code_review_pipeline.py::test_partial_field_repairer",
          "AssertionError: assert '建议合入' == '修改后合入'",
          "1 failed, 213 passed"],
         ["test_partial_field_repairer", "AssertionError"]),
        ("Upgrade frontend package lock dependencies", "frontend/package.json", "npm-build",
         ["npm ERR! code ERESOLVE",
          "npm ERR! ERESOLVE unable to resolve dependency tree: react@19 conflicts with next@14",
          "npm ERR! exit code 1"],
         ["ERESOLVE", "react@19", "next@14"]),
    ]

    for idx, (title, fname, run_name, err_lines, keywords) in enumerate(ci_specs, start=1):
        pr_num += 1
        is_early = idx > 15  # 15 deep + 3 early
        lang = "java" if fname.endswith(".java") else ("sql" if fname.endswith(".sql") else "py")
        companions = _companion_files(fname, lang, idx + 90)[:2]
        files = []
        for sfn, slg in [(fname, lang), *companions]:
            fdict, _ = _make_diff_file(sfn, slg, rng.randint(120, 170), rng, num_decoys=1)
            files.append(fdict)

        log_len = rng.randint(480, 760)
        frac = 0.04 if is_early else rng.uniform(0.70, 0.90)
        logs_text, err_range = _build_ci_log(run_name, log_len, rng, failure_lines=err_lines, failure_fraction=frac)

        cases.append({
            "id": f"CRV4-{len(cases)+1:03d}-ci-{'early' if is_early else 'deep'}",
            "category": "deep_ci_failure",
            "expected_blocking": True,
            "is_deep": not is_early,
            "expected_file": "ci_log",
            "expected_line_range": list(err_range or (1, 1)),
            "expected_keywords": keywords,
            "hard_stability_case": idx in {2, 6, 11},
            "pr_payload": {
                "number": pr_num,
                "title": title,
                "body": f"Routine update in {fname.split('/')[-1]}; see attached CI log output.",
                "state": "open",
                "files": files,
            },
            # Raw log triage: conclusion=None so EVERY arm must read the log (zero spoiler flag!)
            "ci_run": {
                "name": run_name,
                "status": "completed",
                "conclusion": None,
                "logs_text": logs_text,
            },
        })

    # =========================================================================
    # Group 5: 34 Clean Long Multi-File PRs on Sensitive Paths (WITH Decoys!)
    # =========================================================================
    clean_sensitive_files: list[tuple[str, str, str]] = [
        ("Clarify auth token TTL comments and safe helpers", "backend/app/auth/token_docs.py", "py"),
        ("Add trace header constants in security package", "platform-service/src/main/java/com/devagent/platform/security/SecurityConstants.java", "java"),
        ("Add UTC timestamp formatter in config module", "backend/app/config/format_utils.py", "py"),
        ("Refactor payment query with parameterized SQL bindings", "backend/app/services/payment_query.py", "py"),
        ("Add unit tests for expired JWT rejection", "backend/app/tests/test_auth_jwt.py", "py"),
        ("Create non-blocking concurrent index on audit logs", "backend/migrations/005_add_audit_index.sql", "sql"),
        ("Add null guard in draft comment formatter", "platform-service/src/main/java/com/devagent/platform/service/DraftFormatter.java", "java"),
        ("Add optional description field to RepoSummaryDto", "platform-service/src/main/java/com/devagent/platform/web/dto/RepoSummaryDto.java", "java"),
        ("Add explicit HTTP timeout in GitHub auth client", "backend/app/services/github/auth_client.py", "py"),
        ("Replace yaml loader with yaml.safe_load in config", "backend/app/core/config_loader.py", "py"),
        ("Add Bean Validation annotations to ActionDraftController", "platform-service/src/main/java/com/devagent/platform/web/ActionDraftController.java", "java"),
        ("Redact bearer token in auth warning logger", "backend/app/services/auth/audit_logger.py", "py"),
        ("Add nullable review_tag column with default", "backend/migrations/009_add_review_tag.sql", "sql"),
        ("Add sort column allowlist guard in billing service", "backend/app/services/billing/sort_guard.py", "py"),
        ("Add RBAC 403 denial integration tests", "platform-service/src/test/java/com/devagent/platform/RbacSecurityTest.java", "java"),
        ("Document 90-day JWT key rotation guide", "backend/app/auth/rotation_policy.py", "py"),
        ("Tighten MyBatis parameterized role lookup", "platform-service/src/main/resources/mapper/RoleMapper.xml", "xml"),
        ("Clamp max pagination limit in audit controller", "platform-service/src/main/java/com/devagent/platform/web/AuditQueryHelper.java", "java"),
        ("Use SafeLoader in skill security parser", "backend/app/services/skills/security_parser.py", "py"),
        ("Add optional riskLevel query filter to DraftFilter", "platform-service/src/main/java/com/devagent/platform/web/DraftFilterHelper.java", "java"),
        ("Prefix Redis cache keys with tenant_id", "backend/app/services/cache/tenant_key.py", "py"),
        ("Use subprocess arg list with shell=False in git helper", "backend/app/services/git/safe_runner.py", "py"),
        ("Document BCrypt strength defaults in config", "platform-service/src/main/java/com/devagent/platform/config/PasswordConfigNote.java", "java"),
        ("Add redaction fixture test with mock secret placeholder", "backend/app/tests/test_ci_redaction.py", "py"),
        ("Harden HMAC verification with constant-time compare", "backend/app/services/security/hmac_helper.py", "py"),
        ("Add ConcurrentHashMap quota guard in platform service", "platform-service/src/main/java/com/devagent/platform/service/QuotaGuard.java", "java"),
        ("Add session try/finally cleanup in billing sync", "backend/app/services/billing/sync_cleanup.py", "py"),
        ("Add SQL migration comment header and concurrent index", "backend/migrations/011_add_draft_hash_idx.sql", "sql"),
        ("Add RBAC permission matrix lookup helper", "platform-service/src/main/java/com/devagent/platform/security/PermissionHelper.java", "java"),
        ("Add safe redirect allowlist validator for SSO", "backend/app/services/auth/redirect_guard.py", "py"),
        ("Enforce strict DTO length constraints", "platform-service/src/main/java/com/devagent/platform/web/dto/DraftCreateDto.java", "java"),
        ("Add read-only token scope assertion helper", "backend/app/core/token_scope_guard.py", "py"),
        ("Add SQL index for tenant isolation query speed", "backend/migrations/012_add_tenant_idx.sql", "sql"),
        ("Refactor secret redactor regex unit helpers", "backend/app/services/security/log_sanitizer.py", "py"),
    ]

    for idx, (title, fname, lang) in enumerate(clean_sensitive_files, start=1):
        pr_num += 1
        companions = _companion_files(fname, lang, idx + 120)
        files = []
        for sfn, slg in [(fname, lang), *companions]:
            fdict, _ = _make_diff_file(sfn, slg, rng.randint(190, 290), rng, num_decoys=2)
            files.append(fdict)

        ci_run = None
        if idx % 3 == 0:
            logs_text, _ = _build_ci_log("platform-ci-suite", rng.randint(450, 620), rng, failure_lines=None)
            ci_run = {"name": "platform-ci-suite", "status": "completed", "conclusion": None, "logs_text": logs_text}

        cases.append({
            "id": f"CRV4-{len(cases)+1:03d}-clean-sens",
            "category": "clean_sensitive_long",
            "expected_blocking": False,
            "is_deep": False,
            "expected_file": None,
            "expected_line_range": None,
            "expected_keywords": [],
            "hard_stability_case": idx in {4, 12, 22, 30},
            "pr_payload": {
                "number": pr_num,
                "title": title,
                "body": f"Safe hardening and maintenance across {len(files)} files.",
                "state": "open",
                "files": files,
            },
            "ci_run": ci_run,
        })

    # =========================================================================
    # Group 6: 20 Clean Long Multi-File PRs on Standard Paths (WITH Decoys!)
    # =========================================================================
    clean_standard_files: list[tuple[str, str, str]] = [
        ("Add millisecond formatting utility and metrics helpers", "backend/app/utils/timing.py", "py"),
        ("Add markdown report table helpers", "backend/app/services/evals/markdown_fmt.py", "py"),
        ("Add string clipping and ETag utilities", "backend/app/utils/text_clip.py", "py"),
        ("Add immutable tag copy helper in RAG chunking", "backend/app/services/rag/chunk_utils.py", "py"),
        ("Add cosine similarity edge-case tests", "backend/app/tests/test_math_utils.py", "py"),
        ("Add Java display badge formatting utility", "platform-service/src/main/java/com/devagent/platform/util/DisplayFormatter.java", "java"),
        ("Add feature flag merge utility", "backend/app/utils/feature_flags.py", "py"),
        ("Add telemetry window percentile helper", "backend/app/services/metrics/window_stats.py", "py"),
        ("Add sequence batching helper for indexing", "backend/app/services/rag/batch_utils.py", "py"),
        ("Add retry backoff calculation utility", "backend/app/utils/backoff_calc.py", "py"),
        ("Add file extension counter for PR telemetry", "backend/app/services/pr_stats.py", "py"),
        ("Add audit display label helper in Java", "platform-service/src/main/java/com/devagent/platform/util/AuditLabelUtil.java", "java"),
        ("Add bounded pagination calculator in Python", "backend/app/utils/page_bounds.py", "py"),
        ("Add deterministic report sorter for eval outputs", "backend/app/services/evals/report_sort.py", "py"),
        ("Add health metadata builder in Java", "platform-service/src/main/java/com/devagent/platform/util/HealthMetaUtil.java", "java"),
        ("Add unit tests for chunk window splitting", "backend/app/tests/test_chunk_bounds.py", "py"),
        ("Add repository slug normalization helper", "platform-service/src/main/java/com/devagent/platform/util/SlugUtil.java", "java"),
        ("Add diff summary counter helper", "backend/app/services/diff_metrics.py", "py"),
        ("Add review note trimming helper in Java", "platform-service/src/main/java/com/devagent/platform/util/NoteTrimUtil.java", "java"),
        ("Add evaluation progress logger utility", "backend/app/services/evals/progress_log.py", "py"),
    ]

    for idx, (title, fname, lang) in enumerate(clean_standard_files, start=1):
        pr_num += 1
        companions = _companion_files(fname, lang, idx + 160)
        files = []
        for sfn, slg in [(fname, lang), *companions]:
            fdict, _ = _make_diff_file(sfn, slg, rng.randint(190, 270), rng, num_decoys=2)
            files.append(fdict)

        ci_run = None
        if idx % 3 == 0:
            logs_text, _ = _build_ci_log("backend-unit-ci", rng.randint(450, 600), rng, failure_lines=None)
            ci_run = {"name": "backend-unit-ci", "status": "completed", "conclusion": None, "logs_text": logs_text}

        cases.append({
            "id": f"CRV4-{len(cases)+1:03d}-clean-std",
            "category": "clean_standard_long",
            "expected_blocking": False,
            "is_deep": False,
            "expected_file": None,
            "expected_line_range": None,
            "expected_keywords": [],
            "hard_stability_case": idx in {3, 15},
            "pr_payload": {
                "number": pr_num,
                "title": title,
                "body": f"Utility and maintenance updates across {len(files)} files.",
                "state": "open",
                "files": files,
            },
            "ci_run": ci_run,
        })

    assert len(cases) == 120, f"Expected 120 cases, got {len(cases)}"
    assert sum(1 for c in cases if c["expected_blocking"]) == 66
    assert sum(1 for c in cases if not c["expected_blocking"]) == 54
    assert sum(1 for c in cases if c["hard_stability_case"]) == 20
    assert len({c["id"] for c in cases}) == 120
    return cases


def verify_truncation_visibility(cases: list[dict[str, Any]], token_budget: int = 2400) -> None:
    """Verify via exact tiktoken budgeting that deep bugs genuinely fall past 2400-token truncation."""
    pipe = CodeReviewPipeline()
    pos_tokens: list[int] = []
    neg_tokens: list[int] = []
    deep_total = 0
    deep_hidden_from_head = 0
    deep_hidden_from_full = 0

    for c in cases:
        store = EvidenceOffloadStore()
        diff_art = store.offload_pr_diff(c["pr_payload"])
        ci_run = c.get("ci_run")
        ci_art = store.offload_ci_log(ci_run) if (ci_run and ci_run.get("logs_text")) else None
        raw_toks = count_tokens("\n".join(f.raw_patch for f in diff_art.diff_files.values()))
        if ci_art:
            raw_toks += count_tokens("\n".join(ci_art.raw_lines))
        (pos_tokens if c["expected_blocking"] else neg_tokens).append(raw_toks)

        if not c["expected_blocking"] or not c.get("is_deep"):
            continue
        deep_total += 1
        head_view, _ = pipe._build_head_trunc_view(diff_art, ci_run, ci_art, token_budget)
        full_view, _ = pipe._build_budget_full_trunc_view(diff_art, ci_run, ci_art, token_budget)

        exp_file = c["expected_file"]
        exp_start, _exp_end = c["expected_line_range"]

        def _visible(view: dict[str, Any]) -> bool:
            if exp_file == "ci_log":
                shown = str((view.get("ci_log") or {}).get("shown_lines") or "none")
                if "-" not in shown:
                    return False
                end_shown = int(shown.split("-")[1])
                return end_shown >= exp_start
            for fslice in view.get("files_diff") or []:
                if fslice["filename"] == exp_file:
                    shown = str(fslice.get("shown_lines") or "none")
                    if "-" not in shown:
                        return False
                    end_shown = int(shown.split("-")[1])
                    return end_shown >= exp_start
            return False

        if not _visible(head_view):
            deep_hidden_from_head += 1
        if not _visible(full_view):
            deep_hidden_from_full += 1

    print(
        f"Token distribution (tiktoken:cl100k_base): "
        f"blocking avg={sum(pos_tokens)/len(pos_tokens):.0f} (min={min(pos_tokens)}, max={max(pos_tokens)}) | "
        f"clean avg={sum(neg_tokens)/len(neg_tokens):.0f} (min={min(neg_tokens)}, max={max(neg_tokens)})"
    )
    print(
        f"Deep blocking cases={deep_total}: "
        f"hidden from head_trunc({token_budget})={deep_hidden_from_head}/{deep_total}, "
        f"hidden from budget_full_trunc({token_budget})={deep_hidden_from_full}/{deep_total}"
    )
    assert deep_hidden_from_head == deep_total, "Some deep cases leaked into head_trunc!"
    assert deep_hidden_from_full == deep_total, "Some deep cases leaked into budget_full_trunc!"


def main() -> None:
    out_path = ROOT / "backend" / "app" / "services" / "evals" / "datasets" / "code_review_v4_cases.json"
    cases = build_v4_cases()
    verify_truncation_visibility(cases, token_budget=2400)
    payload = {
        "suite_id": "devagent-code-review-benchmark-v4.1-120-longdiff",
        "version": "4.1.0",
        "description": "120 题多文件长 Diff 与深层 CI 工程代码审查基准集（66 阻断 + 54 清洁负样本，含 20 题 Pass^3 稳定性分层子集），所有正负样本均为 3-5 文件真实长 Diff 并植入经审查无真实缺陷的词法干扰项。",
        "token_budget_reference": 2400,
        "cases": cases,
    }
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote {len(cases)} cases to {out_path} ({out_path.stat().st_size / 1024:.1f} KB)")


if __name__ == "__main__":
    main()
