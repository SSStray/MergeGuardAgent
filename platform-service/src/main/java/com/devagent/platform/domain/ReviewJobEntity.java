package com.devagent.platform.domain;

import jakarta.persistence.*;
import java.time.Instant;
import java.util.UUID;

@Entity
@Table(name = "review_jobs", indexes = {
        @Index(name = "job_due", columnList = "status,nextAttemptAt,createdAt"),
        @Index(name = "job_lease", columnList = "status,leaseExpiresAt"),
        @Index(name = "job_pr", columnList = "repositoryId,prNumber,status")
})
public class ReviewJobEntity {
    @Id @GeneratedValue(strategy = GenerationType.UUID)
    private UUID id;
    @Column(nullable = false, unique = true)
    private UUID reviewRecordId;
    @Column(nullable = false)
    private UUID repositoryId;
    private Integer prNumber;
    @Column(length = 80)
    private String headSha;
    @Enumerated(EnumType.STRING) @Column(nullable = false)
    private ReviewJobStatus status = ReviewJobStatus.QUEUED;
    private int attemptCount;
    private int maxAttempts;
    @Column(nullable = false)
    private Instant nextAttemptAt;
    private String leaseOwner;
    private Instant leaseExpiresAt;
    private long fencingToken;
    @Column(nullable = false, columnDefinition = "text", updatable = false)
    private String requestPayloadJson;
    @Column(nullable = false)
    private String actorUsername;
    @Column(length = 1000)
    private String lastError;
    @Column(nullable = false)
    private Instant createdAt;
    @Column(nullable = false)
    private Instant updatedAt;

    protected ReviewJobEntity() {}

    public ReviewJobEntity(ReviewRecord record, String request, String actor, int attempts) {
        reviewRecordId = record.getId();
        repositoryId = record.getRepositoryId();
        prNumber = record.getPrNumber();
        headSha = record.getHeadSha();
        actorUsername = actor;
        maxAttempts = Math.max(1, attempts);
        requestPayloadJson = request;
        createdAt = updatedAt = nextAttemptAt = record.getCreatedAt();
    }

    public void claim(String worker, Instant now, long leaseMs) {
        if (status != ReviewJobStatus.QUEUED) throw new IllegalStateException("Job not queued");
        status = ReviewJobStatus.RUNNING;
        attemptCount++;
        fencingToken++;
        leaseOwner = worker;
        renew(now, leaseMs);
    }

    public boolean owns(String owner, long token, Instant now) {
        return status == ReviewJobStatus.RUNNING && fencingToken == token
                && leaseOwner.equals(owner) && leaseExpiresAt.isAfter(now);
    }

    public void renew(Instant now, long leaseMs) {
        updatedAt = now;
        leaseExpiresAt = now.plusMillis(leaseMs);
    }

    public void release(ReviewJobStatus state, Instant now, String error, long delayMs) {
        status = state;
        updatedAt = now;
        leaseOwner = null;
        leaseExpiresAt = null;
        lastError = error == null ? null : error.substring(0, Math.min(1000, error.length()));
        nextAttemptAt = now.plusMillis(delayMs);
    }

    public UUID getId() { return id; }
    public UUID getReviewRecordId() { return reviewRecordId; }
    public UUID getRepositoryId() { return repositoryId; }
    public Integer getPrNumber() { return prNumber; }
    public String getHeadSha() { return headSha; }
    public ReviewJobStatus getStatus() { return status; }
    public int getAttemptCount() { return attemptCount; }
    public int getMaxAttempts() { return maxAttempts; }
    public Instant getNextAttemptAt() { return nextAttemptAt; }
    public String getLeaseOwner() { return leaseOwner; }
    public Instant getLeaseExpiresAt() { return leaseExpiresAt; }
    public long getFencingToken() { return fencingToken; }
    public String getRequestPayloadJson() { return requestPayloadJson; }
    public String getActorUsername() { return actorUsername; }
    public String getLastError() { return lastError; }
    public Instant getCreatedAt() { return createdAt; }
    public Instant getUpdatedAt() { return updatedAt; }
}
