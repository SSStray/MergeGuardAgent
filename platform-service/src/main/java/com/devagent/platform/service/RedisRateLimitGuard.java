package com.devagent.platform.service;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

import java.time.Duration;
import java.util.List;
import java.util.UUID;

@Component
@ConditionalOnProperty(name = "devagent.redis.enabled", havingValue = "true")
public class RedisRateLimitGuard {
    private static final Logger log = LoggerFactory.getLogger(RedisRateLimitGuard.class);
    private static final DefaultRedisScript<Long> INCREMENT = new DefaultRedisScript<>("""
            local count = redis.call('INCR', KEYS[1])
            if count == 1 then redis.call('EXPIRE', KEYS[1], 60) end
            return count
            """, Long.class);

    private final StringRedisTemplate redis;
    private final int limit;

    public RedisRateLimitGuard(StringRedisTemplate redis,
                               @Value("${devagent.redis.rate-limit-per-minute}") int limit) {
        if (limit < 1) throw new IllegalArgumentException("Invalid Redis rate limit");
        this.redis = redis;
        this.limit = limit;
    }

    public void check(UUID repositoryId, UUID userId) {
        Long count;
        try {
            count = redis.execute(INCREMENT, List.of("devagent:review:rate:" + repositoryId + ":" + userId));
        } catch (RuntimeException unavailable) {
            log.warn("Redis rate check unavailable, allowing trigger ({})", unavailable.getClass().getSimpleName());
            return;
        }
        if (count != null && count > limit) {
            throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS, "Review rate limit exceeded");
        }
    }

    // One expiring key per fenced lease. A late worker cannot remove a newer lease.
    public void observe(ReviewJobQueueService.Claim claim, long ttlMs) {
        String key = "devagent:review:inflight:" + claim.repoId() + ":" + claim.id() + ":" + claim.token();
        try {
            if (ttlMs > 0) redis.opsForValue().set(key, claim.owner(), Duration.ofMillis(ttlMs));
            else redis.delete(key);
        } catch (RuntimeException unavailable) {
            log.warn("Redis inflight metric unavailable ({})", unavailable.getClass().getSimpleName());
        }
    }
}
