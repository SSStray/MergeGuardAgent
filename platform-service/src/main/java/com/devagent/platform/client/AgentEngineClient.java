package com.devagent.platform.client;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.MediaType;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import java.time.Duration;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.Map;
import java.util.Optional;

@Component
public class AgentEngineClient {
    private final RestClient restClient;
    private final String internalToken;

    public AgentEngineClient(
            @Value("${devagent.agent-engine.base-url:http://127.0.0.1:8000}") String baseUrl,
            @Value("${devagent.agent-engine.internal-token:}") String internalToken
    ) {
        // A live but permanently hung socket must not renew a job lease forever.
        var factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(Duration.ofSeconds(10));
        factory.setReadTimeout(Duration.ofMinutes(10));
        this.restClient = RestClient.builder().requestFactory(factory).baseUrl(baseUrl).build();
        this.internalToken = internalToken;
    }

    public Map<String, Object> runCodeReview(
            Map<String, Object> requestBody,
            String actorUserId,
            String actorRole
    ) {
        return restClient.post()
                .uri("/api/internal/reviews/run")
                .contentType(MediaType.APPLICATION_JSON)
                .header("X-Internal-Service-Token", internalToken)
                .header("X-Actor-User-Id", actorUserId)
                .header("X-Actor-Role", actorRole)
                .body(requestBody)
                .retrieve()
                .body(new ParameterizedTypeReference<>() {});
    }

    public Map<String, Object> readOffloadedLog(String artifactId, Integer centerLine, int startLine,
                                                  int lineCount, int before, int after) {
        return restClient.get()
                .uri(builder -> builder.path("/api/internal/evidence/{artifactId}/log")
                        .queryParamIfPresent("center_line", Optional.ofNullable(centerLine))
                        .queryParam("start_line", startLine)
                        .queryParam("line_count", lineCount)
                        .queryParam("before", before)
                        .queryParam("after", after)
                        .build(artifactId))
                .header("X-Internal-Service-Token", internalToken)
                .retrieve()
                .body(new ParameterizedTypeReference<>() {});
    }

    public Map<String, Object> readOffloadedDiff(String artifactId, String filename, int startLine, int lineCount) {
        return restClient.get()
                .uri(uriBuilder -> uriBuilder
                        .path("/api/internal/evidence/{artifactId}/diff")
                        .queryParam("filename", filename)
                        .queryParam("start_line", startLine)
                        .queryParam("line_count", lineCount)
                        .build(artifactId))
                .header("X-Internal-Service-Token", internalToken)
                .retrieve()
                .body(new ParameterizedTypeReference<>() {});
    }
}
