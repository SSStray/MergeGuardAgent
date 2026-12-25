package com.devagent.platform;

import com.devagent.platform.client.AgentEngineClient;
import com.devagent.platform.client.GitHubWriteClient;
import com.devagent.platform.domain.ReviewRecord;
import com.devagent.platform.domain.ReviewStatus;
import com.devagent.platform.repository.ReviewRecordRepository;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest
@AutoConfigureMockMvc
class ReviewLifecycleAndAsyncTest {
    @Autowired private MockMvc mvc;
    @Autowired private ObjectMapper json;
    @Autowired private ReviewRecordRepository records;
    @MockBean private AgentEngineClient engine;
    @MockBean private GitHubWriteClient github;

    private String auth;
    private UUID repoId;
    private String username;
    private String base;

    private JsonNode postJson(String path, Map<String, ?> body, int expected) throws Exception {
        var request = post(path).contentType(MediaType.APPLICATION_JSON).content(json.writeValueAsBytes(body));
        if (auth != null) request.header(HttpHeaders.AUTHORIZATION, auth);
        var result = mvc.perform(request).andExpect(status().is(expected)).andReturn();
        return json.readTree(result.getResponse().getContentAsByteArray());
    }

    private String register(String user) throws Exception {
        return "Bearer " + postJson("/api/v1/auth/register", Map.of(
                "username", user, "email", user + "@example.org", "password", "TestPassword!",
                "role", "DEVELOPER"), 201).path("accessToken").asText();
    }

    @BeforeEach
    void setup() throws Exception {
        username = "review_" + UUID.randomUUID();
        auth = register(username);
        repoId = UUID.fromString(postJson("/api/v1/repos", Map.of(
                "owner", "review", "name", UUID.randomUUID().toString()), 201).get("id").asText());
        base = "/api/v1/repos/" + repoId;
    }

    private Map<String, Object> response() {
        return Map.of("review_id", "engine-result", "pr_report", Map.of(
                        "summary", "Reviewed", "merge_recommendation", "建议合入", "blocking_issues", List.of()),
                "offload_stats", Map.of("ci_artifact_id", "ci_abc", "diff_artifact_id", "diff_123"),
                "repair_trace", Map.of("final_valid", true),
                "action_draft_proposals", List.of(Map.of("title", "Review", "content", "Verify changes")));
    }

    private JsonNode trigger(boolean async, boolean force) throws Exception {
        return postJson(base + (async ? "/reviews/async" : "/reviews"),
                Map.of("prPayload", Map.of("number", 14), "headSha", "abc123",
                        "reviewerMode", "always", "forceRerun", force), async ? 202 : 200);
    }

    private JsonNode read(String id) throws Exception {
        var result = mvc.perform(get(base + "/reviews/" + id).header(HttpHeaders.AUTHORIZATION, auth))
                .andExpect(status().isOk()).andReturn();
        return json.readTree(result.getResponse().getContentAsByteArray());
    }

    private JsonNode awaitFinished(String id, ReviewStatus expected) throws Exception {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(10);
        while (System.nanoTime() < deadline) {
            var row = records.findById(UUID.fromString(id)).orElseThrow();
            if (row.getCompletedAt() != null) break;
            Thread.sleep(20);
        }
        JsonNode result = read(id);
        assertThat(result.path("status").asText()).isEqualTo(expected.name());
        assertThat(result.path("completedAt").isTextual()).isTrue();
        return result;
    }

    private String auditLog() throws Exception {
        return mvc.perform(get(base + "/audit-logs").header(HttpHeaders.AUTHORIZATION, auth))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
    }

    @Test
    void syncCallsEngineOnlyAfterRunningStateIsCommitted() throws Exception {
        when(engine.runCodeReview(any(), anyString(), anyString())).thenAnswer(call -> {
            assertThat(TransactionSynchronizationManager.isActualTransactionActive()).isFalse();
            ReviewRecord row = records.findByRepositoryIdOrderByCreatedAtDesc(repoId).get(0);
            assertThat(row.getStatus()).isEqualTo(ReviewStatus.RUNNING);
            assertThat(call.<Map<String, Object>>getArgument(0)).containsEntry("reviewer_mode", "always");
            return response();
        });
        assertThat(trigger(false, false).get("status").asText()).isEqualTo("COMPLETED");
    }

    @Test
    void asyncReturnsPendingWhileEngineIsBlockedAndCommitsDraftAndAudit() throws Exception {
        CountDownLatch started = new CountDownLatch(1);
        CountDownLatch release = new CountDownLatch(1);
        when(engine.runCodeReview(any(), anyString(), anyString())).thenAnswer(call -> {
            assertThat(TransactionSynchronizationManager.isActualTransactionActive()).isFalse();
            assertThat(Thread.currentThread().getName()).startsWith("review-worker-");
            started.countDown();
            assertThat(release.await(10, TimeUnit.SECONDS)).isTrue();
            return response();
        });
        JsonNode receipt = trigger(true, false);
        String id = receipt.get("reviewRecordId").asText();
        try {
            assertThat(receipt.get("status").asText()).isEqualTo("PENDING");
            assertThat(started.await(5, TimeUnit.SECONDS)).isTrue();
            assertThat(read(id).get("status").asText()).isEqualTo("RUNNING");
            JsonNode duplicate = trigger(true, false);
            assertThat(duplicate.get("deduplicated").asBoolean()).isTrue();
            assertThat(duplicate.get("reviewRecordId").asText()).isEqualTo(id);
        } finally {
            release.countDown();
        }
        var report = awaitFinished(id, ReviewStatus.COMPLETED);
        assertThat(report.get("reviewId")).isEqualTo(receipt.get("reviewId"));
        assertThat(report.at("/prReport/summary").asText()).isEqualTo("Reviewed");
        assertThat(report.at("/offloadStats/ci_artifact_id").asText()).isEqualTo("ci_abc");
        assertThat(report.at("/repairTrace/final_valid").asBoolean()).isTrue();
        assertThat(report.get("materializedDraftCount").asInt()).isEqualTo(1);
        assertThat(report.at("/pendingDrafts/0/status").asText()).isEqualTo("PENDING_CONFIRMATION");
        assertThat(auditLog()).contains("review.completed", "action_draft.create", id);
        verify(engine).runCodeReview(any(), anyString(), anyString());
    }

    @Test
    void completedReviewIsReusedUnlessForced() throws Exception {
        when(engine.runCodeReview(any(), anyString(), anyString())).thenReturn(response());
        var first = trigger(false, false);
        var repeat = trigger(false, false);
        assertThat(repeat.get("deduplicated").asBoolean()).isTrue();
        assertThat(repeat.get("reviewRecordId")).isEqualTo(first.get("reviewRecordId"));
        verify(engine).runCodeReview(any(), anyString(), anyString());
        var forced = trigger(false, true);
        assertThat(forced.get("reviewRecordId")).isNotEqualTo(first.get("reviewRecordId"));
        assertThat(forced.get("deduplicated").asBoolean()).isFalse();
        verify(engine, times(2)).runCodeReview(any(), anyString(), anyString());
    }

    @Test
    void simultaneousSubmissionsAdmitOneJob() throws Exception {
        when(engine.runCodeReview(any(), anyString(), anyString())).thenReturn(response());
        CountDownLatch start = new CountDownLatch(1);
        var callers = Executors.newFixedThreadPool(2);
        try {
            var left = callers.submit(() -> { start.await(); return trigger(true, false); });
            var right = callers.submit(() -> { start.await(); return trigger(true, false); });
            start.countDown();
            var a = left.get(10, TimeUnit.SECONDS);
            var b = right.get(10, TimeUnit.SECONDS);
            assertThat(a.get("reviewRecordId")).isEqualTo(b.get("reviewRecordId"));
            assertThat(a.get("deduplicated")).isNotEqualTo(b.get("deduplicated"));
            awaitFinished(a.get("reviewRecordId").asText(), ReviewStatus.COMPLETED);
            assertThat(records.findByRepositoryIdOrderByCreatedAtDesc(repoId)).hasSize(1);
            verify(engine).runCodeReview(any(), anyString(), anyString());
        } finally {
            callers.shutdownNow();
        }
    }

    @Test
    void failedCompletionRollsBackDraftAndSuccessAuditTogether() throws Exception {
        var malformed = new HashMap<>(response());
        malformed.put("repair_trace", List.of("invalid report metadata"));
        when(engine.runCodeReview(any(), anyString(), anyString())).thenReturn(malformed);
        postJson(base + "/reviews", Map.of("prPayload", Map.of("number", 15)), 409);
        ReviewRecord row = records.findByRepositoryIdOrderByCreatedAtDesc(repoId).get(0);
        assertThat(row.getStatus()).isEqualTo(ReviewStatus.FAILED);
        assertThat(read(row.getId().toString()).get("materializedDraftCount").asInt()).isZero();
        assertThat(auditLog()).contains("review.failed").doesNotContain("review.completed", "action_draft.create");
    }

    @Test
    void syncAndAsyncFailuresAreAuditedAndCanBeRetried() throws Exception {
        when(engine.runCodeReview(any(), anyString(), anyString()))
                .thenThrow(new IllegalStateException("Engine unreachable"))
                .thenThrow(new IllegalStateException("Async failed"))
                .thenReturn(response());
        postJson(base + "/reviews", Map.of("prPayload", Map.of("number", 14), "headSha", "abc123"), 409);
        var failed = records.findByRepositoryIdOrderByCreatedAtDesc(repoId).get(0);
        assertThat(failed.getStatus()).isEqualTo(ReviewStatus.FAILED);
        assertThat(failed.getErrorMessage()).isEqualTo("Engine unreachable");
        String id = trigger(true, false).get("reviewRecordId").asText();
        var result = awaitFinished(id, ReviewStatus.FAILED);
        assertThat(result.get("errorMessage").asText()).isEqualTo("Async failed");
        assertThat(auditLog()).contains("review.failed", failed.getId().toString(), id).doesNotContain("review.completed");
        assertThat(trigger(false, false).get("status").asText()).isEqualTo("COMPLETED");
    }

    @Test
    void onlyMembersCanReadLogAndArtifactMustBelongToRepository() throws Exception {
        when(engine.runCodeReview(any(), anyString(), anyString())).thenReturn(response());
        var id = trigger(false, false).get("reviewRecordId").asText();
        String path = base + "/evidence/ci_abc/log";
        String user = "reader_" + UUID.randomUUID();
        String reader = register(user);
        mvc.perform(get(path).header(HttpHeaders.AUTHORIZATION, reader)).andExpect(status().isForbidden());
        mvc.perform(get(base + "/reviews/" + id).header(HttpHeaders.AUTHORIZATION, reader))
                .andExpect(status().isForbidden());
        mvc.perform(get(base + "/evidence/ci_other/log").header(HttpHeaders.AUTHORIZATION, auth))
                .andExpect(status().isNotFound());
        verify(engine, never()).readOffloadedLog(anyString(), any(), anyInt(), anyInt(), anyInt(), anyInt());
        postJson(base + "/members", Map.of("username", user, "role", "VIEWER"), 200);
        when(engine.readOffloadedLog("ci_abc", 42, 1, 80, 12, 24)).thenReturn(Map.of("anchor", "ci_log:30-66"));
        mvc.perform(get(path).param("centerLine", "42").header(HttpHeaders.AUTHORIZATION, reader))
                .andExpect(status().isOk()).andExpect(jsonPath("$.anchor").value("ci_log:30-66"));
    }

    @Test
    void selfApprovalIsForbiddenAndStaleApprovalConflictsThroughHttp() throws Exception {
        when(engine.runCodeReview(any(), anyString(), anyString())).thenReturn(response());
        var first = postJson(base + "/reviews", Map.of("prAuthorUsername", username.toUpperCase(java.util.Locale.ROOT),
                "prPayload", Map.of("number", 12), "headSha", "a"), 200);
        var own = first.at("/pendingDrafts/0");
        postJson("/api/v1/drafts/" + own.get("id").asText() + "/approve",
                Map.of("contentHash", own.get("contentHash").asText()), 403);
        var other = postJson(base + "/reviews", Map.of("prPayload", Map.of("number", 15,
                "user", Map.of("login", "another"), "head", Map.of("sha", "b"))), 200);
        var draft = other.at("/pendingDrafts/0");
        postJson(base + "/reviews", Map.of("prPayload", Map.of("number", 15), "headSha", "c"), 200);
        postJson("/api/v1/drafts/" + draft.get("id").asText() + "/approve",
                Map.of("contentHash", draft.get("contentHash").asText()), 409);
        assertThat(auditLog()).contains("action_draft.sod_denied", "action_draft.stale_rejected");
        verifyNoInteractions(github);
    }
}
