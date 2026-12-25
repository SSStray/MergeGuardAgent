package com.devagent.platform.domain;

import jakarta.persistence.*;
import java.time.Instant;
import java.util.UUID;

@Entity
@Table(name = "platform_repositories")
public class RepositoryEntity {
    @Id
    @GeneratedValue(strategy = GenerationType.UUID)
    private UUID id;

    @Column(nullable = false, length = 120)
    private String owner;

    @Column(nullable = false, length = 160)
    private String name;

    @Column(nullable = false, unique = true, length = 300)
    private String fullName;

    @Column(nullable = false, length = 120)
    private String defaultBranch = "main";

    @Column(nullable = false)
    private UUID createdByUserId;

    @Column(nullable = false)
    private Instant createdAt = Instant.now();

    public RepositoryEntity() {}

    public RepositoryEntity(String owner, String name, String defaultBranch, UUID createdByUserId) {
        this.owner = owner;
        this.name = name;
        this.fullName = owner + "/" + name;
        this.defaultBranch = defaultBranch == null || defaultBranch.isBlank() ? "main" : defaultBranch;
        this.createdByUserId = createdByUserId;
    }

    public UUID getId() { return id; }
    public String getOwner() { return owner; }
    public String getName() { return name; }
    public String getFullName() { return fullName; }
    public String getDefaultBranch() { return defaultBranch; }
    public UUID getCreatedByUserId() { return createdByUserId; }
    public Instant getCreatedAt() { return createdAt; }
}
