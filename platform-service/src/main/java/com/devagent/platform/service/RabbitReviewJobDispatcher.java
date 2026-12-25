package com.devagent.platform.service;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.amqp.core.MessageBuilder;
import org.springframework.amqp.core.MessageDeliveryMode;
import org.springframework.amqp.core.MessageProperties;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

@Component
@ConditionalOnProperty(name = "devagent.queue.transport", havingValue = "rabbitmq")
public class RabbitReviewJobDispatcher implements ReviewJobDispatcher {
    private final RabbitTemplate rabbit;
    private final ObjectMapper mapper;
    private final String exchange;
    private final String routingKey;
    private final String dlx;

    public RabbitReviewJobDispatcher(RabbitTemplate rabbit, ObjectMapper mapper,
                                     @Value("${devagent.queue.exchange}") String exchange,
                                     @Value("${devagent.queue.routing-key}") String routingKey,
                                     @Value("${devagent.queue.dlx-exchange}") String dlx) {
        this.rabbit = rabbit;
        this.mapper = mapper;
        this.exchange = exchange;
        this.routingKey = routingKey;
        this.dlx = dlx;
    }

    @Override
    public void publish(Notification notice, boolean deadLetter) {
        try {
            var message = MessageBuilder.withBody(mapper.writeValueAsBytes(notice))
                    .setContentType(MessageProperties.CONTENT_TYPE_JSON)
                    .setDeliveryMode(MessageDeliveryMode.PERSISTENT)
                    .setMessageId(notice.jobId().toString()).build();
            rabbit.send(deadLetter ? dlx : exchange, routingKey, message);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("Cannot encode job notification", e);
        }
    }
}
