package com.devagent.platform.web;

import com.devagent.platform.domain.ActionDraftEntity;
import com.devagent.platform.domain.DraftStatus;
import com.devagent.platform.security.PlatformUserDetails;
import com.devagent.platform.service.ActionDraftService;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.UUID;

@RestController
@RequestMapping("/api/v1")
public class ActionDraftController {
    private final ActionDraftService draftService;

    public ActionDraftController(ActionDraftService draftService) {
        this.draftService = draftService;
    }

    public record CreateDraftRequest(
            @NotBlank String draftType,
            @NotBlank String targetType,
            Integer targetNumber,
            @NotBlank String title,
            @NotBlank String content,
            String riskLevel
    ) {}

    public record ApproveRequest(String contentHash, String comment) {}

    public record DecisionRequest(String comment) {}

    @PostMapping("/repos/{repoId}/drafts")
    @ResponseStatus(HttpStatus.CREATED)
    public ActionDraftEntity createDraft(
            @AuthenticationPrincipal PlatformUserDetails actor,
            @PathVariable UUID repoId,
            @Valid @RequestBody CreateDraftRequest request
    ) {
        return draftService.createDraft(
                actor,
                repoId,
                null,
                request.draftType(),
                request.targetType(),
                request.targetNumber(),
                request.title(),
                request.content(),
                request.riskLevel()
        );
    }

    @GetMapping("/repos/{repoId}/drafts")
    public List<ActionDraftEntity> listDrafts(
            @AuthenticationPrincipal PlatformUserDetails actor,
            @PathVariable UUID repoId,
            @RequestParam(required = false) DraftStatus status
    ) {
        return draftService.listDrafts(actor, repoId, status);
    }

    @PostMapping("/drafts/{draftId}/approve")
    public ActionDraftEntity approveDraft(
            @AuthenticationPrincipal PlatformUserDetails actor,
            @PathVariable UUID draftId,
            @RequestBody(required = false) ApproveRequest request
    ) {
        return draftService.approveAndExecute(
                actor,
                draftId,
                request != null ? request.contentHash() : null,
                request != null ? request.comment() : null
        );
    }

    @PostMapping("/drafts/{draftId}/reject")
    public ActionDraftEntity rejectDraft(
            @AuthenticationPrincipal PlatformUserDetails actor,
            @PathVariable UUID draftId,
            @RequestBody(required = false) DecisionRequest request
    ) {
        return draftService.reject(actor, draftId, request != null ? request.comment() : null);
    }

    @PostMapping("/drafts/{draftId}/cancel")
    public ActionDraftEntity cancelDraft(
            @AuthenticationPrincipal PlatformUserDetails actor,
            @PathVariable UUID draftId
    ) {
        return draftService.cancel(actor, draftId);
    }
}
