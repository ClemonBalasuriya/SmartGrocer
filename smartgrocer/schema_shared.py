"""Tables owned by the management layer but created by core at start-up
(3.1 layer rule: db.py must not import the dashboard or RAMIS code). The
dashboard's analytics cache and the RAMIS queue read their CREATE statements
from here, so there is still only one copy of each."""

ANALYTICS_SCHEMA = """
CREATE TABLE IF NOT EXISTS analytics_cache (
    kind          TEXT PRIMARY KEY,
    payload_json  TEXT NOT NULL,
    computed_at   TEXT NOT NULL,
    data_from     TEXT,
    data_to       TEXT,
    seconds       REAL,
    error         TEXT
);
"""

RAMIS_SCHEMA = """
CREATE TABLE IF NOT EXISTS ramis_submissions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_type      TEXT NOT NULL,          -- invoice | credit_note | debit_note
    doc_id        INTEGER NOT NULL,
    doc_uuid      TEXT NOT NULL UNIQUE,
    status        TEXT NOT NULL DEFAULT 'pending',
    attempts      INTEGER NOT NULL DEFAULT 0,
    next_try_at   TEXT,
    last_error    TEXT,
    reference     TEXT,
    queued_at     TEXT NOT NULL,
    submitted_at  TEXT,
    payload_json  TEXT
);
CREATE INDEX IF NOT EXISTS idx_ramis_status ON ramis_submissions(status, next_try_at);
"""


def apply(conn) -> None:
    conn.executescript(ANALYTICS_SCHEMA)
    conn.executescript(RAMIS_SCHEMA)
