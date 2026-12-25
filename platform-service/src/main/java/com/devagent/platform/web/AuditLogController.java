package com.devagent.platform.web;

import com.devagent.platform.domain.AuditLogEntity;
import com.devagent.platform.domain.Permission;
import com.devagent.platform.security.PlatformUserDetails;
import com.devagent.platform.service.AuditService;
import com.devagent.platform.service.RepoPermissionService;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;
import java.util.UUID;

@RestController
public class AuditLogController {
    private final AuditService auditService;
    private final RepoPermissionService permissionService;

    public AuditLogController(AuditService auditService, RepoPermissionService permissionService) {
        this.auditService = auditService;
        this.permissionService = permissionService;
    }

    @GetMapping("/health")
    public Map<String, String> health() {
        return Map.of("status", "ok", "service", "devagent-platform");
    }

    @GetMapping("/api/v1/repos/{repoId}/audit-logs")
    public List<AuditLogEntity> listRepoAuditLogs(
            @AuthenticationPrincipal PlatformUserDetails actor,
            @PathVariable UUID repoId
    ) {
        permissionService.requirePermission(actor, repoId, Permission.AUDIT_READ);
        return auditService.listForRepo(repoId);
    }
}
