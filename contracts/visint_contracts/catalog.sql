-- The catalog: what the operator's image folders hold. One file for all libraries.
-- It is an index. The images stay in their folders, and it can be built again from them.
-- Times are UTC text such as 2026-12-23T14:05:09Z. Positions are WGS 84 degrees.

PRAGMA foreign_keys = ON;

CREATE TABLE folder (
    id         TEXT PRIMARY KEY,
    path       TEXT NOT NULL UNIQUE,
    -- 1: imported images are saved here. At most one folder has it.
    home       INTEGER NOT NULL DEFAULT 0 CHECK (home IN (0, 1)),
    looked_utc TEXT,                                 -- the last look that worked
    first_utc  TEXT,                                 -- the first one: what it found is not new
    problem    TEXT                                  -- why the last look did not work
) STRICT;
CREATE UNIQUE INDEX one_home ON folder (home) WHERE home = 1;

CREATE TABLE entry (
    number          INTEGER PRIMARY KEY,
    id              TEXT NOT NULL UNIQUE,
    folder_id       TEXT NOT NULL REFERENCES folder (id) ON DELETE CASCADE,
    path            TEXT NOT NULL UNIQUE,
    name            TEXT NOT NULL,
    kind            TEXT NOT NULL CHECK (kind IN ('product', 'picture', 'movie')),
    satellite       TEXT,                            -- empty: not one that the app reads
    product_type    TEXT,
    time_utc        TEXT,
    orbit_direction TEXT,
    cloud           REAL,                            -- percent, as the maker states it
    footprint       TEXT,                            -- GeoJSON polygon
    -- The box round it. East is above 180 if it crosses the date line.
    west REAL, south REAL, east REAL, north REAL,
    checksum        TEXT,                            -- of names and sizes: finds a second copy
    size_bytes      INTEGER NOT NULL,
    stamp           TEXT NOT NULL,                   -- changes when the files do
    problem         TEXT,                            -- why it cannot be used
    gone            INTEGER NOT NULL DEFAULT 0 CHECK (gone IN (0, 1)), -- not there at the last look
    -- 1: the app saved it here, so it is no new arrival for a workflow that watches the folder.
    saved           INTEGER NOT NULL DEFAULT 0 CHECK (saved IN (0, 1)),
    added_utc       TEXT NOT NULL
) STRICT;
CREATE INDEX entry_folder ON entry (folder_id);
CREATE INDEX entry_time ON entry (satellite, time_utc);
CREATE INDEX entry_copy ON entry (checksum, number);

PRAGMA user_version = 2;
