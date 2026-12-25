package com.devagent.platform.domain;

import jakarta.persistence.*;
import java.time.Instant;
import java.util.UUID;

@Entity
@Table(name = "platform_audit_logs")
public class AuditLogEntity {
    @Id
    @GeneratedValue(strategy = GenerationType.UUID)
    private UUID id;

    @Column
    private UUID actorUserId;

    @Column(length = 80)
    private String actorUsername;

    @Column(length = 40)
    private String actorRole;

    @Column
    private UUID repositoryId;

    @Column(nullable = false, length = 120)
    private String action;

    @Column(length = 60)
    private String targetType;

    @Column(length = 120)
    private String targetId;

    @Column(nullable = false, length = 40)
    private String status;

    @Lob
    @Column(nullable = false)
    private String detailJson;

    @Column(nullable = false)
    private Instant createdAt = Instant.now();

    public AuditLogEntity() {}

    public AuditLogEntity(
            UUID actorUserId,
            String actorUsername,
            String actorRole,
            UUID repositoryId,
            String action,
            String targetType,
            String targetId,
            String status,
            String detailJson
    ) {
        this.actorUserId = actorUserId;
        this.actorUsername = actorUsername;
        this.actorRole = actorRole;
        this.repositoryId = repositoryId;
        this.action = action;
        this.targetType = targetType;
        this.targetId = targetId;
        this.status = status;
        this.detailJson = detailJson == null ? "{}" : detailJson;
    }

    public UUID getId() { return id; }
    public UUID getActorUserId() { return actorUserId; }
    public String getActorUsername() { return actorUsername; }
    public String getActorRole() { return actorRole; }
    public UUID getRepositoryId() { return repositoryId; }
    public String getAction() { return action; }
    public String getTargetType() { return targetType; }
    public String getTargetId() { return targetId; }
    public String getStatus() { return status; }
    public String getDetailJson() { return detailJson; }
    public Instant getCreatedAt() { return createdAt; }
}
