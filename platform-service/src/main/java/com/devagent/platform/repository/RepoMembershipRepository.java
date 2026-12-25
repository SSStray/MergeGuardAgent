package com.devagent.platform.repository;

import com.devagent.platform.domain.RepoMembership;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;
import java.util.UUID;

public interface RepoMembershipRepository extends JpaRepository<RepoMembership, UUID> {
    Optional<RepoMembership> findByRepositoryIdAndUserId(UUID repositoryId, UUID userId);
    List<RepoMembership> findByUserId(UUID userId);
    List<RepoMembership> findByRepositoryId(UUID repositoryId);
}
