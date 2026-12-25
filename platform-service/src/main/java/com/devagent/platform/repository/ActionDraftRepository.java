package com.devagent.platform.repository;

import com.devagent.platform.domain.ActionDraftEntity;
import com.devagent.platform.domain.DraftStatus;
import org.springframework.data.jpa.repository.JpaRepository;

import jakarta.persistence.LockModeType;
import org.springframework.data.jpa.repository.Lock;
import org.springframework.data.jpa.repository.Query;
import java.util.Optional;
import java.util.List;
import java.util.UUID;

public interface ActionDraftRepository extends JpaRepository<ActionDraftEntity, UUID> {
    @Query("select d.repositoryId from ActionDraftEntity d where d.id = :id")
    Optional<UUID> repositoryOf(UUID id);

    @Lock(LockModeType.PESSIMISTIC_WRITE)
    Optional<ActionDraftEntity> findLockedById(UUID id);

    @Lock(LockModeType.PESSIMISTIC_WRITE)
    List<ActionDraftEntity> findByRepositoryIdAndTargetNumberAndStatus(UUID repositoryId, Integer targetNumber, DraftStatus status);
    List<ActionDraftEntity> findByRepositoryIdAndReviewRecordId(UUID repositoryId, UUID reviewRecordId);
    List<ActionDraftEntity> findByRepositoryIdOrderByCreatedAtDesc(UUID repositoryId);
    List<ActionDraftEntity> findByRepositoryIdAndStatusOrderByCreatedAtDesc(UUID repositoryId, DraftStatus status);
}
