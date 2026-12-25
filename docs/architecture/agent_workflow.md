# Agent Workflow — MergeGuardAgent

MergeGuardAgent executes pull-request risk analysis as a bounded, evidence-grounded workflow invoked asynchronously by the Spring Boot control plane.

## End-to-End Orchestration

```mermaid
flowchart TB
    classDef stage fill:#eff6ff,stroke:#2563eb,color:#1e3a8a
    classDef gate fill:#ecfdf5,stroke:#059669,color:#064e3b
    classDef store fill:#f8fafc,stroke:#475569,color:#0f172a

    IN["PR Diff + CI Log + Repo Context"]:::store --> OFF["1. Lossless Evidence Offload<br/>(Index Hunks & Sanitized CI Anchors)"]:::stage
    OFF --> ROUTE["2. Adaptive Strategy & Skill Routing<br/>(Size-Based / On-Demand / File Map-Reduce)"]:::stage
    ROUTE --> INSPECT["3. Bounded Evidence Inspection<br/>(read_diff_lines · read_ci_window · read_repo_file)"]:::stage
    INSPECT --> REV["4. Conditional Reviewer Verification<br/>(Cross-Source Check & Evidence-Gap Readback)"]:::gate
    REV --> REPAIR["5. Schema + Merge-Policy Validation<br/>(Partial Field Repair)"]:::gate
    REPAIR --> OUT["6. Grounded Report + Read-Only ActionDrafts"]:::store
```

## Key Stages

1. **Evidence Offloading (`backend/app/services/evidence_offload.py`)**: Raw patches and sanitized CI logs are persisted losslessly with line numbers, hunk boundaries, and CI anchor previews.
2. **Skill & Strategy Selection (`backend/app/skills/`, `backend/app/services/agents/`)**: Declarative skill manifests guide PR review, CI debugging, and safety-draft generation while respecting explicit token and turn budgets.
3. **Conditional Reviewer Audit**: High-risk blocking candidates or uninspected CI failure signals trigger targeted line-window verification to verify evidence grounding before emitting final recommendations.
4. **Two-Layer Output Validation (`backend/app/services/structured_repair.py`)**: Validates both Pydantic JSON Schema and deterministic merge-policy invariants (forbidding `"建议合入"` when P1/P2 blockers or failed CI exist, rejecting hallucinated filenames, and preserving valid fields during partial repair).
5. **Read-Only Draft Output**: Emits structured review findings and read-only `ActionDraft` proposals back to the Spring Boot control plane for human review and approval.
