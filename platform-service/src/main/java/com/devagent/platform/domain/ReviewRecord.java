package com.devagent.platform.domain;

import jakarta.persistence.*;
import org.hibernate.annotations.ColumnDefault;
import java.time.Instant;
import java.util.UUID;

@Entity
@Table(name = "platform_review_records", indexes = {
        @Index(name = "idx_review_head", columnList = "repositoryId,prNumber,headSha,createdAt"),
        @Index(name = "idx_review_diff", columnList = "repositoryId,diffArtifactId"),
        @Index(name = "idx_review_log", columnList = "repositoryId,ciArtifactId")
})
public class ReviewRecord {
    @Id
    @GeneratedValue(strategy = GenerationType.UUID)
    private UUID id;

    @Column(nullable = false, unique = true, length = 80)
    private String reviewId;

    @Column(nullable = false)
    private UUID repositoryId;

    @Column
    private Integer prNumber;

    @Column(nullable = false)
    private UUID triggeredByUserId;

    @Column(nullable = false, length = 40)
    private String mergeRecommendation;

    @Column(nullable = false)
    private int blockingCount;

    @Lob
    @Column(nullable = false)
    private String reportJson;

    @Lob
    @Column(nullable = false)
    private String offloadStatsJson;

    @Lob
    @Column(nullable = false)
    private String repairTraceJson;

    @Column(nullable = false)
    private Instant createdAt = Instant.now();

    @Enumerated(EnumType.STRING)
    @ColumnDefault("'COMPLETED'")
    @Column(nullable = false, length = 16)
    private ReviewStatus status = ReviewStatus.COMPLETED;

    @Column(length = 80)
    private String headSha;
    @Column(length = 160)
    private String prAuthorUsername;

    public String getPrAuthorUsername() { return prAuthorUsername; }
    public void setPrAuthorUsername(String author) { prAuthorUsername = author; }

    // The repository lock serializes submissions. Preserve that order at database microsecond precision.
    public void orderAfter(Instant previous) {
        if (createdAt.isBefore(previous.plusNanos(1000))) createdAt = updatedAt = previous.plusNanos(1000);
    }

    public void markSuperseded() {
        status = ReviewStatus.SUPERSEDED;
        updatedAt = completedAt = Instant.now();
    }

    public void retry() {
        status = ReviewStatus.PENDING;
        updatedAt = Instant.now();
    }

    @Column(length = 80)
    private String engineReviewId;

    private String diffArtifactId;
    private String ciArtifactId;

    @Column(length = 1000)
    private String errorMessage;

    @ColumnDefault("CURRENT_TIMESTAMP")
    @Column(nullable = false)
    private Instant updatedAt = createdAt;
    private Instant completedAt;

    public ReviewRecord() {}

    public ReviewRecord(String reviewId, UUID repositoryId, Integer prNumber, UUID triggeredByUserId, String headSha) {
        this(reviewId, repositoryId, prNumber, triggeredByUserId, "暂缓", 0, "{}", "{}", "{}");
        this.headSha = headSha;
        this.status = ReviewStatus.PENDING;
        this.completedAt = null;
    }

    public ReviewRecord(
            String reviewId,
            UUID repositoryId,
            Integer prNumber,
            UUID triggeredByUserId,
            String mergeRecommendation,
            int blockingCount,
            String reportJson,
            String offloadStatsJson,
            String repairTraceJson
    ) {
        this.reviewId = reviewId;
        this.repositoryId = repositoryId;
        this.prNumber = prNumber;
        this.triggeredByUserId = triggeredByUserId;
        this.mergeRecommendation = mergeRecommendation;
        this.blockingCount = blockingCount;
        this.reportJson = reportJson;
        this.offloadStatsJson = offloadStatsJson;
        this.repairTraceJson = repairTraceJson;
        this.completedAt = createdAt;
    }

    public void markRunning() {
        if (status != ReviewStatus.PENDING) {
            throw new IllegalStateException("Only pending reviews can start");
        }
        status = ReviewStatus.RUNNING;
        updatedAt = Instant.now();
    }

    public void markCompleted(String engineReviewId, String recommendation, int blockers,
                              String reportJson, String offloadStatsJson, String repairTraceJson,
                              String diffArtifactId, String ciArtifactId) {
        if (status != ReviewStatus.RUNNING) {
            throw new IllegalStateException("Only running reviews can complete");
        }
        this.engineReviewId = engineReviewId;
        this.diffArtifactId = diffArtifactId;
        this.ciArtifactId = ciArtifactId;
        this.mergeRecommendation = recommendation;
        this.blockingCount = blockers;
        this.reportJson = reportJson;
        this.offloadStatsJson = offloadStatsJson;
        this.repairTraceJson = repairTraceJson;
        status = ReviewStatus.COMPLETED;
        updatedAt = completedAt = Instant.now();
    }

    public void markFailed(String error) {
        if (status != ReviewStatus.PENDING && status != ReviewStatus.RUNNING) {
            throw new IllegalStateException("Review already finished");
        }
        status = ReviewStatus.FAILED;
        errorMessage = error == null ? "Review failed" : error.substring(0, Math.min(error.length(), 1000));
        updatedAt = completedAt = Instant.now();
    }

    public ReviewStatus getStatus() { return status; }
    public String getHeadSha() { return headSha; }
    public String getEngineReviewId() { return engineReviewId; }
    public String getErrorMessage() { return errorMessage; }
    public Instant getUpdatedAt() { return updatedAt; }
    public Instant getCompletedAt() { return completedAt; }

    public UUID getId() { return id; }
    public String getReviewId() { return reviewId; }
    public UUID getRepositoryId() { return repositoryId; }
    public Integer getPrNumber() { return prNumber; }
    public UUID getTriggeredByUserId() { return triggeredByUserId; }
    public String getMergeRecommendation() { return mergeRecommendation; }
    public int getBlockingCount() { return blockingCount; }
    public String getReportJson() { return reportJson; }
    public String getOffloadStatsJson() { return offloadStatsJson; }
    public String getRepairTraceJson() { return repairTraceJson; }
    public Instant getCreatedAt() { return createdAt; }
}
