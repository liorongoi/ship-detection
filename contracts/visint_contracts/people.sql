-- Who may use a shared server, one file beside the libraries. Times are UTC text.

CREATE TABLE person (
    id          TEXT PRIMARY KEY,
    -- Never changed and never given to anyone else, because the decisions are kept under it.
    name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
    role        TEXT NOT NULL CHECK (role IN ('member', 'administrator')),
    -- SHA-256 of the secret in the personal link. Empty: the person may not come in any more.
    secret_hash TEXT UNIQUE,
    created_utc TEXT NOT NULL,
    seen_utc    TEXT
) STRICT;

PRAGMA user_version = 1;
