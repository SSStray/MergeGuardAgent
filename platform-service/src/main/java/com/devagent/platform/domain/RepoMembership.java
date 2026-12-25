package com.devagent.platform.domain;

import jakarta.persistence.*;
import java.time.Instant;
import java.util.UUID;

@Entity
@Table(
        name = "platform_repo_memberships",
        uniqueConstraints = @UniqueConstraint(columnNames = {"repository_id", "user_id"})
)
public class RepoMembership {
    @Id
    @GeneratedValue(strategy = GenerationType.UUID)
    private UUID id;

    @Column(name = "repository_id", nullable = false)
    private UUID repositoryId;

    @Column(name = "user_id", nullable = false)
    private UUID userId;

    @Enumerated(EnumType.STRING)
    @Column(nullable = false, length = 32)
    private Role repoRole;

    @Column(nullable = false)
    private Instant assignedAt = Instant.now();

    public RepoMembership() {}

    public RepoMembership(UUID repositoryId, UUID userId, Role repoRole) {
        this.repositoryId = repositoryId;
        this.userId = userId;
        this.repoRole = repoRole;
    }

    public UUID getId() { return id; }
    public UUID getRepositoryId() { return repositoryId; }
    public UUID getUserId() { return userId; }
    public Role getRepoRole() { return repoRole; }
    public void setRepoRole(Role repoRole) { this.repoRole = repoRole; }
    public Instant getAssignedAt() { return assignedAt; }
}
