package com.devagent.platform.domain;

import jakarta.persistence.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Instant;
import java.util.HexFormat;
import java.util.UUID;

@Entity
@Table(name = "platform_action_drafts")
public class ActionDraftEntity {
    @Id
    @GeneratedValue(strategy = GenerationType.UUID)
    private UUID id;

    @Column(nullable = false, updatable = false)
    private UUID repositoryId;

    @Column(updatable = false)
    private UUID reviewRecordId;
    @Column(updatable = false, length = 160)
    private String prAuthorUsername;
    @Column(updatable = false, length = 80)
    private String headSha;

    public void bindReview(ReviewRecord review) {
        if (id != null || !repositoryId.equals(review.getRepositoryId())
                || !java.util.Objects.equals(targetNumber, review.getPrNumber())) {
            throw new IllegalArgumentException("Review target mismatch");
        }
        headSha = review.getHeadSha();
        prAuthorUsername = review.getPrAuthorUsername();
    }

    public String getHeadSha() { return headSha; }
    public String getPrAuthorUsername() { return prAuthorUsername; }


    @Column(nullable = false, updatable = false, length = 60)
    private String draftType;

    @Column(nullable = false, updatable = false, length = 60)
    private String targetType;

    @Column(updatable = false)
    private Integer targetNumber;

    @Column(nullable = false, updatable = false, length = 300)
    private String title;

    @Lob
    @Column(nullable = false, updatable = false)
    private String content;

    @Column(nullable = false, updatable = false, length = 32)
    private String riskLevel = "medium";

    /** Immutable SHA-256 binding draft payload; approval MUST present matching hash (HTTP 409 on mismatch). */
    @Column(nullable = false, updatable = false, length = 64)
    private String contentHash;

    @Enumerated(EnumType.STRING)
    @Column(nullable = false, length = 40)
    private DraftStatus status = DraftStatus.PENDING_CONFIRMATION;

    @Column(nullable = false, updatable = false)
    private UUID createdByUserId;

    @Column
    private UUID decidedByUserId;

    @Column(length = 500)
    private String decisionComment;

    @Lob
    @Column
    private String executionResultJson;

    @Column(nullable = false, updatable = false)
    private Instant createdAt = Instant.now();

    @Column
    private Instant decidedAt;

    public ActionDraftEntity() {}

    public ActionDraftEntity(
            UUID repositoryId,
            UUID reviewRecordId,
            String draftType,
            String targetType,
            Integer targetNumber,
            String title,
            String content,
            String riskLevel,
            UUID createdByUserId
    ) {
        this.repositoryId = repositoryId;
        this.reviewRecordId = reviewRecordId;
        this.draftType = draftType;
        this.targetType = targetType;
        this.targetNumber = targetNumber;
        this.title = title;
        this.content = content;
        this.riskLevel = riskLevel == null || riskLevel.isBlank() ? "medium" : riskLevel;
        this.createdByUserId = createdByUserId;
        this.contentHash = computeContentHash(
                repositoryId, draftType, targetType, targetNumber, title, content, this.riskLevel
        );
    }

    public static String computeContentHash(
            UUID repositoryId,
            String draftType,
            String targetType,
            Integer targetNumber,
            String title,
            String content,
            String riskLevel
    ) {
        String canonical = String.join(
                "\n",
                "repo=" + (repositoryId == null ? "" : repositoryId.toString()),
                "draftType=" + (draftType == null ? "" : draftType),
                "targetType=" + (targetType == null ? "" : targetType),
                "targetNumber=" + (targetNumber == null ? "" : targetNumber.toString()),
                "title=" + (title == null ? "" : title),
                "content=" + (content == null ? "" : content),
                "riskLevel=" + (riskLevel == null ? "" : riskLevel)
        );
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            return HexFormat.of().formatHex(md.digest(canonical.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("SHA-256 unavailable", e);
        }
    }

    public UUID getId() { return id; }
    public UUID getRepositoryId() { return repositoryId; }
    public UUID getReviewRecordId() { return reviewRecordId; }
    public String getDraftType() { return draftType; }
    public String getTargetType() { return targetType; }
    public Integer getTargetNumber() { return targetNumber; }
    public String getTitle() { return title; }
    public String getContent() { return content; }
    public String getRiskLevel() { return riskLevel; }
    public String getContentHash() { return contentHash; }
    public DraftStatus getStatus() { return status; }
    public void setStatus(DraftStatus status) { this.status = status; }
    public UUID getCreatedByUserId() { return createdByUserId; }
    public UUID getDecidedByUserId() { return decidedByUserId; }
    public void setDecidedByUserId(UUID decidedByUserId) { this.decidedByUserId = decidedByUserId; }
    public String getDecisionComment() { return decisionComment; }
    public void setDecisionComment(String decisionComment) { this.decisionComment = decisionComment; }
    public String getExecutionResultJson() { return executionResultJson; }
    public void setExecutionResultJson(String executionResultJson) { this.executionResultJson = executionResultJson; }
    public Instant getCreatedAt() { return createdAt; }
    public Instant getDecidedAt() { return decidedAt; }
    public void setDecidedAt(Instant decidedAt) { this.decidedAt = decidedAt; }
}
