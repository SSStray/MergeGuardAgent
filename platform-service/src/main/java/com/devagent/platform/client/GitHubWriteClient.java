package com.devagent.platform.client;

import com.devagent.platform.domain.ActionDraftEntity;
import com.devagent.platform.domain.RepositoryEntity;

import java.util.Map;

/**
 * Control-plane-only external GitHub write executor.
 * Only invoked by {@code ActionDraftService} AFTER RBAC + content-hash human approval passes.
 */
public interface GitHubWriteClient {
    Map<String, Object> executeDraft(RepositoryEntity repo, ActionDraftEntity draft, String idempotencyKey);
}
