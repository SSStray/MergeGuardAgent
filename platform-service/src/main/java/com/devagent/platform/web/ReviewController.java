package com.devagent.platform.web;

import com.devagent.platform.domain.ReviewRecord;
import com.devagent.platform.security.PlatformUserDetails;
import com.devagent.platform.service.ReviewOrchestrationService;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;
import java.util.UUID;

@RestController
@RequestMapping("/api/v1/repos/{repoId}")
public class ReviewController {
    private final ReviewOrchestrationService reviewService;

    public ReviewController(ReviewOrchestrationService reviewService) {
        this.reviewService = reviewService;
    }

    public record TriggerReviewRequest(
            @NotNull Map<String, Object> prPayload,
            Map<String, Object> ciRun,
            @Size(max = 80) String headSha,
            @Pattern(regexp = "conditional|always|off") String reviewerMode,
            Boolean forceRerun,
            @Size(max = 160) String prAuthorUsername
    ) {
        public TriggerReviewRequest {
            if (prAuthorUsername != null && !prAuthorUsername.isBlank() && prPayload != null) {
                prPayload = new java.util.HashMap<>(prPayload);
                prPayload.put("prAuthorUsername", prAuthorUsername.strip());
            }
        }

        public TriggerReviewRequest(Map<String, Object> prPayload, Map<String, Object> ciRun,
                                    String headSha, String reviewerMode, Boolean forceRerun) {
            this(prPayload, ciRun, headSha, reviewerMode, forceRerun, null);
        }

        public TriggerReviewRequest(Map<String, Object> prPayload, Map<String, Object> ciRun) {
            this(prPayload, ciRun, null, null, null);
        }
    }

    @PostMapping("/reviews")
    public Map<String, Object> runReview(
            @AuthenticationPrincipal PlatformUserDetails actor,
            @PathVariable UUID repoId,
            @Valid @RequestBody TriggerReviewRequest request
    ) {
        return reviewService.triggerCodeReview(actor, repoId, request.prPayload(), request.ciRun(),
                request.headSha(), request.reviewerMode(), request.forceRerun());
    }

    @PostMapping("/reviews/async")
    public ResponseEntity<Map<String, Object>> runAsync(
            @AuthenticationPrincipal PlatformUserDetails actor, @PathVariable UUID repoId,
            @Valid @RequestBody TriggerReviewRequest request
    ) {
        return ResponseEntity.accepted().body(reviewService.triggerCodeReviewAsync(
                actor, repoId, request.prPayload(), request.ciRun(),
                request.headSha(), request.reviewerMode(), request.forceRerun()));
    }

    @GetMapping("/reviews/{reviewRecordId}")
    public Map<String, Object> getReview(
            @AuthenticationPrincipal PlatformUserDetails actor,
            @PathVariable UUID repoId, @PathVariable UUID reviewRecordId
    ) {
        return reviewService.getReview(actor, repoId, reviewRecordId);
    }

    @GetMapping("/reviews")
    public List<ReviewRecord> listReviews(
            @AuthenticationPrincipal PlatformUserDetails actor,
            @PathVariable UUID repoId
    ) {
        return reviewService.listReviews(actor, repoId);
    }

    @GetMapping("/evidence/{artifactId}/log")
    public Map<String, Object> readAuditedLog(
            @AuthenticationPrincipal PlatformUserDetails actor,
            @PathVariable UUID repoId, @PathVariable String artifactId,
            @RequestParam(required = false) Integer centerLine,
            @RequestParam(defaultValue = "1") int startLine,
            @RequestParam(defaultValue = "80") int lineCount,
            @RequestParam(defaultValue = "12") int before,
            @RequestParam(defaultValue = "24") int after
    ) {
        return reviewService.readAuditedLog(actor, repoId, artifactId, centerLine, startLine, lineCount, before, after);
    }

    @GetMapping("/evidence/{artifactId}/diff")
    public Map<String, Object> readAuditedDiff(
            @AuthenticationPrincipal PlatformUserDetails actor,
            @PathVariable UUID repoId,
            @PathVariable String artifactId,
            @RequestParam String filename,
            @RequestParam(defaultValue = "1") int startLine,
            @RequestParam(defaultValue = "80") int lineCount
    ) {
        return reviewService.readAuditedDiff(actor, repoId, artifactId, filename, startLine, lineCount);
    }
}
