package com.devagent.platform.service;

import com.devagent.platform.domain.Permission;
import com.devagent.platform.domain.RepoMembership;
import com.devagent.platform.domain.Role;
import com.devagent.platform.repository.RepoMembershipRepository;
import com.devagent.platform.security.PlatformUserDetails;
import org.springframework.security.access.AccessDeniedException;
import org.springframework.stereotype.Service;

import java.util.Map;
import java.util.Optional;
import java.util.UUID;

@Service
public class RepoPermissionService {
    private final RepoMembershipRepository membershipRepository;
    private final AuditService auditService;

    public RepoPermissionService(RepoMembershipRepository membershipRepository, AuditService auditService) {
        this.membershipRepository = membershipRepository;
        this.auditService = auditService;
    }

    public Optional<Role> resolveEffectiveRole(PlatformUserDetails actor, UUID repositoryId) {
        if (actor.getSystemRole() == Role.OWNER) {
            return Optional.of(Role.OWNER);
        }
        return membershipRepository.findByRepositoryIdAndUserId(repositoryId, actor.getUserId())
                .map(RepoMembership::getRepoRole);
    }

    public Role requirePermission(PlatformUserDetails actor, UUID repositoryId, Permission required) {
        Optional<Role> roleOpt = resolveEffectiveRole(actor, repositoryId);
        if (roleOpt.isEmpty() || !roleOpt.get().hasPermission(required)) {
            auditService.record(
                    actor,
                    repositoryId,
                    "permission.denied",
                    "repository",
                    repositoryId.toString(),
                    "denied",
                    Map.of(
                            "required_permission", required.name(),
                            "effective_role", roleOpt.map(Enum::name).orElse("NON_MEMBER")
                    )
            );
            throw new AccessDeniedException(
                    "Access denied: requires permission " + required.name() + " on repository " + repositoryId
            );
        }
        return roleOpt.get();
    }
}
