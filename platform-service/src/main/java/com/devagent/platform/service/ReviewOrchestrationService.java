package com.devagent.platform.service;

import com.devagent.platform.client.AgentEngineClient;
import com.devagent.platform.domain.*;
import com.devagent.platform.repository.ActionDraftRepository;
import com.devagent.platform.repository.RepositoryEntityRepository;
import com.devagent.platform.repository.ReviewJobRepository;
import com.devagent.platform.repository.ReviewRecordRepository;
import com.devagent.platform.security.PlatformUserDetails;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.*;

@Service
public class ReviewOrchestrationService {
    private static final Set<ReviewStatus> REUSABLE = EnumSet.of(
            ReviewStatus.PENDING, ReviewStatus.RUNNING, ReviewStatus.COMPLETED);

    private final RepositoryEntityRepository repos;
    private final ReviewRecordRepository reviews;
    private final ActionDraftRepository drafts;
    private final RepoPermissionService permissions;
    private final ActionDraftService draftService;
    private final AgentEngineClient engine;
    private final AuditService audit;
    private final ObjectMapper mapper;
    private final TransactionTemplate tx;
    private final TransactionTemplate outsideTransaction;
    private final ReviewJobRepository jobs;
    private final int maxAttempts;
    private final Optional<ReviewJobDispatcher> dispatcher;
    private final Optional<RedisRateLimitGuard> guard;

    public ReviewOrchestrationService(
            RepositoryEntityRepository repos, ReviewRecordRepository reviews, ActionDraftRepository drafts,
            RepoPermissionService permissions, ActionDraftService draftService, AgentEngineClient engine,
            AuditService audit, ObjectMapper mapper, PlatformTransactionManager transactionManager,
            ReviewJobRepository jobs, Optional<ReviewJobDispatcher> dispatcher,
            Optional<RedisRateLimitGuard> guard, @Value("${devagent.queue.max-attempts:4}") int maxAttempts
    ) {
        this.repos = repos;
        this.reviews = reviews;
        this.drafts = drafts;
        this.permissions = permissions;
        this.draftService = draftService;
        this.engine = engine;
        this.audit = audit;
        this.mapper = mapper;
        this.jobs = jobs;
        this.dispatcher = dispatcher;
        this.guard = guard;
        this.maxAttempts = maxAttempts;
        this.tx = new TransactionTemplate(transactionManager);
        this.tx.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        this.outsideTransaction = new TransactionTemplate(transactionManager);
        this.outsideTransaction.setPropagationBehavior(TransactionDefinition.PROPAGATION_NOT_SUPPORTED);
    }

    private record Submission(UUID repoId, UUID id, String reviewId, ReviewStatus status, boolean duplicate,
                              PlatformUserDetails actor, Role role, Map<String, Object> request) {
        Map<String, Object> receipt() {
            return Map.of("reviewRecordId", id, "reviewId", reviewId, "status", status.name(),
                    "deduplicated", duplicate);
        }
    }

    public Map<String, Object> triggerCodeReview(PlatformUserDetails actor, UUID repoId,
                                                  Map<String, Object> pr, Map<String, Object> ci) {
        return triggerCodeReview(actor, repoId, pr, ci, null, null, false);
    }

    public Map<String, Object> triggerCodeReview(PlatformUserDetails actor, UUID repoId,
                                                  Map<String, Object> pr, Map<String, Object> ci,
                                                  String headSha, String reviewerMode, Boolean forceRerun) {
        Submission job = submit(actor, repoId, pr, ci, headSha, reviewerMode, forceRerun, false);
        if (job.duplicate()) {
            Map<String, Object> existing = getReview(actor, repoId, job.id());
            existing.put("deduplicated", true);
            return existing;
        }
        return execute(job);
    }

    public Map<String, Object> triggerCodeReviewAsync(PlatformUserDetails actor, UUID repoId,
                                                       Map<String, Object> pr, Map<String, Object> ci,
                                                       String headSha, String reviewerMode, Boolean forceRerun) {
        return submit(actor, repoId, pr, ci, headSha, reviewerMode, forceRerun, true).receipt();
    }

    private static String text(Object value) {
        return value instanceof String str && !str.isBlank() ? str.strip() : null;
    }

    private static String author(Map<String, Object> pr) {
        String author = null;
        for (String key : List.of("user", "author", "prAuthorUsername", "pr_author_username", "author_login", "authorUsername")) {
            Object value = pr.get(key);
            String name = text(value instanceof Map<?, ?> info ? info.get("login") : value);
            if (name == null) continue;
            if (name.length() > 160 || (author != null && !author.equalsIgnoreCase(name))) {
                throw new IllegalArgumentException("Invalid or inconsistent PR author");
            }
            author = name;
        }
        return author;
    }

    private void supersede(UUID repoId, Integer number, String sha) {
        var active = EnumSet.of(ReviewJobStatus.QUEUED, ReviewJobStatus.RUNNING);
        for (var old : jobs.findByRepositoryIdAndPrNumberAndStatusIn(repoId, number, active)) {
            if (!sha.equals(old.getHeadSha())) {
                old.release(ReviewJobStatus.SUPERSEDED, Instant.now(), null, 0);
                find(repoId, old.getReviewRecordId()).markSuperseded();
            }
        }
        for (var draft : drafts.findByRepositoryIdAndTargetNumberAndStatus(
                repoId, number, DraftStatus.PENDING_CONFIRMATION)) {
            if (!sha.equals(draft.getHeadSha())) draft.setStatus(DraftStatus.EXPIRED_STALE);
        }
    }

    private Submission submit(PlatformUserDetails actor, UUID repoId, Map<String, Object> pr,
                              Map<String, Object> ci, String headSha, String reviewerMode, Boolean forceRerun,
                              boolean async) {
        String payloadSha = text(pr.get("head") instanceof Map<?, ?> head ? head.get("sha") : pr.get("head_sha"));
        if (text(headSha) != null && payloadSha != null && !payloadSha.equals(text(headSha))) {
            throw new IllegalArgumentException("Inconsistent PR head");
        }
        String sha = text(headSha) == null ? payloadSha : text(headSha);
        Integer number = pr.get("number") instanceof Number n ? n.intValue() : null;
        if (sha != null && (number == null || number < 1 || sha.length() > 80)) {
            throw new IllegalArgumentException("Invalid versioned PR");
        }
        return tx.execute(state -> {
            Role role = permissions.requirePermission(actor, repoId, Permission.REVIEW_RUN);
            guard.ifPresent(rate -> rate.check(repoId, actor.getUserId()));
            // Serialize lookup + insert across workers, releasing the lock before dispatch.
            RepositoryEntity repo = repos.findForReviewById(repoId)
                    .orElseThrow(() -> new NoSuchElementException("仓库不存在"));
            var latest = reviews.findFirstByRepositoryIdAndPrNumberOrderByCreatedAtDesc(repoId, number);
            String knownSha = reviews.findFirstByRepositoryIdAndPrNumberAndHeadShaIsNotNullOrderByCreatedAtDesc(
                    repoId, number).map(ReviewRecord::getHeadSha).orElse(null);
            if (knownSha != null && sha == null) {
                throw new IllegalArgumentException("Head SHA required for versioned PR");
            }
            String username = author(pr);
            String knownAuthor = latest.map(ReviewRecord::getPrAuthorUsername).orElse(null);
            if (knownAuthor != null && username != null && !knownAuthor.equalsIgnoreCase(username)) {
                throw new IllegalArgumentException("PR author cannot change");
            }
            if (sha != null && !sha.equals(knownSha)) supersede(repoId, number, sha);
            if (sha != null && sha.equals(knownSha) && !Boolean.TRUE.equals(forceRerun)
                    && latest.isPresent() && REUSABLE.contains(latest.get().getStatus())) {
                ReviewRecord row = latest.get();
                if (knownAuthor == null && username != null) row.setPrAuthorUsername(username);
                return new Submission(repoId, row.getId(), row.getReviewId(), row.getStatus(),
                        true, actor, role, Map.of());
            }
            ReviewRecord row = new ReviewRecord("rev_" + UUID.randomUUID(), repoId, number, actor.getUserId(), sha);
            row.setPrAuthorUsername(knownAuthor == null ? username : knownAuthor);
            latest.ifPresent(previous -> row.orderAfter(previous.getCreatedAt()));
            reviews.save(row);
            Map<String, Object> request = new HashMap<>();
            request.put("repo_id", repoId.toString());
            request.put("repo_full_name", repo.getFullName());
            request.put("pr_payload", pr);
            if (ci != null) request.put("ci_run", ci);
            if (reviewerMode != null) request.put("reviewer_mode", reviewerMode);
            if (async) {
                var job = jobs.save(new ReviewJobEntity(row, toJson(request), actor.getUsername(), maxAttempts));
                dispatcher.ifPresent(transport -> transport.afterCommit(job, false));
            }
            return new Submission(repoId, row.getId(), row.getReviewId(), row.getStatus(),
                    false, actor, role, request);
        });
    }

    private Map<String, Object> execute(Submission job) {
        try {
            tx.executeWithoutResult(state -> find(job.repoId(), job.id()).markRunning());
            Map<String, Object> response = outsideTransaction.execute(state -> engine.runCodeReview(
                    job.request(), job.actor().getUserId().toString(), job.role().name()));
            if (response == null || !(response.get("pr_report") instanceof Map<?, ?> report)) {
                throw new IllegalStateException("Missing engine review report");
            }
            return tx.execute(state -> {
                repos.findForReviewById(job.repoId()).orElseThrow();
                return complete(job.actor(), find(job.repoId(), job.id()), response, report);
            });
        } catch (RuntimeException ex) {
            fail(job, ex);
            throw ex;
        }
    }

    Map<String, Object> complete(PlatformUserDetails actor, ReviewRecord row,
                                 Map<String, Object> response, Map<?, ?> report) {
        if (!isCurrent(row)) {
            row.markSuperseded();
            return details(row, List.of());
        }
        int blockers = report.get("blocking_issues") instanceof List<?> list ? list.size() : 0;
        Map<?, ?> stats = response.get("offload_stats") instanceof Map<?, ?> map ? map : Map.of();
        row.markCompleted(Objects.toString(response.get("review_id"), null),
                Objects.toString(report.get("merge_recommendation"), "暂缓"), blockers,
                toJson(report), toJson(stats), toJson(response.get("repair_trace")),
                Objects.toString(stats.get("diff_artifact_id"), null), Objects.toString(stats.get("ci_artifact_id"), null));

        List<ActionDraftEntity> created = new ArrayList<>();
        if (response.get("action_draft_proposals") instanceof List<?> proposals) {
            for (Object item : proposals) {
                if (!(item instanceof Map<?, ?> map)) continue;
                created.add(draftService.createDraft(actor, row.getRepositoryId(), row.getId(),
                        Objects.toString(map.get("draft_type"), "pr_comment"),
                        Objects.toString(map.get("target_type"), "pull_request"),
                        map.get("target_number") instanceof Number num ? Integer.valueOf(num.intValue()) : row.getPrNumber(),
                        Objects.toString(map.get("title"), "代码审查建议草稿"),
                        Objects.toString(map.get("content"), ""),
                        Objects.toString(map.get("risk_level"), "medium")));
            }
        }
        audit.recordInTransaction(actor, row.getRepositoryId(), "review.completed", "review_record",
                row.getId().toString(), "success", Map.of("reviewId", row.getReviewId(),
                        "mergeRecommendation", row.getMergeRecommendation(), "blockingCount", blockers,
                        "materializedDrafts", created.size()));
        return details(row, created);
    }

    boolean isCurrent(ReviewRecord row) {
        return reviews.findFirstByRepositoryIdAndPrNumberAndHeadShaIsNotNullOrderByCreatedAtDesc(
                row.getRepositoryId(), row.getPrNumber())
                .map(latest -> latest.getHeadSha().equals(row.getHeadSha())).orElse(true);
    }

    private void fail(Submission job, RuntimeException error) {
        tx.executeWithoutResult(state -> {
            ReviewRecord row = find(job.repoId(), job.id());
            row.markFailed(Objects.toString(error.getMessage(), error.getClass().getSimpleName()));
            audit.recordInTransaction(job.actor(), job.repoId(), "review.failed", "review_record",
                    job.id().toString(), "failed", Map.of("reviewId", job.reviewId(),
                            "errorType", error.getClass().getSimpleName()));
        });
    }

    private ReviewRecord find(UUID repoId, UUID id) {
        return reviews.findByIdAndRepositoryId(id, repoId)
                .orElseThrow(() -> new NoSuchElementException("审查记录不存在"));
    }

    public Map<String, Object> getReview(PlatformUserDetails actor, UUID repositoryId, UUID reviewRecordId) {
        permissions.requirePermission(actor, repositoryId, Permission.REPO_READ);
        return tx.execute(state -> details(find(repositoryId, reviewRecordId),
                drafts.findByRepositoryIdAndReviewRecordId(repositoryId, reviewRecordId)));
    }

    private Map<String, Object> details(ReviewRecord row, List<ActionDraftEntity> materialized) {
        Map<String, Object> result = new LinkedHashMap<>();
        result.put("reviewRecordId", row.getId());
        result.put("reviewId", row.getReviewId());
        result.put("engineReviewId", row.getEngineReviewId());
        result.put("status", row.getStatus().name());
        result.put("deduplicated", false);
        result.put("headSha", row.getHeadSha());
        result.put("prAuthorUsername", row.getPrAuthorUsername());
        result.put("prNumber", row.getPrNumber());
        result.put("createdAt", row.getCreatedAt());
        result.put("updatedAt", row.getUpdatedAt());
        result.put("completedAt", row.getCompletedAt());
        result.put("errorMessage", row.getErrorMessage());
        result.put("mergeRecommendation", row.getMergeRecommendation());
        result.put("blockingCount", row.getBlockingCount());
        result.put("prReport", parse(row.getReportJson()));
        result.put("offloadStats", parse(row.getOffloadStatsJson()));
        result.put("repairTrace", parse(row.getRepairTraceJson()));
        result.put("materializedDraftCount", materialized.size());
        result.put("pendingDrafts", materialized.stream()
                .filter(d -> d.getStatus() == DraftStatus.PENDING_CONFIRMATION)
                .map(d -> Map.of("id", d.getId(), "draftType", d.getDraftType(), "title", d.getTitle(),
                        "contentHash", d.getContentHash(), "status", d.getStatus().name())).toList());
        return result;
    }

    public List<ReviewRecord> listReviews(PlatformUserDetails actor, UUID repositoryId) {
        permissions.requirePermission(actor, repositoryId, Permission.REPO_READ);
        return tx.execute(state -> reviews.findByRepositoryIdOrderByCreatedAtDesc(repositoryId));
    }

    public Map<String, Object> readAuditedDiff(PlatformUserDetails actor, UUID repositoryId,
                                                String artifactId, String filename, int startLine, int lineCount) {
        permissions.requirePermission(actor, repositoryId, Permission.REPO_READ);
        if (!reviews.existsByRepositoryIdAndDiffArtifactId(repositoryId, artifactId)) {
            throw new NoSuchElementException("Diff evidence not found");
        }
        return engine.readOffloadedDiff(artifactId, filename, startLine, lineCount);
    }

    public Map<String, Object> readAuditedLog(PlatformUserDetails actor, UUID repositoryId, String artifactId,
                                               Integer centerLine, int startLine, int lineCount, int before, int after) {
        permissions.requirePermission(actor, repositoryId, Permission.REPO_READ);
        if (!reviews.existsByRepositoryIdAndCiArtifactId(repositoryId, artifactId)) {
            throw new NoSuchElementException("CI evidence not found");
        }
        return engine.readOffloadedLog(artifactId, centerLine, startLine, lineCount, before, after);
    }

    private String toJson(Object value) {
        try {
            return value == null ? "{}" : mapper.writeValueAsString(value);
        } catch (JsonProcessingException ex) {
            throw new IllegalStateException("Cannot serialize review", ex);
        }
    }

    private Map<String, Object> parse(String json) {
        try {
            return mapper.readValue(json, new TypeReference<>() {});
        } catch (JsonProcessingException ex) {
            throw new IllegalStateException("Cannot read saved review", ex);
        }
    }
}
