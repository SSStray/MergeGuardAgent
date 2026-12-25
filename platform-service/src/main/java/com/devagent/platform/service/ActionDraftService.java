package com.devagent.platform.service;

import com.devagent.platform.client.GitHubWriteClient;
import com.devagent.platform.domain.*;
import com.devagent.platform.repository.ActionDraftRepository;
import com.devagent.platform.repository.ReviewRecordRepository;
import com.devagent.platform.repository.RepositoryEntityRepository;
import com.devagent.platform.security.PlatformUserDetails;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.NoSuchElementException;
import java.util.UUID;

@Service
public class ActionDraftService {
    private final ReviewRecordRepository reviews;
    private final ActionDraftRepository draftRepository;
    private final RepositoryEntityRepository repositoryEntityRepository;
    private final RepoPermissionService permissionService;
    private final AuditService auditService;
    private final GitHubWriteClient gitHubWriteClient;
    private final ObjectMapper objectMapper;

    public ActionDraftService(
            ActionDraftRepository draftRepository, ReviewRecordRepository reviews,
            RepositoryEntityRepository repositoryEntityRepository,
            RepoPermissionService permissionService,
            AuditService auditService,
            GitHubWriteClient gitHubWriteClient,
            ObjectMapper objectMapper
    ) {
        this.reviews = reviews;
        this.draftRepository = draftRepository;
        this.repositoryEntityRepository = repositoryEntityRepository;
        this.permissionService = permissionService;
        this.auditService = auditService;
        this.gitHubWriteClient = gitHubWriteClient;
        this.objectMapper = objectMapper;
    }

    @Transactional
    public ActionDraftEntity createDraft(
            PlatformUserDetails actor,
            UUID repositoryId,
            UUID reviewRecordId,
            String draftType,
            String targetType,
            Integer targetNumber,
            String title,
            String content,
            String riskLevel
    ) {
        permissionService.requirePermission(actor, repositoryId, Permission.DRAFT_CREATE);
        repositoryEntityRepository.findForReviewById(repositoryId).orElseThrow();
        var review = reviewRecordId != null
                ? reviews.findByIdAndRepositoryId(reviewRecordId, repositoryId).orElseThrow()
                : reviews.findFirstByRepositoryIdAndPrNumberOrderByCreatedAtDesc(repositoryId, targetNumber).orElse(null);
        ActionDraftEntity draft = new ActionDraftEntity(
                repositoryId, reviewRecordId, draftType, targetType, targetNumber,
                title, content, riskLevel, actor.getUserId()
        );
        if (review != null) draft.bindReview(review);
        draftRepository.save(draft);
        auditService.recordInTransaction(
                actor,
                repositoryId,
                "action_draft.create",
                "action_draft",
                draft.getId().toString(),
                "success",
                Map.of(
                        "draftType", draftType,
                        "riskLevel", draft.getRiskLevel(),
                        "contentHash", draft.getContentHash()
                )
        );
        return draft;
    }

    @Transactional(readOnly = true)
    public List<ActionDraftEntity> listDrafts(PlatformUserDetails actor, UUID repositoryId, DraftStatus status) {
        permissionService.requirePermission(actor, repositoryId, Permission.REPO_READ);
        if (status != null) {
            return draftRepository.findByRepositoryIdAndStatusOrderByCreatedAtDesc(repositoryId, status);
        }
        return draftRepository.findByRepositoryIdOrderByCreatedAtDesc(repositoryId);
    }

    private static class StaleDraftException extends IllegalStateException {
        StaleDraftException() { super("PR head changed, request a new review"); }
    }

    @Transactional(noRollbackFor = StaleDraftException.class)
    public ActionDraftEntity approveAndExecute(
            PlatformUserDetails actor,
            UUID draftId,
            String expectedContentHash,
            String comment
    ) {
        // Always lock repository before draft, matching enqueue and completion order.
        UUID repoId = draftRepository.repositoryOf(draftId).orElseThrow();
        RepositoryEntity repo = repositoryEntityRepository.findForReviewById(repoId).orElseThrow();
        ActionDraftEntity draft = draftRepository.findLockedById(draftId)
                .orElseThrow(() -> new NoSuchElementException("草稿不存在：" + draftId));
        Role effectiveRole = permissionService.requirePermission(actor, draft.getRepositoryId(), Permission.DRAFT_APPROVE);
        var latest = reviews.findFirstByRepositoryIdAndPrNumberOrderByCreatedAtDesc(repoId, draft.getTargetNumber());
        if (actor.getUsername().equalsIgnoreCase(draft.getPrAuthorUsername())
                || latest.map(ReviewRecord::getPrAuthorUsername).filter(actor.getUsername()::equalsIgnoreCase).isPresent()) {
            auditService.record(actor, repoId, "action_draft.sod_denied", "action_draft",
                    draftId.toString(), "denied", Map.of());
            throw new AccessDeniedException("PR authors cannot approve their own write-back");
        }
        boolean stale = reviews.findFirstByRepositoryIdAndPrNumberAndHeadShaIsNotNullOrderByCreatedAtDesc(
                repoId, draft.getTargetNumber()).map(r -> !r.getHeadSha().equals(draft.getHeadSha())).orElse(false);
        if (draft.getStatus() == DraftStatus.EXPIRED_STALE
                || (stale && draft.getStatus() == DraftStatus.PENDING_CONFIRMATION)) {
            draft.setStatus(DraftStatus.EXPIRED_STALE);
            auditService.recordInTransaction(actor, repoId, "action_draft.stale_rejected", "action_draft",
                    draftId.toString(), "denied", Map.of());
            throw new StaleDraftException();
        }
        if (draft.getStatus() != DraftStatus.PENDING_CONFIRMATION) {
            throw new IllegalStateException("只有待审批状态的草稿允许放行执行，当前状态：" + draft.getStatus());
        }
        if (expectedContentHash == null || !expectedContentHash.trim().equals(draft.getContentHash())) {
            throw new IllegalStateException(
                    "审批内容哈希不匹配（期望 " + draft.getContentHash() + "），拒绝执行以防止审批内容被篡改"
            );
        }

        String idempotencyKey = "draft-" + draft.getId();
        draft.setDecidedByUserId(actor.getUserId());
        draft.setDecisionComment(comment);
        draft.setDecidedAt(Instant.now());

        try {
            Map<String, Object> receipt = gitHubWriteClient.executeDraft(repo, draft, idempotencyKey);
            draft.setStatus(DraftStatus.APPROVED_AND_EXECUTED);
            Map<String, Object> execResult = new LinkedHashMap<>();
            execResult.put("executed", true);
            execResult.put("idempotencyKey", idempotencyKey);
            execResult.put("contentHash", draft.getContentHash());
            execResult.put("draftType", draft.getDraftType());
            execResult.put("repository", repo.getFullName());
            execResult.put("targetNumber", draft.getTargetNumber() == null ? -1 : draft.getTargetNumber());
            execResult.put("approvedBy", actor.getUsername());
            execResult.put("approvedRole", effectiveRole.name());
            execResult.put("executedAt", Instant.now().toString());
            execResult.put("externalReceipt", receipt);
            draft.setExecutionResultJson(toJson(execResult));
            ActionDraftEntity saved = draftRepository.save(draft);
            auditService.record(
                    actor,
                    draft.getRepositoryId(),
                    "action_draft.approve_execute",
                    "action_draft",
                    draft.getId().toString(),
                    "success",
                    execResult
            );
            return saved;
        } catch (RuntimeException ex) {
            draft.setStatus(DraftStatus.EXECUTION_FAILED);
            Map<String, Object> failResult = new LinkedHashMap<>();
            failResult.put("executed", false);
            failResult.put("idempotencyKey", idempotencyKey);
            failResult.put("contentHash", draft.getContentHash());
            failResult.put("draftType", draft.getDraftType());
            failResult.put("repository", repo.getFullName());
            failResult.put("approvedBy", actor.getUsername());
            failResult.put("approvedRole", effectiveRole.name());
            failResult.put("failedAt", Instant.now().toString());
            failResult.put("error", ex.getMessage() == null ? ex.getClass().getSimpleName() : ex.getMessage());
            draft.setExecutionResultJson(toJson(failResult));
            ActionDraftEntity saved = draftRepository.save(draft);
            auditService.record(
                    actor,
                    draft.getRepositoryId(),
                    "action_draft.approve_execute",
                    "action_draft",
                    draft.getId().toString(),
                    "failed",
                    failResult
            );
            return saved;
        }
    }

    @Transactional
    public ActionDraftEntity reject(PlatformUserDetails actor, UUID draftId, String reason) {
        ActionDraftEntity draft = draftRepository.findLockedById(draftId)
                .orElseThrow(() -> new NoSuchElementException("草稿不存在：" + draftId));
        permissionService.requirePermission(actor, draft.getRepositoryId(), Permission.DRAFT_APPROVE);
        if (draft.getStatus() != DraftStatus.PENDING_CONFIRMATION) {
            throw new IllegalStateException("只有待审批状态的草稿允许驳回，当前状态：" + draft.getStatus());
        }
        draft.setStatus(DraftStatus.REJECTED);
        draft.setDecidedByUserId(actor.getUserId());
        draft.setDecisionComment(reason);
        draft.setDecidedAt(Instant.now());
        ActionDraftEntity saved = draftRepository.save(draft);
        auditService.record(
                actor,
                draft.getRepositoryId(),
                "action_draft.reject",
                "action_draft",
                draft.getId().toString(),
                "success",
                Map.of("reason", reason == null ? "" : reason, "contentHash", draft.getContentHash())
        );
        return saved;
    }

    @Transactional
    public ActionDraftEntity cancel(PlatformUserDetails actor, UUID draftId) {
        ActionDraftEntity draft = draftRepository.findLockedById(draftId)
                .orElseThrow(() -> new NoSuchElementException("草稿不存在：" + draftId));
        Role effectiveRole = permissionService.requirePermission(actor, draft.getRepositoryId(), Permission.DRAFT_CREATE);
        boolean isCreator = actor.getUserId().equals(draft.getCreatedByUserId());
        if (!isCreator && !effectiveRole.hasPermission(Permission.DRAFT_APPROVE)) {
            throw new AccessDeniedException("仅创建者或审批角色可取消该草稿");
        }
        if (draft.getStatus() != DraftStatus.PENDING_CONFIRMATION) {
            throw new IllegalStateException("当前状态无法取消：" + draft.getStatus());
        }
        draft.setStatus(DraftStatus.CANCELLED);
        draft.setDecidedByUserId(actor.getUserId());
        draft.setDecidedAt(Instant.now());
        ActionDraftEntity saved = draftRepository.save(draft);
        auditService.record(actor, draft.getRepositoryId(), "action_draft.cancel", "action_draft", draft.getId().toString(), "success", Map.of());
        return saved;
    }

    private String toJson(Map<String, Object> value) {
        try {
            return objectMapper.writeValueAsString(value);
        } catch (JsonProcessingException e) {
            return "{}";
        }
    }
}
