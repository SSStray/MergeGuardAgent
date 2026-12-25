package com.devagent.platform.service;

import com.devagent.platform.domain.AuditLogEntity;
import com.devagent.platform.repository.AuditLogRepository;
import com.devagent.platform.security.PlatformUserDetails;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.util.List;
import java.util.Map;
import java.util.UUID;

@Service
public class AuditService {
    private final AuditLogRepository auditLogRepository;
    private final ObjectMapper objectMapper;

    public AuditService(AuditLogRepository auditLogRepository, ObjectMapper objectMapper) {
        this.auditLogRepository = auditLogRepository;
        this.objectMapper = objectMapper;
    }

    @Transactional(propagation = Propagation.REQUIRES_NEW)
    public AuditLogEntity record(
            PlatformUserDetails actor,
            UUID repositoryId,
            String action,
            String targetType,
            String targetId,
            String status,
            Map<String, Object> details
    ) {
        return recordInTransaction(actor, repositoryId, action, targetType, targetId, status, details);
    }

    // Success events for reviews and drafts must roll back with the corresponding state change.
    @Transactional(propagation = Propagation.MANDATORY)
    public AuditLogEntity recordInTransaction(
            PlatformUserDetails actor, UUID repositoryId, String action, String targetType,
            String targetId, String status, Map<String, Object> details
    ) {
        AuditLogEntity entity = new AuditLogEntity(
                actor != null ? actor.getUserId() : null,
                actor != null ? actor.getUsername() : "anonymous",
                actor != null ? actor.getSystemRole().name() : "NONE",
                repositoryId,
                action,
                targetType,
                targetId,
                status,
                toJson(details)
        );
        return auditLogRepository.save(entity);
    }

    @Transactional(readOnly = true)
    public List<AuditLogEntity> listForRepo(UUID repositoryId) {
        return auditLogRepository.findByRepositoryIdOrderByCreatedAtDesc(repositoryId);
    }

    private String toJson(Map<String, Object> details) {
        if (details == null || details.isEmpty()) {
            return "{}";
        }
        try {
            return objectMapper.writeValueAsString(details);
        } catch (JsonProcessingException e) {
            return "{}";
        }
    }
}
