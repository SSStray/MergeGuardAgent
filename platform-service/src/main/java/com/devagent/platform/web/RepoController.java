package com.devagent.platform.web;

import com.devagent.platform.domain.RepoMembership;
import com.devagent.platform.domain.RepositoryEntity;
import com.devagent.platform.domain.Role;
import com.devagent.platform.security.PlatformUserDetails;
import com.devagent.platform.service.RepoService;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;
import java.util.UUID;

@RestController
@RequestMapping("/api/v1/repos")
public class RepoController {
    private final RepoService repoService;

    public RepoController(RepoService repoService) {
        this.repoService = repoService;
    }

    public record CreateRepoRequest(
            @NotBlank String owner,
            @NotBlank String name,
            String defaultBranch
    ) {}

    public record AssignMemberRequest(
            @NotBlank String username,
            @NotNull Role role
    ) {}

    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    public RepositoryEntity createRepo(
            @AuthenticationPrincipal PlatformUserDetails actor,
            @Valid @RequestBody CreateRepoRequest request
    ) {
        return repoService.createRepository(actor, request.owner(), request.name(), request.defaultBranch());
    }

    @GetMapping
    public List<RepositoryEntity> listRepos(@AuthenticationPrincipal PlatformUserDetails actor) {
        return repoService.listAccessibleRepositories(actor);
    }

    @PostMapping("/{repoId}/members")
    public Map<String, Object> assignMember(
            @AuthenticationPrincipal PlatformUserDetails actor,
            @PathVariable UUID repoId,
            @Valid @RequestBody AssignMemberRequest request
    ) {
        RepoMembership membership = repoService.assignMemberRole(actor, repoId, request.username(), request.role());
        return Map.of(
                "membershipId", membership.getId(),
                "repositoryId", membership.getRepositoryId(),
                "userId", membership.getUserId(),
                "repoRole", membership.getRepoRole().name()
        );
    }
}
