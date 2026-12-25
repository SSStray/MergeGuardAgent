package com.devagent.platform.service;

import com.devagent.platform.domain.Role;
import com.devagent.platform.domain.UserAccount;
import com.devagent.platform.repository.UserAccountRepository;
import com.devagent.platform.security.JwtService;
import com.devagent.platform.security.PlatformUserDetails;
import org.springframework.security.authentication.AuthenticationManager;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.Authentication;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.Map;

@Service
public class AuthService {
    private final UserAccountRepository userRepository;
    private final PasswordEncoder passwordEncoder;
    private final AuthenticationManager authenticationManager;
    private final JwtService jwtService;
    private final AuditService auditService;

    public AuthService(
            UserAccountRepository userRepository,
            PasswordEncoder passwordEncoder,
            AuthenticationManager authenticationManager,
            JwtService jwtService,
            AuditService auditService
    ) {
        this.userRepository = userRepository;
        this.passwordEncoder = passwordEncoder;
        this.authenticationManager = authenticationManager;
        this.jwtService = jwtService;
        this.auditService = auditService;
    }

    @Transactional
    public Map<String, Object> register(String username, String email, String rawPassword, Role requestedRole) {
        if (userRepository.existsByUsername(username)) {
            throw new IllegalArgumentException("用户名已存在：" + username);
        }
        if (userRepository.existsByEmail(email)) {
            throw new IllegalArgumentException("邮箱已注册：" + email);
        }
        // First registered user becomes platform OWNER; subsequent self-registrations default to DEVELOPER unless explicitly allowed as VIEWER/DEVELOPER.
        Role assignedRole;
        if (userRepository.count() == 0) {
            assignedRole = Role.OWNER;
        } else if (requestedRole == Role.VIEWER || requestedRole == Role.DEVELOPER) {
            assignedRole = requestedRole;
        } else {
            assignedRole = Role.DEVELOPER;
        }

        UserAccount saved = userRepository.save(
                new UserAccount(username.trim(), email.trim().toLowerCase(), passwordEncoder.encode(rawPassword), assignedRole)
        );
        PlatformUserDetails details = new PlatformUserDetails(saved);
        String token = jwtService.generateToken(saved);
        auditService.record(details, null, "auth.register", "user", saved.getId().toString(), "success", Map.of("role", assignedRole.name()));
        return Map.of(
                "accessToken", token,
                "tokenType", "Bearer",
                "expiresIn", jwtService.getExpirationSeconds(),
                "user", Map.of(
                        "id", saved.getId(),
                        "username", saved.getUsername(),
                        "email", saved.getEmail(),
                        "systemRole", saved.getSystemRole().name()
                )
        );
    }

    public Map<String, Object> login(String username, String rawPassword) {
        Authentication auth = authenticationManager.authenticate(
                new UsernamePasswordAuthenticationToken(username, rawPassword)
        );
        PlatformUserDetails details = (PlatformUserDetails) auth.getPrincipal();
        UserAccount user = userRepository.findById(details.getUserId()).orElseThrow();
        String token = jwtService.generateToken(user);
        auditService.record(details, null, "auth.login", "user", user.getId().toString(), "success", Map.of());
        return Map.of(
                "accessToken", token,
                "tokenType", "Bearer",
                "expiresIn", jwtService.getExpirationSeconds(),
                "user", Map.of(
                        "id", user.getId(),
                        "username", user.getUsername(),
                        "email", user.getEmail(),
                        "systemRole", user.getSystemRole().name()
                )
        );
    }
}
