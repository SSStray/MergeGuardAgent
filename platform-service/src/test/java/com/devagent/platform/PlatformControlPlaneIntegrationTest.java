package com.devagent.platform;

import com.devagent.platform.client.AgentEngineClient;
import com.devagent.platform.client.GitHubWriteClient;
import com.devagent.platform.domain.ActionDraftEntity;
import com.devagent.platform.domain.RepositoryEntity;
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
import org.springframework.test.web.servlet.MvcResult;

import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

@SpringBootTest
@AutoConfigureMockMvc
class PlatformControlPlaneIntegrationTest {
    private static final AtomicInteger SEQ = new AtomicInteger(1);

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ObjectMapper objectMapper;

    @MockBean
    private AgentEngineClient agentEngineClient;

    @MockBean
    private GitHubWriteClient gitHubWriteClient;

    @BeforeEach
    void resetMocks() {
        reset(agentEngineClient, gitHubWriteClient);
    }

    private String uniq(String prefix) {
        return prefix + "_" + SEQ.getAndIncrement();
    }

    private String registerAndGetToken(String username, String role) throws Exception {
        String body = objectMapper.writeValueAsString(Map.of(
                "username", username,
                "email", username + "@devagent.local",
                "password", "SecurePass123!",
                "role", role
        ));
        MvcResult res = mockMvc.perform(post("/api/v1/auth/register")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(body))
                .andExpect(status().isCreated())
                .andReturn();
        return objectMapper.readTree(res.getResponse().getContentAsString()).get("accessToken").asText();
    }

    private String createRepo(String ownerToken, String org, String name) throws Exception {
        MvcResult res = mockMvc.perform(post("/api/v1/repos")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + ownerToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of(
                                "owner", org, "name", name, "defaultBranch", "main"
                        ))))
                .andExpect(status().isCreated())
                .andReturn();
        return objectMapper.readTree(res.getResponse().getContentAsString()).get("id").asText();
    }

    private void addMember(String ownerToken, String repoId, String username, String role) throws Exception {
        mockMvc.perform(post("/api/v1/repos/" + repoId + "/members")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + ownerToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("username", username, "role", role))))
                .andExpect(status().isOk());
    }

    private JsonNode createDraft(String token, String repoId, String draftType, int targetNumber, String title, String content) throws Exception {
        MvcResult res = mockMvc.perform(post("/api/v1/repos/" + repoId + "/drafts")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + token)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of(
                                "draftType", draftType,
                                "targetType", "pull_request",
                                "targetNumber", targetNumber,
                                "title", title,
                                "content", content,
                                "riskLevel", "high"
                        ))))
                .andExpect(status().isCreated())
                .andReturn();
        return objectMapper.readTree(res.getResponse().getContentAsString());
    }

    @Test
    void t01_unauthenticatedRequestsRejectedWith401() throws Exception {
        mockMvc.perform(get("/api/v1/repos")).andExpect(status().isUnauthorized());
        mockMvc.perform(post("/api/v1/drafts/" + UUID.randomUUID() + "/approve")).andExpect(status().isUnauthorized());
    }

    @Test
    void t02_fullAuthRbacReviewContentHashApprovalAndAuditTrail() throws Exception {
        String uOwner = uniq("owner"), uMaint = uniq("maint"), uDev = uniq("dev"), uView = uniq("view");
        String ownerToken = registerAndGetToken(uOwner, "OWNER");
        String maintToken = registerAndGetToken(uMaint, "DEVELOPER");
        String devToken = registerAndGetToken(uDev, "DEVELOPER");
        String viewerToken = registerAndGetToken(uView, "VIEWER");

        String repoId = createRepo(ownerToken, "devagent-org", uniq("payments-api"));
        addMember(ownerToken, repoId, uMaint, "MAINTAINER");
        addMember(ownerToken, repoId, uDev, "DEVELOPER");
        addMember(ownerToken, repoId, uView, "VIEWER");

        when(agentEngineClient.runCodeReview(any(), anyString(), anyString())).thenReturn(Map.of(
                "review_id", "rev_test_42",
                "pr_report", Map.of(
                        "summary", "PR #42 检出 SQL 拼接风险",
                        "merge_recommendation", "修改后合入",
                        "blocking_issues", List.of("SQL 拼接存在注入风险")
                ),
                "offload_stats", Map.of("offload_mode", "lossless_anchor_readback", "read_event_count", 2),
                "repair_trace", Map.of("initial_valid", true, "final_valid", true),
                "action_draft_proposals", List.of(Map.of(
                        "draft_type", "pr_comment",
                        "target_type", "pull_request",
                        "target_number", 42,
                        "title", "PR #42 阻断风险评审意见草稿",
                        "risk_level", "high",
                        "content", "检测到高危 SQL 拼接风险，请改用参数化查询。"
                ))
        ));
        when(gitHubWriteClient.executeDraft(any(RepositoryEntity.class), any(ActionDraftEntity.class), anyString()))
                .thenReturn(Map.of("id", 9001, "html_url", "https://github.com/devagent-org/payments-api/pull/42#issuecomment-9001"));

        MvcResult reviewRes = mockMvc.perform(post("/api/v1/repos/" + repoId + "/reviews")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + devToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("prPayload", Map.of("number", 42, "title", "SQL", "files", List.of())))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.pendingDrafts[0].status").value("PENDING_CONFIRMATION"))
                .andExpect(jsonPath("$.pendingDrafts[0].contentHash").isNotEmpty())
                .andReturn();

        JsonNode draftNode = objectMapper.readTree(reviewRes.getResponse().getContentAsString()).path("pendingDrafts").get(0);
        String draftId = draftNode.path("id").asText();
        String contentHash = draftNode.path("contentHash").asText();

        // Maintainer approves with exact contentHash -> real GitHubWriteClient called ONCE with idempotency key!
        mockMvc.perform(post("/api/v1/drafts/" + draftId + "/approve")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + maintToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("contentHash", contentHash, "comment", "LGTM"))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("APPROVED_AND_EXECUTED"));

        verify(gitHubWriteClient, times(1)).executeDraft(any(), any(), eq("draft-" + draftId));

        // Repeat approval returns 409 Conflict and NEVER calls GitHubWriteClient a second time!
        mockMvc.perform(post("/api/v1/drafts/" + draftId + "/approve")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + maintToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("contentHash", contentHash, "comment", "dup"))))
                .andExpect(status().isConflict());
        verify(gitHubWriteClient, times(1)).executeDraft(any(), any(), anyString());

        // Audit log contains receipt & review completion
        MvcResult auditRes = mockMvc.perform(get("/api/v1/repos/" + repoId + "/audit-logs")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + maintToken))
                .andExpect(status().isOk())
                .andReturn();
        String auditBody = auditRes.getResponse().getContentAsString();
        assertThat(auditBody).contains("review.completed");
        assertThat(auditBody).contains("action_draft.approve_execute");
        assertThat(auditBody).contains("9001");
    }

    @Test
    void t03_approvalContentHashMismatchReturns409AndBlocksGitHubWrite() throws Exception {
        String uOwner = uniq("owner_h");
        String ownerToken = registerAndGetToken(uOwner, "OWNER");
        String repoId = createRepo(ownerToken, "org-h", uniq("repo-h"));
        JsonNode draft = createDraft(ownerToken, repoId, "pr_comment", 7, "Comment", "Original body");
        String draftId = draft.get("id").asText();

        // Missing hash -> 409
        mockMvc.perform(post("/api/v1/drafts/" + draftId + "/approve")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + ownerToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"comment\":\"no hash\"}"))
                .andExpect(status().isConflict());

        // Wrong hash -> 409
        mockMvc.perform(post("/api/v1/drafts/" + draftId + "/approve")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + ownerToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("contentHash", "0".repeat(64), "comment", "tampered"))))
                .andExpect(status().isConflict());

        verifyNoInteractions(gitHubWriteClient);
    }

    @Test
    void t04_downstreamGitHubFailurePersistsExecutionFailedAndFailedAuditLog() throws Exception {
        String uOwner = uniq("owner_f");
        String ownerToken = registerAndGetToken(uOwner, "OWNER");
        String repoId = createRepo(ownerToken, "org-f", uniq("repo-f"));
        JsonNode draft = createDraft(ownerToken, repoId, "pr_comment", 12, "Post review", "Body");
        String draftId = draft.get("id").asText();
        String hash = draft.get("contentHash").asText();

        when(gitHubWriteClient.executeDraft(any(), any(), anyString()))
                .thenThrow(new RuntimeException("GitHub API 503 Service Unavailable"));

        mockMvc.perform(post("/api/v1/drafts/" + draftId + "/approve")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + ownerToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("contentHash", hash, "comment", "try"))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("EXECUTION_FAILED"));

        MvcResult auditRes = mockMvc.perform(get("/api/v1/repos/" + repoId + "/audit-logs")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + ownerToken))
                .andExpect(status().isOk())
                .andReturn();
        assertThat(auditRes.getResponse().getContentAsString()).contains("GitHub API 503 Service Unavailable");
    }

    @Test
    void t05_viewerRoleRbacMatrixDeniedForWriteReviewDraftApproveAuditAndManage() throws Exception {
        String uOwner = uniq("own_v"), uView = uniq("view_m");
        String ownerToken = registerAndGetToken(uOwner, "OWNER");
        String viewerToken = registerAndGetToken(uView, "VIEWER");
        String repoId = createRepo(ownerToken, "org-v", uniq("repo-v"));
        addMember(ownerToken, repoId, uView, "VIEWER");
        JsonNode draft = createDraft(ownerToken, repoId, "pr_comment", 1, "T", "C");

        // REPO_READ allowed
        mockMvc.perform(get("/api/v1/repos/" + repoId + "/drafts")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + viewerToken))
                .andExpect(status().isOk());
        // REVIEW_RUN denied
        mockMvc.perform(post("/api/v1/repos/" + repoId + "/reviews")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + viewerToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"prPayload\":{\"number\":1,\"title\":\"x\",\"files\":[]}}"))
                .andExpect(status().isForbidden());
        // DRAFT_CREATE denied
        mockMvc.perform(post("/api/v1/repos/" + repoId + "/drafts")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + viewerToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"draftType\":\"pr_comment\",\"targetType\":\"pull_request\",\"targetNumber\":1,\"title\":\"t\",\"content\":\"c\"}"))
                .andExpect(status().isForbidden());
        // DRAFT_APPROVE denied
        mockMvc.perform(post("/api/v1/drafts/" + draft.get("id").asText() + "/approve")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + viewerToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("contentHash", draft.get("contentHash").asText()))))
                .andExpect(status().isForbidden());
        // AUDIT_READ denied
        mockMvc.perform(get("/api/v1/repos/" + repoId + "/audit-logs")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + viewerToken))
                .andExpect(status().isForbidden());
        // REPO_MANAGE denied
        mockMvc.perform(post("/api/v1/repos/" + repoId + "/members")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + viewerToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("username", uOwner, "role", "VIEWER"))))
                .andExpect(status().isForbidden());
    }

    @Test
    void t06_developerRoleRbacMatrixAllowedCreateAndReviewDeniedApproveAuditAndManage() throws Exception {
        String uOwner = uniq("own_d"), uDev = uniq("dev_m");
        String ownerToken = registerAndGetToken(uOwner, "OWNER");
        String devToken = registerAndGetToken(uDev, "DEVELOPER");
        String repoId = createRepo(ownerToken, "org-d", uniq("repo-d"));
        addMember(ownerToken, repoId, uDev, "DEVELOPER");

        // DRAFT_CREATE allowed
        JsonNode draft = createDraft(devToken, repoId, "pr_comment", 2, "Dev draft", "Content");
        // DRAFT_APPROVE denied
        mockMvc.perform(post("/api/v1/drafts/" + draft.get("id").asText() + "/approve")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + devToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("contentHash", draft.get("contentHash").asText()))))
                .andExpect(status().isForbidden());
        // REJECT denied
        mockMvc.perform(post("/api/v1/drafts/" + draft.get("id").asText() + "/reject")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + devToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"comment\":\"no\"}"))
                .andExpect(status().isForbidden());
        // AUDIT_READ denied
        mockMvc.perform(get("/api/v1/repos/" + repoId + "/audit-logs")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + devToken))
                .andExpect(status().isForbidden());
        // REPO_MANAGE denied
        mockMvc.perform(post("/api/v1/repos/" + repoId + "/members")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + devToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("username", uDev, "role", "OWNER"))))
                .andExpect(status().isForbidden());
    }

    @Test
    void t07_maintainerRoleRbacMatrixAllowedApproveAndAuditDeniedRepoManage() throws Exception {
        String uOwner = uniq("own_m"), uMaint = uniq("mnt_m"), uOther = uniq("oth_m");
        String ownerToken = registerAndGetToken(uOwner, "OWNER");
        String maintToken = registerAndGetToken(uMaint, "DEVELOPER");
        registerAndGetToken(uOther, "VIEWER");
        String repoId = createRepo(ownerToken, "org-m", uniq("repo-m"));
        addMember(ownerToken, repoId, uMaint, "MAINTAINER");

        // REPO_MANAGE denied for Maintainer (Owner-only!)
        mockMvc.perform(post("/api/v1/repos/" + repoId + "/members")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + maintToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("username", uOther, "role", "DEVELOPER"))))
                .andExpect(status().isForbidden());

        // AUDIT_READ allowed
        mockMvc.perform(get("/api/v1/repos/" + repoId + "/audit-logs")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + maintToken))
                .andExpect(status().isOk());
    }

    @Test
    void t08_crossRepositoryIsolationBlocksOwnerOfRepoAFromRepoB() throws Exception {
        String uOwnerA = uniq("own_a"), uOwnerB = uniq("own_b");
        String tokenA = registerAndGetToken(uOwnerA, "DEVELOPER");
        String tokenB = registerAndGetToken(uOwnerB, "DEVELOPER");
        String repoA = createRepo(tokenA, "org-iso", uniq("repo-a"));
        String repoB = createRepo(tokenB, "org-iso", uniq("repo-b"));
        JsonNode draftB = createDraft(tokenB, repoB, "pr_comment", 9, "B", "Secret B");

        assertThat(repoA).isNotEqualTo(repoB);
        // Owner A has ZERO access to Repo B drafts, approvals, or audit logs!
        mockMvc.perform(get("/api/v1/repos/" + repoB + "/drafts")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + tokenA))
                .andExpect(status().isForbidden());
        mockMvc.perform(post("/api/v1/drafts/" + draftB.get("id").asText() + "/approve")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + tokenA)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("contentHash", draftB.get("contentHash").asText()))))
                .andExpect(status().isForbidden());
        mockMvc.perform(get("/api/v1/repos/" + repoB + "/audit-logs")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + tokenA))
                .andExpect(status().isForbidden());
    }

    @Test
    void t09_rejectAndCancelStateMachineAndNonCreatorCancelDenied() throws Exception {
        String uOwner = uniq("own_s"), uDev1 = uniq("dev1_s"), uDev2 = uniq("dev2_s");
        String ownerToken = registerAndGetToken(uOwner, "OWNER");
        String dev1Token = registerAndGetToken(uDev1, "DEVELOPER");
        String dev2Token = registerAndGetToken(uDev2, "DEVELOPER");
        String repoId = createRepo(ownerToken, "org-s", uniq("repo-s"));
        addMember(ownerToken, repoId, uDev1, "DEVELOPER");
        addMember(ownerToken, repoId, uDev2, "DEVELOPER");

        JsonNode d1 = createDraft(dev1Token, repoId, "pr_comment", 5, "D1", "Body 1");
        String d1Id = d1.get("id").asText();

        // Dev2 (non-creator, non-approver) CANNOT cancel Dev1's draft -> 403
        mockMvc.perform(post("/api/v1/drafts/" + d1Id + "/cancel")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + dev2Token))
                .andExpect(status().isForbidden());

        // Dev1 (creator) cancels own draft -> CANCELLED; approving afterwards -> 409
        mockMvc.perform(post("/api/v1/drafts/" + d1Id + "/cancel")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + dev1Token))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("CANCELLED"));
        mockMvc.perform(post("/api/v1/drafts/" + d1Id + "/approve")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + ownerToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(objectMapper.writeValueAsString(Map.of("contentHash", d1.get("contentHash").asText()))))
                .andExpect(status().isConflict());

        // Owner rejects d2 -> REJECTED; cancelling afterwards -> 409
        JsonNode d2 = createDraft(dev1Token, repoId, "add_label", 5, "security-risk", "security-risk,P1");
        String d2Id = d2.get("id").asText();
        mockMvc.perform(post("/api/v1/drafts/" + d2Id + "/reject")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + ownerToken)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"comment\":\"Not needed\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("REJECTED"));
        mockMvc.perform(post("/api/v1/drafts/" + d2Id + "/cancel")
                        .header(HttpHeaders.AUTHORIZATION, "Bearer " + dev1Token))
                .andExpect(status().isConflict());
    }
}
