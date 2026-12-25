package com.devagent.platform;

import com.devagent.platform.client.RestGitHubWriteClient;
import com.devagent.platform.config.SecurityStartupValidator;
import com.devagent.platform.domain.ActionDraftEntity;
import com.devagent.platform.domain.RepositoryEntity;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestClient;

import java.util.Map;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.*;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;

class RestGitHubWriteClientAndSecurityTest {

    @Test
    void t10_restGitHubWriteClientPostsPrCommentWithWriteTokenAndIdempotencyKey() {
        RestClient.Builder builder = RestClient.builder();
        MockRestServiceServer server = MockRestServiceServer.bindTo(builder).build();
        RestGitHubWriteClient client = new RestGitHubWriteClient(builder, "https://api.github.test", "ghp_real_write_token");

        UUID repoId = UUID.randomUUID();
        RepositoryEntity repo = new RepositoryEntity("acme", "billing", "main", UUID.randomUUID());
        ActionDraftEntity draft = new ActionDraftEntity(
                repoId, null, "pr_comment", "pull_request", 42, "Review Note", "Fix SQL injection at line 88", "high", UUID.randomUUID()
        );

        server.expect(requestTo("https://api.github.test/repos/acme/billing/issues/42/comments"))
                .andExpect(method(HttpMethod.POST))
                .andExpect(header(HttpHeaders.AUTHORIZATION, "Bearer ghp_real_write_token"))
                .andExpect(header("X-Idempotency-Key", "draft-idem-42"))
                .andExpect(jsonPath("$.body").value("Fix SQL injection at line 88"))
                .andRespond(withSuccess("{\"id\":12345,\"body\":\"Fix SQL injection at line 88\"}", MediaType.APPLICATION_JSON));

        Map<String, Object> receipt = client.executeDraft(repo, draft, "draft-idem-42");
        server.verify();
        assertThat(receipt.get("id")).isEqualTo(12345);
    }

    @Test
    void t11_restGitHubWriteClientPostsLabelsWithExactPayload() {
        RestClient.Builder builder = RestClient.builder();
        MockRestServiceServer server = MockRestServiceServer.bindTo(builder).build();
        RestGitHubWriteClient client = new RestGitHubWriteClient(builder, "https://api.github.test", "ghp_write");

        RepositoryEntity repo = new RepositoryEntity("acme", "billing", "main", UUID.randomUUID());
        ActionDraftEntity draft = new ActionDraftEntity(
                UUID.randomUUID(), null, "add_labels", "pull_request", 99, "security", "security-blocker, P1", "high", UUID.randomUUID()
        );

        server.expect(requestTo("https://api.github.test/repos/acme/billing/issues/99/labels"))
                .andExpect(method(HttpMethod.POST))
                .andExpect(header("X-Idempotency-Key", "draft-idem-99"))
                .andExpect(jsonPath("$.labels[0]").value("security-blocker"))
                .andExpect(jsonPath("$.labels[1]").value("P1"))
                .andRespond(withSuccess("{\"labels\":[\"security-blocker\",\"P1\"]}", MediaType.APPLICATION_JSON));

        Map<String, Object> receipt = client.executeDraft(repo, draft, "draft-idem-99");
        server.verify();
        assertThat(receipt).containsKey("labels");
    }

    @Test
    void t12_restGitHubWriteClientCreatesAndClosesIssues() {
        RestClient.Builder builder = RestClient.builder();
        MockRestServiceServer server = MockRestServiceServer.bindTo(builder).build();
        RestGitHubWriteClient client = new RestGitHubWriteClient(builder, "https://api.github.test", "ghp_write");
        RepositoryEntity repo = new RepositoryEntity("acme", "core", "main", UUID.randomUUID());

        ActionDraftEntity createDraft = new ActionDraftEntity(
                UUID.randomUUID(), null, "create_issue", "repository", null, "Track leak", "Connection leak details", "medium", UUID.randomUUID()
        );
        ActionDraftEntity closeDraft = new ActionDraftEntity(
                UUID.randomUUID(), null, "close_issue", "issue", 77, "Close", "Resolved", "low", UUID.randomUUID()
        );
        server.expect(requestTo("https://api.github.test/repos/acme/core/issues"))
                .andExpect(method(HttpMethod.POST))
                .andExpect(jsonPath("$.title").value("Track leak"))
                .andExpect(jsonPath("$.body").value("Connection leak details"))
                .andRespond(withSuccess("{\"number\":77}", MediaType.APPLICATION_JSON));
        server.expect(requestTo("https://api.github.test/repos/acme/core/issues/77"))
                .andExpect(method(HttpMethod.PATCH))
                .andExpect(jsonPath("$.state").value("closed"))
                .andRespond(withSuccess("{\"state\":\"closed\"}", MediaType.APPLICATION_JSON));

        assertThat(client.executeDraft(repo, createDraft, "draft-create").get("number")).isEqualTo(77);
        assertThat(client.executeDraft(repo, closeDraft, "draft-close").get("state")).isEqualTo("closed");
        server.verify();
    }

    @Test
    void t13_actionDraftContentHashIsDeterministicAndChangesOnAnyFieldMutation() {
        UUID repoId = UUID.randomUUID();
        String h1 = ActionDraftEntity.computeContentHash(repoId, "pr_comment", "pull_request", 10, "T", "Body A", "high");
        String h2 = ActionDraftEntity.computeContentHash(repoId, "pr_comment", "pull_request", 10, "T", "Body A", "high");
        String h3 = ActionDraftEntity.computeContentHash(repoId, "pr_comment", "pull_request", 10, "T", "Body B", "high");
        assertThat(h1).hasSize(64).isEqualTo(h2).isNotEqualTo(h3);
    }

    @Test
    void t14_startupValidatorRejectsDefaultJwtSecretInProdProfile() {
        MockEnvironment env = new MockEnvironment();
        env.setActiveProfiles("prod");
        SecurityStartupValidator validator = new SecurityStartupValidator(
                env, SecurityStartupValidator.DEFAULT_JWT_SECRET, "strong-prod-internal-token-1234", false
        );
        assertThatThrownBy(validator::validate)
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("DEVAGENT_JWT_SECRET");
    }

    @Test
    void t15_startupValidatorRejectsDefaultInternalTokenInProdProfile() {
        MockEnvironment env = new MockEnvironment();
        env.setActiveProfiles("prod");
        SecurityStartupValidator validator = new SecurityStartupValidator(
                env, "prod-only-very-strong-jwt-secret-key-2026-0123456789", SecurityStartupValidator.DEFAULT_INTERNAL_TOKEN, false
        );
        assertThatThrownBy(validator::validate)
                .isInstanceOf(IllegalStateException.class)
                .hasMessageContaining("DEVAGENT_INTERNAL_SERVICE_TOKEN");
    }

    @Test
    void t16_startupValidatorAcceptsStrongProdSecretsAndAllowsLocalDefaults() {
        MockEnvironment prodEnv = new MockEnvironment();
        prodEnv.setActiveProfiles("prod");
        new SecurityStartupValidator(
                prodEnv,
                "prod-only-very-strong-jwt-secret-key-2026-0123456789",
                "prod-only-internal-shared-token-9999",
                false
        ).validate();

        MockEnvironment devEnv = new MockEnvironment();
        devEnv.setActiveProfiles("dev");
        new SecurityStartupValidator(
                devEnv,
                SecurityStartupValidator.DEFAULT_JWT_SECRET,
                SecurityStartupValidator.DEFAULT_INTERNAL_TOKEN,
                false
        ).validate();
    }
}
