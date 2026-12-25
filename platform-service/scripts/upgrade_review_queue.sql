-- Run once before starting the new service on an existing Hibernate-managed PostgreSQL database.
BEGIN;

ALTER TABLE platform_review_records
    ADD COLUMN IF NOT EXISTS head_sha varchar(80),
    ADD COLUMN IF NOT EXISTS pr_author_username varchar(160),
    DROP CONSTRAINT IF EXISTS platform_review_records_status_check;
ALTER TABLE platform_review_records ADD CONSTRAINT platform_review_records_status_check
    CHECK (status IN ('PENDING','RUNNING','COMPLETED','FAILED','SUPERSEDED'));

ALTER TABLE platform_action_drafts
    ADD COLUMN IF NOT EXISTS head_sha varchar(80),
    ADD COLUMN IF NOT EXISTS pr_author_username varchar(160),
    DROP CONSTRAINT IF EXISTS platform_action_drafts_status_check;
ALTER TABLE platform_action_drafts ADD CONSTRAINT platform_action_drafts_status_check
    CHECK (status IN ('PENDING_CONFIRMATION','APPROVED_AND_EXECUTED','EXECUTION_FAILED',
                      'REJECTED','CANCELLED','EXPIRED_STALE'));

UPDATE platform_action_drafts d
SET head_sha = r.head_sha, pr_author_username = r.pr_author_username
FROM platform_review_records r
WHERE d.review_record_id = r.id AND d.repository_id = r.repository_id
  AND d.target_number = r.pr_number AND d.head_sha IS NULL AND r.head_sha IS NOT NULL;

CREATE TABLE IF NOT EXISTS review_jobs (
    id uuid PRIMARY KEY,
    review_record_id uuid NOT NULL UNIQUE REFERENCES platform_review_records(id),
    repository_id uuid NOT NULL,
    pr_number integer,
    head_sha varchar(80),
    status varchar(255) NOT NULL CHECK (status IN ('QUEUED','RUNNING','COMPLETED','SUPERSEDED','DEAD_LETTER')),
    attempt_count integer NOT NULL,
    max_attempts integer NOT NULL,
    next_attempt_at timestamptz NOT NULL,
    lease_owner varchar(255),
    lease_expires_at timestamptz,
    fencing_token bigint NOT NULL,
    request_payload_json text NOT NULL,
    actor_username varchar(255) NOT NULL,
    last_error varchar(1000),
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS job_due ON review_jobs(status, next_attempt_at, created_at);
CREATE INDEX IF NOT EXISTS job_lease ON review_jobs(status, lease_expires_at);
CREATE INDEX IF NOT EXISTS job_pr ON review_jobs(repository_id, pr_number, status);
COMMIT;
