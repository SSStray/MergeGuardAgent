package com.devagent.platform;

import com.devagent.platform.client.*;
import com.devagent.platform.domain.*;
import com.devagent.platform.repository.*;
import com.devagent.platform.security.PlatformUserDetails;
import com.devagent.platform.service.*;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.HttpServerErrorException;

import javax.sql.DataSource;
import java.io.File;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicInteger;

import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;

@Tag("postgres")
@EnabledIfEnvironmentVariable(named = "DEVAGENT_EPHEMERAL_PG", matches = "true")
@SpringBootTest(properties = {"devagent.queue.workers=0", "devagent.queue.max-global-inflight=3",
        "devagent.queue.lease-ms=750", "devagent.queue.retry-base-ms=60", "devagent.queue.max-attempts=3"})
class ReviewQueuePostgresIT {
    @Autowired UserAccountRepository users;
    @Autowired RepositoryEntityRepository repos;
    @Autowired ReviewRecordRepository records;
    @Autowired ReviewJobRepository jobs;
    @Autowired ReviewOrchestrationService reviews;
    @Autowired ReviewJobQueueService queue;
    @Autowired ReviewJobWorker worker;
    @Autowired ActionDraftService actions;
    @Autowired AuditService audit;
    @Autowired JdbcTemplate sql;
    @Autowired DataSource source;
    @MockBean AgentEngineClient engine;
    @MockBean GitHubWriteClient github;
    static final Map<String, Object> report = new TreeMap<>();
    UUID repo;
    PlatformUserDetails owner;

    @BeforeEach
    void setup() {
        assertThat(sql.queryForObject("show server_version_num", String.class)).isEqualTo("160016");
        var name = UUID.randomUUID().toString();
        owner = new PlatformUserDetails(users.save(new UserAccount(name, name+"@example.org", "", Role.OWNER)));
        repo = repos.save(new RepositoryEntity("org", name, "main", owner.getUserId())).getId();
        when(engine.runCodeReview(any(), any(), any())).thenReturn(result());
    }

    @AfterAll
    static void save() throws Exception {
        new ObjectMapper().writeValue(new File("target/queue-results.json"), report);
    }

    Map<String, Object> result() {
        return Map.of("pr_report", Map.of("summary", "ok"), "action_draft_proposals",
                List.of(Map.of("content", "reviewed")));
    }

    UUID submit(int number, String sha) {
        return (UUID) reviews.triggerCodeReviewAsync(owner, repo, Map.of("number", number, "author", "other"),
                null, sha, null, false).get("reviewRecordId");
    }

    int count(String state) {
        return sql.queryForObject("select count(*) from review_jobs where repository_id=? and status=?",
                Integer.class, repo, state);
    }

    int drafts() {
        return sql.queryForObject("select count(*) from platform_action_drafts where repository_id=?", Integer.class, repo);
    }

    void drain(int threads) throws Exception {
        var pool = Executors.newFixedThreadPool(threads);
        var start = new CyclicBarrier(threads);
        var tasks = new ArrayList<Future<?>>();
        try {
            for (int n = 0; n < threads; n++) {
                tasks.add(pool.submit(() -> {
                    start.await(5, TimeUnit.SECONDS);
                    long until = System.nanoTime() + TimeUnit.SECONDS.toNanos(25);
                    do {
                        if (!worker.poll(Thread.currentThread().getName())) Thread.sleep(10);
                        if (System.nanoTime() > until) throw new AssertionError("Queue did not drain");
                    } while (count("RUNNING") + count("QUEUED") > 0);
                    return null;
                }));
            }
            for (var future : tasks) future.get(30, TimeUnit.SECONDS);
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    void contention() throws Exception {
        var seen = ConcurrentHashMap.newKeySet();
        var duplicates = new AtomicInteger();
        when(engine.runCodeReview(any(), any(), any())).thenAnswer(call -> {
            assertThat(TransactionSynchronizationManager.isActualTransactionActive()).isFalse();
            if (!seen.add(call.<Map<String, Object>>getArgument(0).get("pr_payload"))) duplicates.incrementAndGet();
            Thread.sleep(25);
            return result();
        });
        for (int i = 1; i <= 20; i++) submit(i, "first");
        drain(4);
        assertThat(count("COMPLETED")).isEqualTo(20);
        assertThat(drafts()).isEqualTo(20);
        assertThat(seen).hasSize(20);
        assertThat(duplicates.get()).isZero();
        report.put("contention", Map.of("workers", 4, "completed", count("COMPLETED"),
                "double_claims", duplicates.get(), "drafts", drafts()));
    }

    @Test
    void skipsRowLockedByIndependentTransaction() throws Exception {
        var first = submit(1, "one");
        var second = submit(2, "two");
        try (var c = source.getConnection()) {
            c.setAutoCommit(false);
            try (var s = c.prepareStatement("select id from review_jobs where review_record_id=? for update")) {
                s.setObject(1, first);
                s.executeQuery().close();
                var claim = CompletableFuture.supplyAsync(() -> queue.claim("other").orElseThrow()).get(3, TimeUnit.SECONDS);
                assertThat(claim.id()).isEqualTo(jobs.findByReviewRecordId(second).orElseThrow().getId());
                assertThat(queue.complete(claim, result())).isTrue();
            } finally {
                c.rollback();
            }
        }
        assertThat(worker.poll("other")).isTrue();
        report.put("skip_locked", Map.of("locked_first_row_skipped", true, "completed", count("COMPLETED")));
    }

    @Test
    void crashAndZombie() throws Exception {
        submit(22, "a");
        var lost = queue.claim("lost").orElseThrow();
        Thread.sleep(850);
        var replacement = queue.claim("replacement").orElseThrow();
        assertThat(replacement.id()).isEqualTo(lost.id());
        assertThat(replacement.token()).isGreaterThan(lost.token());
        assertThat(queue.heartbeat(lost)).isFalse();
        assertThat(queue.complete(lost, result())).isFalse();
        assertThat(queue.complete(replacement, result())).isTrue();
        assertThat(queue.complete(lost, result())).isFalse();
        assertThat(drafts()).isEqualTo(1);
        report.put("crash", Map.of("lost_tasks", 1-count("COMPLETED"), "duplicate_drafts", drafts()-1,
                "replacement_token", replacement.token()));
    }

    @Test
    void longCallRenews() throws Exception {
        submit(3, "h");
        var start = new CountDownLatch(1);
        var done = new CountDownLatch(1);
        when(engine.runCodeReview(any(), any(), any())).thenAnswer(call -> {
            start.countDown();
            assertThat(done.await(5, TimeUnit.SECONDS)).isTrue();
            return result();
        });
        var running = CompletableFuture.supplyAsync(() -> worker.poll("long"));
        try {
            assertThat(start.await(3, TimeUnit.SECONDS)).isTrue();
            Thread.sleep(1100);
            assertThat(queue.claim("contender")).isEmpty();
        } finally {
            done.countDown();
        }
        assertThat(running.get()).isTrue();
        assertThat(count("COMPLETED")).isOne();
        report.put("heartbeat", Map.of("lease_ms", 750, "blocked_ms", 1100, "drafts", drafts()));
    }

    @Test
    void storm() throws Exception {
        submit(1, "0");
        var started = new CountDownLatch(1);
        var resume = new CountDownLatch(1);
        when(engine.runCodeReview(any(), any(), any())).thenAnswer(call -> {
            started.countDown();
            assertThat(resume.await(10, TimeUnit.SECONDS)).isTrue();
            return result();
        });
        var first = CompletableFuture.supplyAsync(() -> worker.poll("old"));
        assertThat(started.await(3, TimeUnit.SECONDS)).isTrue();
        try {
            for (int i = 1; i < 50; i++) submit(1, "c" + i);
        } finally {
            resume.countDown();
        }
        assertThat(first.get()).isTrue();
        worker.poll("last");
        assertThat(count("SUPERSEDED")).isEqualTo(49);
        assertThat(count("COMPLETED")).isOne();
        assertThat(drafts()).isOne();
        int calls = mockingDetails(engine).getInvocations().size();
        assertThat(calls).isEqualTo(2);
        report.put("force_push", Map.of("webhooks", 50, "superseded", count("SUPERSEDED"),
                "engine_calls", calls, "reviews_avoided", 50-calls, "drafts", drafts()));
    }

    @Test
    void throttling() throws Exception {
        var active = new AtomicInteger();
        var peak = new AtomicInteger();
        var attempts = new ConcurrentHashMap<Integer, AtomicInteger>();
        when(engine.runCodeReview(any(), any(), any())).thenAnswer(call -> {
            var payload = (Map<?, ?>) call.<Map<String, Object>>getArgument(0).get("pr_payload");
            int n = (int) payload.get("number");
            peak.accumulateAndGet(active.incrementAndGet(), Math::max);
            try {
                Thread.sleep(40);
                int attempt = attempts.computeIfAbsent(n, k -> new AtomicInteger()).incrementAndGet();
                if (n == 12) throw new HttpServerErrorException(HttpStatus.SERVICE_UNAVAILABLE);
                if (attempt < 3) throw new HttpClientErrorException(HttpStatus.TOO_MANY_REQUESTS);
                return result();
            } finally {
                active.decrementAndGet();
            }
        });
        var first = submit(1, "s");
        var delays = new ArrayList<Long>();
        for (long expected : List.of(60L, 120L)) {
            assertThat(worker.poll("probe")).isTrue();
            var retry = jobs.findByReviewRecordId(first).orElseThrow();
            delays.add(Duration.between(retry.getUpdatedAt(), retry.getNextAttemptAt()).toMillis());
            assertThat(delays.get(delays.size()-1)).isEqualTo(expected);
            Thread.sleep(expected + 10);
        }
        for (int i = 2; i <= 12; i++) submit(i, "s");
        drain(6);
        assertThat(peak.get()).isBetween(2, 3);
        assertThat(count("COMPLETED")).isEqualTo(11);
        assertThat(count("DEAD_LETTER")).isOne();
        assertThat(drafts()).isEqualTo(11);
        assertThat(attempts.values()).allMatch(n -> n.get() == 3);
        report.put("throttle", Map.of("cap", 3, "peak", peak.get(), "backoff_ms", delays,
                "recovered", count("COMPLETED"), "dead_letter", count("DEAD_LETTER")));
    }

    @Test
    void abruptRestartComparison() throws Exception {
        var naive = new ThreadPoolTaskExecutor();
        naive.setCorePoolSize(2);
        naive.setMaxPoolSize(2);
        naive.setQueueCapacity(50);
        naive.initialize();
        var started = new CountDownLatch(2);
        try {
            for (int i = 1; i <= 20; i++) {
                var row = records.save(new ReviewRecord("mem_"+i, repo, i, owner.getUserId(), "old"));
                naive.execute(() -> {
                    row.markRunning();
                    records.save(row);
                    started.countDown();
                    try { new CountDownLatch(1).await(); }
                    catch (InterruptedException stop) { Thread.currentThread().interrupt(); }
                });
            }
            assertThat(started.await(4, TimeUnit.SECONDS)).isTrue();
            int dropped = naive.getThreadPoolExecutor().shutdownNow().size();
            int stuck = sql.queryForObject("select count(*) from platform_review_records where repository_id=? and status='RUNNING'",
                    Integer.class, repo);
            assertThat(dropped).isEqualTo(18);
            assertThat(stuck).isEqualTo(2);
            for (int i = 1; i <= 20; i++) submit(100+i, "new");
            queue.claim("abandoned-1").orElseThrow();
            queue.claim("abandoned-2").orElseThrow();
            Thread.sleep(850);
            drain(4);
            assertThat(count("COMPLETED")).isEqualTo(20);
            assertThat(drafts()).isEqualTo(20);
            report.put("restart", Map.of("memory_dropped", dropped, "memory_stuck", stuck,
                    "persistent_dropped", count("QUEUED"), "persistent_stuck", count("RUNNING"),
                    "persistent_completed", count("COMPLETED")));
        } finally {
            naive.shutdown();
        }
    }

    @Test
    void migratedStatusConstraintsAndApprovalChecks() {
        submit(16, "head1");
        worker.poll("first");
        var pending = actions.listDrafts(owner, repo, DraftStatus.PENDING_CONFIRMATION);
        assertThat(pending).hasSize(1);
        var old = pending.get(0);
        assertThat(old.getPrAuthorUsername()).isEqualTo("other");
        submit(16, "head2");
        assertThat(actions.listDrafts(owner, repo, DraftStatus.EXPIRED_STALE)).hasSize(1);
        assertThatThrownBy(() -> actions.approveAndExecute(owner, old.getId(), old.getContentHash(), ""))
                .isInstanceOf(IllegalStateException.class);
        worker.poll("second");
        reviews.triggerCodeReviewAsync(owner, repo, Map.of("number", 17, "author", owner.getUsername()),
                null, "own", null, false);
        worker.poll("third");
        var own = actions.listDrafts(owner, repo, DraftStatus.PENDING_CONFIRMATION).stream()
                .filter(d -> d.getTargetNumber() == 17).findFirst().orElseThrow();
        assertThatThrownBy(() -> actions.approveAndExecute(owner, own.getId(), own.getContentHash(), ""))
                .isInstanceOf(org.springframework.security.access.AccessDeniedException.class);
        assertThat(audit.listForRepo(repo)).extracting(AuditLogEntity::getAction)
                .contains("action_draft.sod_denied", "action_draft.stale_rejected");
        verifyNoInteractions(github);
        report.put("governance", Map.of("stale_rejections", 1, "author_denials", 1,
                "writes", mockingDetails(github).getInvocations().size()));
    }
}
