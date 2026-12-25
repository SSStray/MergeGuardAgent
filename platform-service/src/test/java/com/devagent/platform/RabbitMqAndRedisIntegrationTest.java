package com.devagent.platform;

import com.devagent.platform.client.AgentEngineClient;
import com.devagent.platform.domain.*;
import com.devagent.platform.repository.*;
import com.devagent.platform.security.PlatformUserDetails;
import com.devagent.platform.service.*;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.amqp.AmqpRejectAndDontRequeueException;
import org.springframework.amqp.core.*;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.ValueOperations;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

import java.util.List;
import java.util.Map;
import java.util.UUID;

import static org.assertj.core.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest(properties = {
        "spring.datasource.url=jdbc:h2:mem:broker;MODE=PostgreSQL;DB_CLOSE_DELAY=-1",
        "devagent.queue.transport=rabbitmq", "devagent.queue.workers=0",
        "devagent.redis.enabled=true", "devagent.redis.rate-limit-per-minute=1"
})
@AutoConfigureMockMvc
class RabbitMqAndRedisIntegrationTest {
    @MockBean RabbitTemplate rabbit;
    @MockBean StringRedisTemplate redis;
    @MockBean AgentEngineClient engine;
    @Autowired Declarables topology;
    @Autowired RabbitReviewJobConsumer consumer;
    @Autowired ReviewOrchestrationService reviews;
    @Autowired ReviewJobDispatcher dispatcher;
    @Autowired ReviewJobWorker worker;
    @Autowired RedisRateLimitGuard guard;
    @Autowired ReviewJobRepository jobs;
    @Autowired UserAccountRepository users;
    @Autowired RepositoryEntityRepository repos;
    @Autowired PlatformTransactionManager transactions;
    @Autowired ObjectMapper mapper;
    @Autowired MockMvc mvc;
    UUID repo;
    PlatformUserDetails actor;

    @BeforeEach
    @SuppressWarnings("unchecked")
    void setup() {
        String name = UUID.randomUUID().toString();
        actor = new PlatformUserDetails(users.save(new UserAccount(name, name+"@example.org", "", Role.OWNER)));
        repo = repos.save(new RepositoryEntity("org", name, "main", actor.getUserId())).getId();
        when(redis.opsForValue()).thenReturn(mock(ValueOperations.class));
        when(engine.runCodeReview(any(), any(), any())).thenReturn(Map.of("pr_report", Map.of("summary", "ok")));
    }

    ReviewJobEntity submit(String head) {
        var receipt = reviews.triggerCodeReviewAsync(actor, repo, Map.of("number", 1), null, head, null, false);
        return jobs.findByReviewRecordId((UUID) receipt.get("reviewRecordId")).orElseThrow();
    }

    Message dispatch() {
        var captured = ArgumentCaptor.forClass(Message.class);
        verify(rabbit).send(eq("devagent.review.exchange"), eq("review.job.dispatch"), captured.capture());
        return captured.getValue();
    }

    @Test
    void durableTopologyAndDeadLetterRoute() {
        assertThat(topology.getDeclarablesByType(TopicExchange.class)).allMatch(TopicExchange::isDurable)
                .extracting(TopicExchange::getName).containsExactlyInAnyOrder("devagent.review.exchange", "devagent.review.dlx");
        var queues = topology.getDeclarablesByType(Queue.class);
        assertThat(queues).allMatch(Queue::isDurable).extracting(Queue::getName)
                .containsExactlyInAnyOrder("devagent.review.jobs", "devagent.review.jobs.dlq");
        assertThat(queues.stream().filter(q -> q.getName().equals("devagent.review.jobs")).findFirst().orElseThrow()
                .getArguments()).containsEntry("x-dead-letter-exchange", "devagent.review.dlx");
        assertThat(topology.getDeclarablesByType(Binding.class)).extracting(Binding::getRoutingKey)
                .containsExactlyInAnyOrder("review.job.dispatch", "#");
    }

    @Test
    void dispatchesOnlyAfterCommitAndNeverOnRollbackOrDuplicate() throws Exception {
        var job = submit("a");
        assertThat(submit("a").getId()).isEqualTo(job.getId());
        Message notice = dispatch();
        assertThat(mapper.readValue(notice.getBody(), Map.class))
                .isEqualTo(Map.of("jobId", job.getId().toString(), "repositoryId", repo.toString(), "headSha", "a"));
        clearInvocations(rabbit);
        var tx = new TransactionTemplate(transactions);
        tx.executeWithoutResult(status -> {
            dispatcher.afterCommit(job, false);
            verifyNoInteractions(rabbit);
            status.setRollbackOnly();
        });
        verifyNoInteractions(rabbit);
        tx.executeWithoutResult(status -> {
            dispatcher.afterCommit(job, false);
            verifyNoInteractions(rabbit);
        });
        dispatch();
        consumer.receive(notice);
    }

    @Test
    void targetedClaimIgnoresStaleAndDuplicateMessages() {
        var old = submit("old");
        Message stale = dispatch();
        clearInvocations(rabbit);
        var current = submit("new");
        var notice = dispatch();
        consumer.receive(stale);
        verifyNoInteractions(engine);
        consumer.receive(notice);
        consumer.receive(notice);
        verify(engine, times(1)).runCodeReview(any(), eq(actor.getUserId().toString()), eq("OWNER"));
        assertThat(jobs.findById(old.getId()).orElseThrow().getStatus()).isEqualTo(ReviewJobStatus.SUPERSEDED);
        var finished = jobs.findById(current.getId()).orElseThrow();
        assertThat(finished.getStatus()).isEqualTo(ReviewJobStatus.COMPLETED);
        assertThat(finished.getFencingToken()).isOne();
        verify(redis).delete(startsWith("devagent:review:inflight:" + repo));
    }

    @Test
    void terminalFailureMirroredToDlxAndMalformedMessageRejected() {
        when(engine.runCodeReview(any(), any(), any())).thenThrow(new IllegalStateException("invalid"));
        var job = submit("bad");
        consumer.receive(dispatch());
        assertThat(jobs.findById(job.getId()).orElseThrow().getStatus()).isEqualTo(ReviewJobStatus.DEAD_LETTER);
        verify(rabbit).send(eq("devagent.review.dlx"), eq("review.job.dispatch"), any(Message.class));
        assertThatThrownBy(() -> consumer.receive(new Message(new byte[0])))
                .isInstanceOf(AmqpRejectAndDontRequeueException.class);
    }

    @Test
    void committedJobSurvivesPublishFailure() {
        doThrow(new IllegalStateException("unavailable")).when(rabbit).send(anyString(), anyString(), any(Message.class));
        var job = submit("recover");
        assertThat(job.getStatus()).isEqualTo(ReviewJobStatus.QUEUED);
        assertThat(worker.poll("reconciliation")).isTrue();
        assertThat(jobs.findById(job.getId()).orElseThrow().getStatus()).isEqualTo(ReviewJobStatus.COMPLETED);
    }

    @Test
    void limitIsScopedAndRedisOutageFailsOpen() {
        var keys = List.of("devagent:review:rate:" + repo + ":" + actor.getUserId());
        when(redis.execute(org.mockito.ArgumentMatchers.<RedisScript<Long>>any(), eq(keys)))
                .thenReturn(1L, 2L).thenThrow(new IllegalStateException("offline"));
        guard.check(repo, actor.getUserId());
        assertThatThrownBy(() -> submit("limited")).isInstanceOfSatisfying(ResponseStatusException.class,
                ex -> assertThat(ex.getStatusCode().value()).isEqualTo(429));
        verifyNoInteractions(rabbit);
        guard.check(repo, actor.getUserId());
    }

    @Test
    void healthAndBrowserPreflightAreAvailableWithoutCredentials() throws Exception {
        mvc.perform(get("/actuator/health")).andExpect(status().isOk());
        mvc.perform(options("/api/v1/auth/login").header("Origin", "http://localhost:3000")
                .header("Access-Control-Request-Method", "POST")).andExpect(status().isOk())
                .andExpect(header().string("Access-Control-Allow-Origin", "http://localhost:3000"));
    }
}
