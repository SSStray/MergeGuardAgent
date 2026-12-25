package com.devagent.platform.config;

import org.springframework.amqp.core.*;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration(proxyBeanMethods = false)
@ConditionalOnProperty(name = "devagent.queue.transport", havingValue = "rabbitmq")
public class RabbitReviewJobConfig {
    @Bean
    public Declarables reviewTopology(@Value("${devagent.queue.exchange}") String exchange,
                                      @Value("${devagent.queue.routing-key}") String routingKey,
                                      @Value("${devagent.queue.queue-name}") String queueName,
                                      @Value("${devagent.queue.dlx-exchange}") String dlx,
                                      @Value("${devagent.queue.dlq-name}") String dlqName) {
        var topic = new TopicExchange(exchange, true, false);
        var dead = new TopicExchange(dlx, true, false);
        var jobs = QueueBuilder.durable(queueName).deadLetterExchange(dlx).build();
        var failed = QueueBuilder.durable(dlqName).build();
        return new Declarables(topic, dead, jobs, failed,
                BindingBuilder.bind(jobs).to(topic).with(routingKey),
                BindingBuilder.bind(failed).to(dead).with("#"));
    }
}
