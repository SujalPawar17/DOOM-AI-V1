"""V14.3.1 canonical approval store DDL (additive). Applied via the existing
CREATE ... IF NOT EXISTS pattern (see orchestration/task/ledger_schema.py) by
core.v14.approvals.PostgresApprovalStore.ensure_schema. SQL mirror:
core/v14/migrations/v143_approvals.sql (canonical table name).

The table name is a parameter only so tests can use an isolated table; it is
validated as a plain identifier and composed with psycopg2.sql.Identifier.
"""

from __future__ import annotations

import re
from typing import Tuple

DEFAULT_TABLE = "doom_v14_approval_requests"
_TABLE_RE = re.compile(r"^[a-z_][a-z0-9_]{0,39}$")  # keeps derived index names < 63 chars

STATES = ("PENDING", "APPROVED", "CONSUMED", "REJECTED", "REVOKED", "EXPIRED", "INVALIDATED")


def valid_table_name(name: str) -> bool:
    return bool(_TABLE_RE.match(str(name or "")))


def approval_ddl(table: str = DEFAULT_TABLE) -> Tuple[str, ...]:
    """DDL statements for ``table``. Callers must pass a validated table name."""
    if not valid_table_name(table):
        raise ValueError("invalid approval table name")
    states = ", ".join(f"'{s}'" for s in STATES)
    return (
        f"""
        CREATE TABLE IF NOT EXISTS {table} (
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
            CHECK (state IN ({states})),
            CHECK (expires_unix_ms > created_unix_ms),
            CHECK (version >= 1)
        );
        """,
        f"CREATE INDEX IF NOT EXISTS idx_{table}_owner_state ON {table} (owner_id, state, expires_unix_ms);",
        f"CREATE INDEX IF NOT EXISTS idx_{table}_origin ON {table} (origin_session_id);",
        f"CREATE INDEX IF NOT EXISTS idx_{table}_subject ON {table} (subject_hash);",
        f"CREATE INDEX IF NOT EXISTS idx_{table}_expires ON {table} (expires_unix_ms);",
    )


APPROVAL_DDL = approval_ddl(DEFAULT_TABLE)


# --- V14.3.2: cross-process origin-session registry -------------------------------------------
# V14.2 local sessions live in the memory of the process that opened them (e.g. the voice
# process). The approving dashboard is another process, so a session's liveness is published
# here (opened / revoked). Rows hold no credential: a session id grants nothing without the
# in-process HMAC grant and single-use ticket.

DEFAULT_ORIGIN_TABLE = "doom_v14_origin_sessions"


def origin_session_ddl(table: str = DEFAULT_ORIGIN_TABLE) -> Tuple[str, ...]:
    if not valid_table_name(table):
        raise ValueError("invalid origin session table name")
    return (
        f"""
        CREATE TABLE IF NOT EXISTS {table} (
            session_id VARCHAR(128) PRIMARY KEY,
            owner_id VARCHAR(128) NOT NULL,
            channel VARCHAR(16) NOT NULL,
            enrollment_id VARCHAR(128) NOT NULL,
            expires_unix_ms BIGINT NOT NULL,
            revoked BOOLEAN NOT NULL DEFAULT FALSE,
            updated_unix_ms BIGINT NOT NULL,
            CHECK (channel IN ('voice', 'console'))
        );
        """,
        f"CREATE INDEX IF NOT EXISTS idx_{table}_expires ON {table} (expires_unix_ms);",
    )


ORIGIN_SESSION_DDL = origin_session_ddl(DEFAULT_ORIGIN_TABLE)
