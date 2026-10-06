-- V14.3.1/V14.3.2 canonical approval store (additive). Applied via CREATE IF NOT EXISTS by
-- core.v14.approvals (lazily, only when DOOM_V14_APPROVALS_ENABLED=1).
-- Generated from core/v14/approvals_schema.py; keep in sync.

CREATE TABLE IF NOT EXISTS doom_v14_approval_requests (
    approval_id VARCHAR(64) PRIMARY KEY,
    owner_id VARCHAR(128) NOT NULL,
    origin_channel VARCHAR(16) NOT NULL,
    origin_session_id VARCHAR(128) NOT NULL,
    origin_enrollment_id VARCHAR(128) NOT NULL DEFAULT '',
    subject_kind VARCHAR(32) NOT NULL,
    action VARCHAR(64) NOT NULL,
    risk VARCHAR(16) NOT NULL,
    subject TEXT NOT NULL,
    subject_hash CHAR(64) NOT NULL,
    state VARCHAR(16) NOT NULL,
    created_unix_ms BIGINT NOT NULL,
    expires_unix_ms BIGINT NOT NULL,
    decided_unix_ms BIGINT NOT NULL DEFAULT 0,
    approver_channel VARCHAR(16) NOT NULL DEFAULT '',
    approver_session_id VARCHAR(128) NOT NULL DEFAULT '',
    authorization_hash VARCHAR(64) NOT NULL DEFAULT '',
    consumed_unix_ms BIGINT NOT NULL DEFAULT 0,
    reason VARCHAR(48) NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1,
    CHECK (state IN ('PENDING', 'APPROVED', 'CONSUMED', 'REJECTED', 'REVOKED', 'EXPIRED', 'INVALIDATED')),
    CHECK (expires_unix_ms > created_unix_ms),
    CHECK (version >= 1)
);

CREATE INDEX IF NOT EXISTS idx_doom_v14_approval_requests_owner_state ON doom_v14_approval_requests (owner_id, state, expires_unix_ms);

CREATE INDEX IF NOT EXISTS idx_doom_v14_approval_requests_origin ON doom_v14_approval_requests (origin_session_id);

CREATE INDEX IF NOT EXISTS idx_doom_v14_approval_requests_subject ON doom_v14_approval_requests (subject_hash);

CREATE INDEX IF NOT EXISTS idx_doom_v14_approval_requests_expires ON doom_v14_approval_requests (expires_unix_ms);

CREATE TABLE IF NOT EXISTS doom_v14_origin_sessions (
    session_id VARCHAR(128) PRIMARY KEY,
    owner_id VARCHAR(128) NOT NULL,
    channel VARCHAR(16) NOT NULL,
    enrollment_id VARCHAR(128) NOT NULL,
    expires_unix_ms BIGINT NOT NULL,
    revoked BOOLEAN NOT NULL DEFAULT FALSE,
    updated_unix_ms BIGINT NOT NULL,
    CHECK (channel IN ('voice', 'console'))
);

CREATE INDEX IF NOT EXISTS idx_doom_v14_origin_sessions_expires ON doom_v14_origin_sessions (expires_unix_ms);
