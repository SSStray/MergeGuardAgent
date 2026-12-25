package com.devagent.platform.service;

import com.devagent.platform.client.AgentEngineClient;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.*;

@Component
public class ReviewJobWorker {
    private static final Logger log = LoggerFactory.getLogger(ReviewJobWorker.class);
    private final ReviewJobQueueService queue;
    private final AgentEngineClient engine;
    private final ObjectMapper mapper;
    private final int workers;
    private final Optional<RedisRateLimitGuard> guard;
    private final long pollMs;
    private final ScheduledExecutorService pollers;
    private final ScheduledExecutorService heartbeats;

    public ReviewJobWorker(ReviewJobQueueService queue, AgentEngineClient engine, ObjectMapper mapper,
                           Optional<RedisRateLimitGuard> guard,
                           @Value("${devagent.queue.transport}") String transport,
                           @Value("${devagent.queue.reconcile-ms}") long reconcileMs,
                           @Value("${devagent.queue.workers:2}") int workers,
                           @Value("${devagent.queue.poll-ms:250}") long pollMs) {
        this.queue = queue;
        this.engine = engine;
        this.mapper = mapper;
        this.workers = workers;
        this.guard = guard;
        this.pollMs = switch (transport) {
            case "postgres" -> pollMs;
            case "rabbitmq" -> reconcileMs;
            default -> throw new IllegalArgumentException("Unknown queue transport");
        };
        pollers = Executors.newScheduledThreadPool(Math.max(1, workers),
                task -> new Thread(task, "review-worker-" + UUID.randomUUID()));
        heartbeats = Executors.newScheduledThreadPool(Math.max(1, workers),
                task -> new Thread(task, "review-heartbeat-" + UUID.randomUUID()));
    }

    @EventListener(ApplicationReadyEvent.class)
    public void start() {
        for (int i = 0; i < workers; i++) {
            String owner = UUID.randomUUID().toString();
            pollers.scheduleWithFixedDelay(() -> {
                try {
                    poll(owner);
                } catch (RuntimeException ex) {
                    log.warn("Review poll error ({})", ex.getClass().getSimpleName());
                }
            }, 0, pollMs, TimeUnit.MILLISECONDS);
        }
    }

    @Transactional(propagation = Propagation.NOT_SUPPORTED)
    public boolean poll(String owner) {
        var next = queue.claim(owner);
        if (next.isEmpty()) return false;
        execute(next.get());
        return true;
    }

    @Transactional(propagation = Propagation.NOT_SUPPORTED)
    public void execute(ReviewJobQueueService.Claim claim) {
        long ttlMs = queue.heartbeatMs() * 3;
        guard.ifPresent(metrics -> metrics.observe(claim, ttlMs));
        var beat = heartbeats.scheduleWithFixedDelay(() -> {
            try {
                if (queue.heartbeat(claim)) guard.ifPresent(metrics -> metrics.observe(claim, ttlMs));
            } catch (RuntimeException ex) {
                log.warn("Lease renewal failed for {}", claim.id());
            }
        }, queue.heartbeatMs(), queue.heartbeatMs(), TimeUnit.MILLISECONDS);
        try {
            Map<String, Object> request = mapper.readValue(claim.payload(), new TypeReference<>() {});
            var response = engine.runCodeReview(request, claim.actor().getUserId().toString(), claim.role().name());
            queue.complete(claim, response);
        } catch (JsonProcessingException ex) {
            queue.fail(claim, new IllegalStateException("Invalid job payload"));
        } catch (RuntimeException ex) {
            queue.fail(claim, ex);
        } finally {
            beat.cancel(false);
            guard.ifPresent(metrics -> metrics.observe(claim, 0));
        }
    }

    @PreDestroy
    void stop() {
        pollers.shutdownNow();
        heartbeats.shutdownNow();
    }
}
