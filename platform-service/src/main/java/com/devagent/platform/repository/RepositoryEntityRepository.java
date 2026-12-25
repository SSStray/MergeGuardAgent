package com.devagent.platform.repository;

import com.devagent.platform.domain.RepositoryEntity;
import jakarta.persistence.LockModeType;
import org.springframework.data.jpa.repository.Lock;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Optional;
import java.util.UUID;

public interface RepositoryEntityRepository extends JpaRepository<RepositoryEntity, UUID> {
    @Lock(LockModeType.PESSIMISTIC_WRITE)
    Optional<RepositoryEntity> findForReviewById(UUID id);

    Optional<RepositoryEntity> findByFullName(String fullName);
    boolean existsByFullName(String fullName);
}
