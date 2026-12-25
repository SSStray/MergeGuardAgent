package com.devagent.platform.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.amqp.AmqpRejectAndDontRequeueException;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.util.UUID;

@Component
@ConditionalOnProperty(name = "devagent.queue.transport", havingValue = "rabbitmq")
public class RabbitReviewJobConsumer {
    private final ReviewJobQueueService queue;
    private final ReviewJobWorker worker;
    private final ObjectMapper mapper;

    public RabbitReviewJobConsumer(ReviewJobQueueService queue, ReviewJobWorker worker, ObjectMapper mapper) {
        this.queue = queue;
        this.worker = worker;
        this.mapper = mapper;
    }

    @RabbitListener(queues = "${devagent.queue.queue-name}", ackMode = "AUTO")
    public void receive(Message message) {
        ReviewJobDispatcher.Notification notice;
        try {
            notice = mapper.readValue(message.getBody(), ReviewJobDispatcher.Notification.class);
        } catch (IOException invalid) {
            throw new AmqpRejectAndDontRequeueException("Invalid notification");
        }
        if (notice == null || notice.jobId() == null || notice.repositoryId() == null) {
            throw new AmqpRejectAndDontRequeueException("Missing job or repository id");
        }
        // The database supplies all execution inputs. Duplicate or capacity-blocked notices
        // can be acknowledged because the reconciliation sweep sees every due job.
        queue.claimById(notice.jobId(), "rabbit-" + UUID.randomUUID()).ifPresent(worker::execute);
    }
}
