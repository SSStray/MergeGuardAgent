package com.devagent.platform.client;

import com.devagent.platform.domain.ActionDraftEntity;
import com.devagent.platform.domain.RepositoryEntity;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.Map;

@Component
public class RestGitHubWriteClient implements GitHubWriteClient {
    private static final ParameterizedTypeReference<Map<String, Object>> MAP_TYPE = new ParameterizedTypeReference<>() {};

    private final RestClient restClient;
    private final String writeToken;

    @Autowired
    public RestGitHubWriteClient(
            RestClient.Builder restClientBuilder,
            @Value("${devagent.github.api-base-url:https://api.github.com}") String apiBaseUrl,
            @Value("${devagent.github.write-token:}") String writeToken
    ) {
        this.restClient = restClientBuilder.baseUrl(apiBaseUrl).build();
        this.writeToken = writeToken == null ? "" : writeToken.trim();
    }

    @Override
    public Map<String, Object> executeDraft(RepositoryEntity repo, ActionDraftEntity draft, String idempotencyKey) {
        String type = draft.getDraftType() == null ? "" : draft.getDraftType().toLowerCase(Locale.ROOT);
        String owner = repo.getOwner();
        String name = repo.getName();
        Integer targetNumber = draft.getTargetNumber();

        return switch (type) {
            case "pr_comment", "issue_comment", "comment" -> {
                if (targetNumber == null) {
                    throw new IllegalArgumentException("评论草稿缺少 targetNumber");
                }
                yield post(
                        "/repos/" + owner + "/" + name + "/issues/" + targetNumber + "/comments",
                        Map.of("body", draft.getContent()),
                        idempotencyKey
                );
            }
            case "label", "add_label", "add_labels" -> {
                if (targetNumber == null) {
                    throw new IllegalArgumentException("标签草稿缺少 targetNumber");
                }
                List<String> labels = Arrays.stream(draft.getContent().split("[,\\n]+"))
                        .map(String::trim)
                        .filter(s -> !s.isBlank())
                        .toList();
                if (labels.isEmpty()) {
                    labels = List.of(draft.getTitle());
                }
                yield post(
                        "/repos/" + owner + "/" + name + "/issues/" + targetNumber + "/labels",
                        Map.of("labels", labels),
                        idempotencyKey
                );
            }
            case "create_issue" -> post(
                    "/repos/" + owner + "/" + name + "/issues",
                    Map.of("title", draft.getTitle(), "body", draft.getContent()),
                    idempotencyKey
            );
            case "close_issue" -> {
                if (targetNumber == null) {
                    throw new IllegalArgumentException("关闭 Issue 草稿缺少 targetNumber");
                }
                yield patch(
                        "/repos/" + owner + "/" + name + "/issues/" + targetNumber,
                        Map.of("state", "closed"),
                        idempotencyKey
                );
            }
            default -> throw new IllegalArgumentException("不支持的外部写草稿类型：" + draft.getDraftType());
        };
    }

    private Map<String, Object> post(String path, Map<String, Object> payload, String idempotencyKey) {
        RestClient.RequestBodySpec spec = restClient.post()
                .uri(path)
                .contentType(MediaType.APPLICATION_JSON)
                .header(HttpHeaders.ACCEPT, "application/vnd.github+json")
                .header("X-GitHub-Api-Version", "2022-11-28")
                .header("X-Idempotency-Key", idempotencyKey);
        if (!writeToken.isBlank()) {
            spec = spec.header(HttpHeaders.AUTHORIZATION, "Bearer " + writeToken);
        }
        Map<String, Object> body = spec.body(payload).retrieve().body(MAP_TYPE);
        return body != null ? body : Map.of("status", "ok");
    }

    private Map<String, Object> patch(String path, Map<String, Object> payload, String idempotencyKey) {
        RestClient.RequestBodySpec spec = restClient.patch()
                .uri(path)
                .contentType(MediaType.APPLICATION_JSON)
                .header(HttpHeaders.ACCEPT, "application/vnd.github+json")
                .header("X-GitHub-Api-Version", "2022-11-28")
                .header("X-Idempotency-Key", idempotencyKey);
        if (!writeToken.isBlank()) {
            spec = spec.header(HttpHeaders.AUTHORIZATION, "Bearer " + writeToken);
        }
        Map<String, Object> body = spec.body(payload).retrieve().body(MAP_TYPE);
        return body != null ? body : Map.of("status", "ok");
    }
}
