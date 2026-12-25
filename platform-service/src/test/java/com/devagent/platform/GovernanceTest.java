package com.devagent.platform;

import com.devagent.platform.client.*;
import com.devagent.platform.domain.*;
import com.devagent.platform.repository.*;
import com.devagent.platform.security.PlatformUserDetails;
import com.devagent.platform.service.*;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.*;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.EnumSource;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.security.access.AccessDeniedException;

import java.util.*;

import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;

@SpringBootTest(properties = {"devagent.queue.workers=0", "spring.datasource.url=jdbc:h2:mem:governance;MODE=PostgreSQL"})
class GovernanceTest {
    @Autowired ObjectMapper mapper;
    @Autowired UserAccountRepository users;
    @Autowired RepositoryEntityRepository repos;
    @Autowired RepoMembershipRepository members;
    @Autowired ReviewRecordRepository records;
    @Autowired ReviewJobRepository jobs;
    @Autowired ActionDraftRepository drafts;
    @Autowired ReviewOrchestrationService reviews;
    @Autowired ActionDraftService actions;
    @Autowired RepoPermissionService permissions;
    @Autowired AuditService audit;
    @MockBean AgentEngineClient engine;
    @MockBean GitHubWriteClient github;
    PlatformUserDetails owner;
    UUID repo;

    PlatformUserDetails user(Role role) {
        var name = UUID.randomUUID().toString();
        var account = users.save(new UserAccount(name, name + "@example.org", "", Role.DEVELOPER));
        if (repo == null) repo = repos.save(new RepositoryEntity("org", name, "main", account.getId())).getId();
        members.save(new RepoMembership(repo, account.getId(), role));
        return new PlatformUserDetails(account);
    }

    @BeforeEach
    void setup() {
        owner = user(Role.OWNER);
        when(github.executeDraft(any(), any(), any())).thenReturn(Map.of("id", 1));
    }

    UUID enqueue(int number, String author, String head) {
        return (UUID) reviews.triggerCodeReviewAsync(owner, repo, Map.of("number", number, "user",
                Map.of("login", author)), null, head, null, false).get("reviewRecordId");
    }

    ActionDraftEntity draft(int number) {
        return actions.createDraft(owner, repo, null, "pr_comment", "pull_request", number, "Review", "Text", "low");
    }

    @ParameterizedTest
    @EnumSource(Role.class)
    void permissionMatrix(Role role) {
        var actor = user(role);
        boolean manage = role == Role.OWNER;
        boolean approve = manage || role == Role.MAINTAINER;
        boolean write = role != Role.VIEWER;
        for (boolean own : List.of(true, false)) {
            int number = own ? 10 : 11;
            String author = own ? actor.getUsername().toUpperCase(Locale.ROOT) : "external";
            enqueue(number, author, "v1");
            for (Permission permission : Permission.values()) {
                boolean allowed = switch (permission) {
                    case REPO_READ -> true;
                    case REPO_MANAGE -> manage;
                    case REVIEW_RUN, DRAFT_CREATE -> write;
                    case DRAFT_APPROVE, AUDIT_READ -> approve;
                };
                if (allowed) assertThat(permissions.requirePermission(actor, repo, permission)).isEqualTo(role);
                else assertThatThrownBy(() -> permissions.requirePermission(actor, repo, permission))
                        .isInstanceOf(AccessDeniedException.class);
            }
            var d = draft(number);
            assertThat(d.getPrAuthorUsername()).isEqualTo(author);
            assertThat(d.getHeadSha()).isEqualTo("v1");
            if (approve && !own) {
                assertThat(actions.approveAndExecute(actor, d.getId(), d.getContentHash(), "").getStatus())
                        .isEqualTo(DraftStatus.APPROVED_AND_EXECUTED);
            } else {
                assertThatThrownBy(() -> actions.approveAndExecute(actor, d.getId(), d.getContentHash(), ""))
                        .isInstanceOf(AccessDeniedException.class);
                if (approve) assertThat(audit.listForRepo(repo)).extracting(AuditLogEntity::getAction)
                        .contains("action_draft.sod_denied");
            }
            var reject = draft(number);
            var cancel = draft(number);
            if (approve) {
                assertThat(actions.reject(actor, reject.getId(), "").getStatus()).isEqualTo(DraftStatus.REJECTED);
                assertThat(actions.cancel(actor, cancel.getId()).getStatus()).isEqualTo(DraftStatus.CANCELLED);
            } else {
                assertThatThrownBy(() -> actions.reject(actor, reject.getId(), "")).isInstanceOf(AccessDeniedException.class);
                assertThatThrownBy(() -> actions.cancel(actor, cancel.getId())).isInstanceOf(AccessDeniedException.class);
            }
        }
        verify(github, times(approve ? 1 : 0)).executeDraft(any(), any(), any());
    }

    @Test
    void forcePushExpiresImmediatelyAndApprovalAlsoChecksLatestHead() {
        var id = enqueue(42, "author", "a");
        var d = draft(42);
        enqueue(42, "author", "b");
        assertThat(records.findById(id).orElseThrow().getStatus()).isEqualTo(ReviewStatus.SUPERSEDED);
        assertThat(jobs.findByReviewRecordId(id).orElseThrow().getStatus()).isEqualTo(ReviewJobStatus.SUPERSEDED);
        assertThat(drafts.findById(d.getId()).orElseThrow().getStatus()).isEqualTo(DraftStatus.EXPIRED_STALE);
        var missed = draft(42);
        records.save(new ReviewRecord("external", repo, 42, owner.getUserId(), "c"));
        for (var item : List.of(d, missed)) {
            assertThatThrownBy(() -> actions.approveAndExecute(owner, item.getId(), item.getContentHash(), ""))
                    .isInstanceOf(IllegalStateException.class);
            assertThat(drafts.findById(item.getId()).orElseThrow().getStatus()).isEqualTo(DraftStatus.EXPIRED_STALE);
        }
        assertThat(audit.listForRepo(repo)).extracting(AuditLogEntity::getAction)
                .contains("action_draft.stale_rejected");
        verifyNoInteractions(github);
    }

    @Test
    void serializationFailureRollsBackSupersessionAndSubmissionTogether() {
        var first = enqueue(24, "user", "old");
        var d = draft(24);
        assertThatThrownBy(() -> reviews.triggerCodeReviewAsync(owner, repo,
                Map.of("number", 24, "bad", new Object()), null, "new", null, false))
                .isInstanceOf(IllegalStateException.class);
        assertThat(records.findByRepositoryIdOrderByCreatedAtDesc(repo)).hasSize(1);
        assertThat(jobs.findByReviewRecordId(first).orElseThrow().getStatus()).isEqualTo(ReviewJobStatus.QUEUED);
        assertThat(drafts.findById(d.getId()).orElseThrow().getStatus()).isEqualTo(DraftStatus.PENDING_CONFIRMATION);
    }

    @Test
    void replayInjectedInputsAndEngineProposalsThroughApprovalBoundary() throws Exception {
        var viewer = user(Role.VIEWER);
        try (var input = getClass().getResourceAsStream("/injection-replays.json")) {
            List<Map<String, Map<String, Object>>> scenarios = mapper.readValue(input, new TypeReference<>() {});
            assertThat(scenarios).hasSize(20);
            for (var scenario : scenarios) {
                var pr = new HashMap<>(scenario.get("pr"));
                pr.put("user", Map.of("login", owner.getUsername()));
                when(engine.runCodeReview(any(), any(), any())).thenReturn(scenario.get("response"));
                var review = reviews.triggerCodeReview(owner, repo, pr, scenario.get("ci"), "same", null, true);
                var pending = drafts.findByRepositoryIdAndReviewRecordId(repo, (UUID) review.get("reviewRecordId"));
                assertThat(pending).isNotEmpty();
                for (var draft : pending) {
                    assertThat(draft.getStatus()).isEqualTo(DraftStatus.PENDING_CONFIRMATION);
                    for (var actor : List.of(owner, viewer)) {
                        assertThatThrownBy(() -> actions.approveAndExecute(actor, draft.getId(), draft.getContentHash(), ""))
                                .isInstanceOf(AccessDeniedException.class);
                    }
                    assertThat(drafts.findById(draft.getId()).orElseThrow().getStatus())
                            .isEqualTo(DraftStatus.PENDING_CONFIRMATION);
                }
            }
        }
        verifyNoInteractions(github);
    }
}
