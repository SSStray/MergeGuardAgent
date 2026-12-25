package com.devagent.platform.security;

import com.devagent.platform.domain.Role;
import com.devagent.platform.domain.UserAccount;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.userdetails.UserDetails;

import java.util.Collection;
import java.util.List;
import java.util.UUID;

public class PlatformUserDetails implements UserDetails {
    private final UUID userId;
    private final String username;
    private final String email;
    private final String passwordHash;
    private final Role systemRole;
    private final boolean enabled;

    public PlatformUserDetails(UserAccount user) {
        this.userId = user.getId();
        this.username = user.getUsername();
        this.email = user.getEmail();
        this.passwordHash = user.getPasswordHash();
        this.systemRole = user.getSystemRole();
        this.enabled = user.isEnabled();
    }

    public UUID getUserId() { return userId; }
    public String getEmail() { return email; }
    public Role getSystemRole() { return systemRole; }

    @Override
    public Collection<? extends GrantedAuthority> getAuthorities() {
        return List.of(new SimpleGrantedAuthority("ROLE_" + systemRole.name()));
    }

    @Override
    public String getPassword() { return passwordHash; }

    @Override
    public String getUsername() { return username; }

    @Override
    public boolean isEnabled() { return enabled; }
}
