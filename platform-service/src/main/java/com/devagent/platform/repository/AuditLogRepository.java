package com.devagent.platform.repository;

import com.devagent.platform.domain.AuditLogEntity;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.UUID;

public interface AuditLogRepository extends JpaRepository<AuditLogEntity, UUID> {
    List<AuditLogEntity> findByRepositoryIdOrderByCreatedAtDesc(UUID repositoryId);
    List<AuditLogEntity> findTop100ByOrderByCreatedAtDesc();
}
