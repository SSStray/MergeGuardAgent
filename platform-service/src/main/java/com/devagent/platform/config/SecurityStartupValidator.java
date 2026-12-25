package com.devagent.platform.config;

import jakarta.annotation.PostConstruct;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.env.Environment;
import org.springframework.stereotype.Component;

import java.util.Arrays;

/**
 * E4: Fail-fast startup guard preventing production boot with known default JWT or internal service secrets.
 */
@Component
public class SecurityStartupValidator {
    public static final String DEFAULT_JWT_SECRET =
            "devagent-local-jwt-secret-key-please-override-in-production-256bit";
    public static final String DEFAULT_INTERNAL_TOKEN = "devagent-internal-shared-secret";

    private final Environment environment;
    private final String jwtSecret;
    private final String internalToken;
    private final boolean strictSecrets;

    public SecurityStartupValidator(
            Environment environment,
            @Value("${devagent.security.jwt-secret:}") String jwtSecret,
            @Value("${devagent.agent-engine.internal-token:}") String internalToken,
            @Value("${devagent.security.strict-secrets:false}") boolean strictSecrets
    ) {
        this.environment = environment;
        this.jwtSecret = jwtSecret == null ? "" : jwtSecret.trim();
        this.internalToken = internalToken == null ? "" : internalToken.trim();
        this.strictSecrets = strictSecrets;
    }

    @PostConstruct
    public void validate() {
        boolean isProd = strictSecrets || Arrays.stream(environment.getActiveProfiles())
                .anyMatch(p -> "prod".equalsIgnoreCase(p) || "production".equalsIgnoreCase(p));
        if (!isProd) {
            return;
        }
        if (jwtSecret.isBlank() || DEFAULT_JWT_SECRET.equals(jwtSecret) || jwtSecret.length() < 32) {
            throw new IllegalStateException(
                    "Refusing to start in production mode with blank, weak (<32 chars), or default DEVAGENT_JWT_SECRET"
            );
        }
        if (internalToken.isBlank() || "devagent-internal-dev-token".equals(internalToken)
                || DEFAULT_INTERNAL_TOKEN.equals(internalToken) || internalToken.length() < 16) {
            throw new IllegalStateException(
                    "Refusing to start in production mode with blank, weak (<16 chars), or default DEVAGENT_INTERNAL_SERVICE_TOKEN"
            );
        }
    }
}
