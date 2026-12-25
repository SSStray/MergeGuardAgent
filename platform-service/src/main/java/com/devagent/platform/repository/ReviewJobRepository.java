package com.devagent.platform.repository;

import com.devagent.platform.domain.*;
import jakarta.persistence.LockModeType;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Lock;
import java.util.*;

public interface ReviewJobRepository extends JpaRepository<ReviewJobEntity, UUID> {
    @Lock(LockModeType.PESSIMISTIC_WRITE)
    Optional<ReviewJobEntity> findLockedById(UUID id);

    @Lock(LockModeType.PESSIMISTIC_WRITE)
    List<ReviewJobEntity> findByRepositoryIdAndPrNumberAndStatusIn(
            UUID repositoryId, Integer prNumber, Collection<ReviewJobStatus> states);

    Optional<ReviewJobEntity> findByReviewRecordId(UUID recordId);
}
