package com.devagent.platform.service;

import com.devagent.platform.domain.ReviewJobEntity;
import org.slf4j.LoggerFactory;
import org.springframework.transaction.support.TransactionSynchronization;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.util.UUID;

public interface ReviewJobDispatcher {
    record Notification(UUID jobId, UUID repositoryId, String headSha) {}

    void publish(Notification notification, boolean deadLetter);

    default void afterCommit(ReviewJobEntity job, boolean deadLetter) {
        var notice = new Notification(job.getId(), job.getRepositoryId(), job.getHeadSha());
        TransactionSynchronizationManager.registerSynchronization(new TransactionSynchronization() {
            @Override
            public void afterCommit() {
                try {
                    publish(notice, deadLetter);
                } catch (RuntimeException failure) {
                    LoggerFactory.getLogger(ReviewJobDispatcher.class).warn(
                            "Broker notification failed for {} (deadLetter={}, {}). State retained in PostgreSQL",
                            notice.jobId(), deadLetter, failure.getClass().getSimpleName());
                }
            }
        });
    }
}
