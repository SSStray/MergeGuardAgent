package com.devagent.platform.repository;

import com.devagent.platform.domain.ReviewRecord;
import com.devagent.platform.domain.ReviewStatus;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

public interface ReviewRecordRepository extends JpaRepository<ReviewRecord, UUID> {
    Optional<ReviewRecord> findFirstByRepositoryIdAndPrNumberAndHeadShaIsNotNullOrderByCreatedAtDesc(
            UUID repositoryId, Integer prNumber);
    Optional<ReviewRecord> findFirstByRepositoryIdAndPrNumberOrderByCreatedAtDesc(UUID repositoryId, Integer prNumber);
    Optional<ReviewRecord> findByIdAndRepositoryId(UUID id, UUID repositoryId);
    Optional<ReviewRecord> findFirstByRepositoryIdAndPrNumberAndHeadShaAndStatusInOrderByCreatedAtDesc(
            UUID repositoryId, Integer prNumber, String headSha, Collection<ReviewStatus> statuses);

    boolean existsByRepositoryIdAndDiffArtifactId(UUID repositoryId, String diffArtifactId);
    boolean existsByRepositoryIdAndCiArtifactId(UUID repositoryId, String ciArtifactId);

    List<ReviewRecord> findByRepositoryIdOrderByCreatedAtDesc(UUID repositoryId);
}
