package com.devagent.platform.domain;

import java.util.EnumSet;
import java.util.Set;

public enum Role {
    OWNER(EnumSet.allOf(Permission.class)),
    MAINTAINER(EnumSet.of(
            Permission.REPO_READ,
            Permission.REVIEW_RUN,
            Permission.DRAFT_CREATE,
            Permission.DRAFT_APPROVE,
            Permission.AUDIT_READ
    )),
    DEVELOPER(EnumSet.of(
            Permission.REPO_READ,
            Permission.REVIEW_RUN,
            Permission.DRAFT_CREATE
    )),
    VIEWER(EnumSet.of(
            Permission.REPO_READ
    ));

    private final Set<Permission> permissions;

    Role(Set<Permission> permissions) {
        this.permissions = permissions;
    }

    public boolean hasPermission(Permission permission) {
        return permissions.contains(permission);
    }

    public Set<Permission> getPermissions() {
        return EnumSet.copyOf(permissions);
    }
}
