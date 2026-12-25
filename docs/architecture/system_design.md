# System Design — MergeGuardAgent

MergeGuardAgent separates **authorization, state ownership, and external writes** from **LLM reasoning and read-only evidence inspection** across two independently deployable planes.

## Design Principles

1. **Physical Read/Write Isolation** — The Python agent plane (`backend/`) holds no external GitHub write credentials and exposes no write-back endpoints. Every repository mutation (PR comment, label addition, issue action) flows through an approved `ActionDraft` in the Spring Boot control plane (`platform-service/`).
2. **Transactional Outbox + Fenced Queue Execution** — Review requests commit atomically with queued job rows in PostgreSQL before notifying RabbitMQ. Workers claim jobs via `FOR UPDATE SKIP LOCKED`, renew Redis/DB lease heartbeats, and carry monotonic fencing tokens so stale workers cannot overwrite newer heads.
3. **Lossless Evidence Offloading** — Raw PR diffs and sanitized CI logs are stored in a local SQLite WAL evidence store (`EvidenceOffloadStore`) rather than summarized lossily. Both internal agents and external MCP clients read exact numbered line windows on demand.
4. **Sanitized Telemetry** — OpenTelemetry spans capture latency, token usage, cache metrics, retry counts, and routing decisions without exporting raw diffs, prompts, responses, or credentials.

## Component Topology

```mermaid
flowchart LR
    classDef client fill:#eef2ff,stroke:#4f46e5,color:#1e1b4b
    classDef control fill:#ecfdf5,stroke:#059669,color:#064e3b
    classDef exec fill:#eff6ff,stroke:#2563eb,color:#1e3a8a
    classDef data fill:#f8fafc,stroke:#475569,color:#0f172a

    UI["Next.js UI"]:::client --> CP["Spring Boot Control Plane"]:::control
    CP --> PG[("PostgreSQL + pgvector")]:::data
    CP --> MQ["RabbitMQ + DLQ"]:::data
    CP --> RD["Redis"]:::data
    CP -->|"Internal Token"| EP["FastAPI + LangGraph Plane"]:::exec
    EP --> EV[("SQLite WAL Evidence")]:::data
    MCP["FastMCP Server"]:::exec --> EV
    CP -->|"Approved Only"| GH["GitHub API"]:::data
```

## Planes Summary

| Plane | Stack | Responsibilities |
| :--- | :--- | :--- |
| **Control Plane** (`platform-service/`) | Java 17, Spring Boot 3.3, Spring Security, JPA | JWT auth, 4-role repo RBAC (`OWNER`, `MAINTAINER`, `DEVELOPER`, `VIEWER`), separation of duties, transactional outbox, fenced queue worker, approval integrity & `AuditLog`, sole GitHub write client. |
| **Execution Plane** (`backend/`) | Python 3.11, FastAPI, LangGraph, FastMCP, LiteLLM | Adaptive review orchestration, declarative review skills, lossless diff/CI evidence store, read-only MCP server, RAG retrieval (`pgvector` / optional `Milvus`), structured verification & repair. |
| **Frontend** (`frontend/`) | Next.js, TypeScript, Tailwind CSS | Repository management, PR review dashboard, evidence inspection, ActionDraft approval queue, CI debug & evaluation explorer. |
