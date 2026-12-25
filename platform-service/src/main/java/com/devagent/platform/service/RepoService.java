package com.devagent.platform.service;

import com.devagent.platform.domain.*;
import com.devagent.platform.repository.RepoMembershipRepository;
import com.devagent.platform.repository.RepositoryEntityRepository;
import com.devagent.platform.repository.UserAccountRepository;
import com.devagent.platform.security.PlatformUserDetails;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.*;

@Service
public class RepoService {
    private final RepositoryEntityRepository repoRepository;
    private final RepoMembershipRepository membershipRepository;
    private final UserAccountRepository userRepository;
    private final RepoPermissionService permissionService;
    private final AuditService auditService;

    public RepoService(
            RepositoryEntityRepository repoRepository,
            RepoMembershipRepository membershipRepository,
            UserAccountRepository userRepository,
            RepoPermissionService permissionService,
            AuditService auditService
    ) {
        this.repoRepository = repoRepository;
        this.membershipRepository = membershipRepository;
        this.userRepository = userRepository;
        this.permissionService = permissionService;
        this.auditService = auditService;
    }

    @Transactional
    public RepositoryEntity createRepository(PlatformUserDetails actor, String owner, String name, String defaultBranch) {
        String fullName = owner.trim() + "/" + name.trim();
        if (repoRepository.existsByFullName(fullName)) {
            throw new IllegalArgumentException("仓库已存在：" + fullName);
        }
        RepositoryEntity repo = repoRepository.save(new RepositoryEntity(owner.trim(), name.trim(), defaultBranch, actor.getUserId()));
        membershipRepository.save(new RepoMembership(repo.getId(), actor.getUserId(), Role.OWNER));
        auditService.record(actor, repo.getId(), "repo.create", "repository", repo.getId().toString(), "success", Map.of("fullName", fullName));
        return repo;
    }

    public List<RepositoryEntity> listAccessibleRepositories(PlatformUserDetails actor) {
        if (actor.getSystemRole() == Role.OWNER) {
            return repoRepository.findAll();
        }
        List<UUID> repoIds = membershipRepository.findByUserId(actor.getUserId())
                .stream()
                .map(RepoMembership::getRepositoryId)
                .toList();
        return repoRepository.findAllById(repoIds);
    }

    @Transactional
    public RepoMembership assignMemberRole(PlatformUserDetails actor, UUID repositoryId, String targetUsername, Role role) {
        permissionService.requirePermission(actor, repositoryId, Permission.REPO_MANAGE);
        RepositoryEntity repo = repoRepository.findById(repositoryId)
                .orElseThrow(() -> new NoSuchElementException("仓库不存在：" + repositoryId));
        UserAccount targetUser = userRepository.findByUsername(targetUsername)
                .orElseThrow(() -> new NoSuchElementException("用户不存在：" + targetUsername));
        RepoMembership membership = membershipRepository.findByRepositoryIdAndUserId(repo.getId(), targetUser.getId())
                .map(existing -> {
                    existing.setRepoRole(role);
                    return existing;
                })
                .orElseGet(() -> new RepoMembership(repo.getId(), targetUser.getId(), role));
        RepoMembership saved = membershipRepository.save(membership);
        auditService.record(
                actor,
                repo.getId(),
                "repo.member.assign_role",
                "user",
                targetUser.getId().toString(),
                "success",
                Map.of("targetUsername", targetUsername, "assignedRole", role.name())
        );
        return saved;
    }
}
