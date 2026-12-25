package com.devagent.platform.service;

import com.devagent.platform.domain.*;
import com.devagent.platform.repository.*;
import com.devagent.platform.security.PlatformUserDetails;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClientResponseException;

import javax.sql.DataSource;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.*;

import static com.devagent.platform.domain.ReviewJobStatus.*;

@Service
public class ReviewJobQueueService {
    public record Claim(UUID id, UUID repoId, String owner, long token, String payload,
                        PlatformUserDetails actor, Role role) {}

    private final ReviewJobRepository jobs;
    private final ReviewRecordRepository records;
    private final RepositoryEntityRepository repos;
    private final UserAccountRepository users;
    private final RepoPermissionService permissions;
    private final ReviewOrchestrationService orchestration;
    private final AuditService audit;
    private final JdbcTemplate sql;
    private final boolean postgres;
    private final Optional<ReviewJobDispatcher> dispatcher;
    private final int cap;
    private final long leaseMs;
    private final long retryMs;

    public ReviewJobQueueService(ReviewJobRepository jobs, ReviewRecordRepository records,
            RepositoryEntityRepository repos, UserAccountRepository users, RepoPermissionService permissions,
            ReviewOrchestrationService orchestration, AuditService audit, JdbcTemplate sql, DataSource source,
            Optional<ReviewJobDispatcher> dispatcher,
            @Value("${devagent.queue.max-global-inflight:4}") int cap,
            @Value("${devagent.queue.lease-ms:60000}") long leaseMs,
            @Value("${devagent.queue.retry-base-ms:1000}") long retryMs) throws SQLException {
        this.jobs = jobs;
        this.records = records;
        this.repos = repos;
        this.users = users;
        this.permissions = permissions;
        this.orchestration = orchestration;
        this.audit = audit;
        this.sql = sql;
        this.dispatcher = dispatcher;
        try (var connection = source.getConnection()) {
            postgres = connection.getMetaData().getDatabaseProductName().equals("PostgreSQL");
        }
        if (cap < 1 || leaseMs < 3 || retryMs < 1) throw new IllegalArgumentException("Invalid queue configuration");
        this.cap = cap;
        this.leaseMs = leaseMs;
        this.retryMs = retryMs;
    }

    private Instant now() {
        // CURRENT_TIMESTAMP in PostgreSQL is fixed at transaction start, before any lock waits.
        return sql.queryForObject(postgres ? "select clock_timestamp()" : "select current_timestamp",
                Timestamp.class).toInstant();
    }

    public long heartbeatMs() { return leaseMs / 3; }

    @Transactional
    public Optional<Claim> claim(String worker) {
        return claimDue(null, worker);
    }

    @Transactional
    public Optional<Claim> claimById(UUID jobId, String worker) {
        return claimDue(Objects.requireNonNull(jobId), worker);
    }

    private Optional<Claim> claimDue(UUID jobId, String worker) {
        // Serialize only the global capacity decision and reservation, across JVMs.
        if (postgres) {
            sql.queryForList("select pg_advisory_xact_lock(72471312)");
        } else {
            sql.queryForList("select id from review_jobs order by created_at, id limit 1 for update");
        }
        Instant time = now();
        String lock = postgres ? " for update skip locked" : " for update";
        var expired = sql.queryForList("""
                select id from review_jobs where status='RUNNING' and lease_expires_at <= ?
                order by lease_expires_at limit 64""" + lock, UUID.class, Timestamp.from(time));
        for (UUID id : expired) {
            var job = jobs.findById(id).orElseThrow();
            releaseFailure(job, time, "Worker lease expired", true, true);
        }
        jobs.flush();
        int running = sql.queryForObject("""
                select count(*) from review_jobs where status='RUNNING' and lease_expires_at > ?
                """, Integer.class, Timestamp.from(time));
        if (running >= cap) return Optional.empty();
        String dueSql = "select id from review_jobs where status='QUEUED' and next_attempt_at <= CURRENT_TIMESTAMP";
        var due = jobId == null
                ? sql.queryForList(dueSql + " order by created_at asc, id limit 1" + lock, UUID.class)
                : sql.queryForList(dueSql + " and id=?" + lock, UUID.class, jobId);
        if (due.isEmpty()) return Optional.empty();

        var job = jobs.findById(due.get(0)).orElseThrow();
        var row = records.findById(job.getReviewRecordId()).orElseThrow();
        if (!orchestration.isCurrent(row)) {
            job.release(SUPERSEDED, time, null, 0);
            row.markSuperseded();
            return Optional.empty();
        }
        var actor = users.findById(row.getTriggeredByUserId()).filter(UserAccount::isEnabled)
                .map(PlatformUserDetails::new).orElse(null);
        var role = actor == null ? null : permissions.resolveEffectiveRole(actor, job.getRepositoryId()).orElse(null);
        if (role == null || !role.hasPermission(Permission.REVIEW_RUN)) {
            releaseFailure(job, time, "Review permission revoked", false, false);
            return Optional.empty();
        }
        job.claim(worker, now(), leaseMs);
        row.markRunning();
        return Optional.of(new Claim(job.getId(), job.getRepositoryId(), worker, job.getFencingToken(),
                job.getRequestPayloadJson(), actor, role));
    }

    @Transactional
    public boolean heartbeat(Claim claim) {
        var job = jobs.findLockedById(claim.id()).orElseThrow();
        Instant time = now();
        if (!job.owns(claim.owner(), claim.token(), time)) return false;
        job.renew(time, leaseMs);
        return true;
    }

    @Transactional
    public boolean complete(Claim claim, Map<String, Object> response) {
        repos.findForReviewById(claim.repoId()).orElseThrow();
        var job = jobs.findLockedById(claim.id()).orElseThrow();
        Instant time = now();
        if (!job.owns(claim.owner(), claim.token(), time)) return false;
        var row = records.findById(job.getReviewRecordId()).orElseThrow();
        if (!orchestration.isCurrent(row)) {
            job.release(SUPERSEDED, time, null, 0);
            row.markSuperseded();
            return false;
        }
        if (response == null || !(response.get("pr_report") instanceof Map<?, ?> report)) {
            throw new IllegalStateException("Missing engine review report");
        }
        orchestration.complete(claim.actor(), row, response, report);
        job.release(COMPLETED, time, null, 0);
        return true;
    }

    @Transactional
    public void fail(Claim claim, RuntimeException error) {
        var job = jobs.findLockedById(claim.id()).orElseThrow();
        Instant time = now();
        if (!job.owns(claim.owner(), claim.token(), time)) return;
        boolean retry = error instanceof ResourceAccessException;
        String message = error instanceof IllegalStateException ? error.getMessage() : error.getClass().getSimpleName();
        if (error instanceof RestClientResponseException http) {
            var status = http.getStatusCode();
            retry = status.value() == 429 || status.is5xxServerError();
            message = "Engine HTTP " + status.value();
        }
        releaseFailure(job, time, Objects.toString(message, "Review failed"), retry, false);
    }

    private void releaseFailure(ReviewJobEntity job, Instant time, String error, boolean retry, boolean expired) {
        var row = records.findById(job.getReviewRecordId()).orElseThrow();
        if (retry && job.getAttemptCount() < job.getMaxAttempts()) {
            // A reclaimed job must be due even in the transaction whose snapshot found it expired.
            long delay = expired ? 0 : retryMs * (1L << Math.min(20, job.getAttemptCount() - 1));
            job.release(QUEUED, expired ? job.getLeaseExpiresAt() : time, error, delay);
            row.retry();
        } else {
            job.release(DEAD_LETTER, time, error, 0);
            row.markFailed(error);
            // Failures during a sweep (including expired leases) have no broker delivery
            // to reject. Mirror every terminal transition to the DLX after commit.
            dispatcher.ifPresent(transport -> transport.afterCommit(job, true));
            var actor = users.findById(row.getTriggeredByUserId()).map(PlatformUserDetails::new).orElse(null);
            audit.recordInTransaction(actor, job.getRepositoryId(), "review.failed", "review_record",
                    row.getId().toString(), "failed", Map.of("attempts", job.getAttemptCount()));
        }
    }
}
