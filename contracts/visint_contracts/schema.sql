-- The project database, one SQLite file per project (DAT-1).
-- Times are UTC text such as 2026-12-23T14:05:09Z. Positions are WGS 84 degrees.
-- Only the local service writes here; the worker never does.

PRAGMA foreign_keys = ON;

-- The algorithm of this library, at most one row. Kept, so that its results can be shown where it
-- is not installed. It is never run from here (SEC-4).
CREATE TABLE plugin (
    name  TEXT PRIMARY KEY,
    about TEXT NOT NULL                              -- its plugin.json
) STRICT;

-- What the operator calls a job: runs that belong together. A row of `job` below is one run.
CREATE TABLE image_group (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    created_utc TEXT NOT NULL
) STRICT;

CREATE TABLE image (
    id              TEXT PRIMARY KEY,
    checksum        TEXT NOT NULL UNIQUE,            -- finds an image added twice (IMP-7)
    name            TEXT NOT NULL,                   -- also names the shapefile (OUT-1)
    satellite       TEXT NOT NULL CHECK (satellite IN ('S1', 'S2', 'L8', 'L9')),
    product_type    TEXT NOT NULL,
    time_utc        TEXT NOT NULL,
    orbit_direction TEXT CHECK (orbit_direction IN ('ASCENDING', 'DESCENDING')),
    footprint       TEXT NOT NULL,                   -- GeoJSON polygon
    path            TEXT NOT NULL,
    in_library      INTEGER NOT NULL CHECK (in_library IN (0, 1)),
    usable_area     TEXT,                            -- JSON: what clouds hid (FLT-6)
    -- Counts changes that the shapefile does not have yet: 0 when it is up to date, -1 when
    -- the file must be removed (OUT-5).
    shapefile_due   INTEGER NOT NULL DEFAULT 0,
    match_due       INTEGER NOT NULL DEFAULT 0,      -- 1: to be compared with AIS again (AIS-11)
    -- An image has one result, so its runs are all in the same group. Empty: in none.
    group_id        TEXT REFERENCES image_group (id) ON DELETE SET NULL,
    -- 1: a radar image is placed by the real height of the sea. 0: it was added before the app
    -- knew that height, and everything found in it lies by the height 0 of its product.
    sea_level       INTEGER NOT NULL DEFAULT 0 CHECK (sea_level IN (0, 1)),
    added_utc       TEXT NOT NULL
) STRICT;
CREATE INDEX image_in_group ON image (group_id);

CREATE TABLE job (
    id               TEXT PRIMARY KEY,
    image_id         TEXT NOT NULL REFERENCES image (id) ON DELETE CASCADE,
    earlier_image_id TEXT REFERENCES image (id) ON DELETE SET NULL,
    state            TEXT NOT NULL CHECK (state IN
                         ('queued', 'running', 'paused', 'stopped', 'failed', 'done')),
    position         INTEGER NOT NULL,               -- order in the queue (JOB-10)
    stage            TEXT,
    progress         REAL NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 1),
    seconds_used     REAL NOT NULL DEFAULT 0,
    targets_so_far   INTEGER NOT NULL DEFAULT 0,
    -- Frozen when the job starts, so that a resumed job gives the same result (JOB-5).
    settings         TEXT NOT NULL,                  -- JSON
    cutoff           REAL,                           -- the operator may change it later (DET-7)
    detector         TEXT NOT NULL,
    detector_version TEXT NOT NULL,
    ran_on           TEXT,
    error            TEXT,                           -- in plain words, then any details
    created_utc      TEXT NOT NULL,
    finished_utc     TEXT
) STRICT;
CREATE INDEX job_queue ON job (state, position);
CREATE INDEX job_image ON job (image_id);
CREATE INDEX job_earlier ON job (earlier_image_id);

CREATE TABLE detection (
    number        INTEGER PRIMARY KEY,               -- links to the location index
    id            TEXT NOT NULL UNIQUE,
    image_id      TEXT NOT NULL REFERENCES image (id) ON DELETE CASCADE,
    job_id        TEXT REFERENCES job (id) ON DELETE CASCADE, -- empty if drawn by hand
    source        TEXT NOT NULL CHECK (source IN ('auto', 'manual')),
    lon           REAL NOT NULL CHECK (lon BETWEEN -180 AND 180),
    lat           REAL NOT NULL CHECK (lat BETWEEN -90 AND 90),
    outline       TEXT,                              -- GeoJSON polygon, if areas are looked for
    area_m2       REAL,
    score         REAL,                              -- empty if drawn by hand
    confidence    REAL,
    length_m      REAL,
    width_m       REAL,
    heading_deg   REAL,
    speed_kn      REAL,
    target_type   TEXT,                              -- one of the algorithm's classes, or of AIS
    motion        TEXT NOT NULL CHECK (motion IN ('moving', 'standing')),
    motion_by     TEXT NOT NULL CHECK (motion_by IN
                      ('wake', 'no_wake', 'no_search', 'bands', 'model', 'ais', 'operator')),
    review        TEXT NOT NULL DEFAULT 'unreviewed' CHECK (review IN
                      ('unreviewed', 'accepted', 'edited', 'declined')),
    filter_reason TEXT,                              -- why a filter removed it (FLT-4)
    flags         TEXT NOT NULL DEFAULT '',
    zone          TEXT NOT NULL,
    ais_status    TEXT CHECK (ais_status IN
                      ('matched', 'ambiguous', 'no_match', 'unreliable', 'no_coverage')),
    note          TEXT,                              -- the operator's own words (REV-9)
    before_ais    TEXT,                              -- JSON: what a match with AIS replaced
    CHECK ((source = 'manual') = (job_id IS NULL)),
    CHECK ((source = 'manual') = (score IS NULL))
) STRICT;
CREATE INDEX detection_image ON detection (image_id, review);
CREATE INDEX detection_job ON detection (job_id, filter_reason);

-- Finds the targets in view of the map without reading all of them.
CREATE VIRTUAL TABLE detection_place USING rtree (number, min_lon, max_lon, min_lat, max_lat);
CREATE TRIGGER detection_added AFTER INSERT ON detection BEGIN
    INSERT INTO detection_place VALUES (new.number, new.lon, new.lon, new.lat, new.lat);
END;
CREATE TRIGGER detection_moved AFTER UPDATE OF lon, lat ON detection BEGIN
    UPDATE detection_place
       SET min_lon = new.lon, max_lon = new.lon, min_lat = new.lat, max_lat = new.lat
     WHERE number = new.number;
END;
CREATE TRIGGER detection_removed AFTER DELETE ON detection BEGIN
    DELETE FROM detection_place WHERE number = old.number;
END;

-- What always stands somewhere and is not a target, such as a platform or a mast (FLT-2).
CREATE TABLE fixed_object (
    id        INTEGER PRIMARY KEY,
    lon       REAL NOT NULL CHECK (lon BETWEEN -180 AND 180),
    lat       REAL NOT NULL CHECK (lat BETWEEN -90 AND 90),
    kind      TEXT NOT NULL,
    source    TEXT NOT NULL,                         -- 'operator', or the package it came from
    added_utc TEXT NOT NULL,
    removed   INTEGER NOT NULL DEFAULT 0 CHECK (removed IN (0, 1)) -- taken off by the operator
) STRICT;
CREATE INDEX fixed_object_place ON fixed_object (lat, lon);

CREATE TABLE wake (
    id           TEXT PRIMARY KEY,
    image_id     TEXT NOT NULL REFERENCES image (id) ON DELETE CASCADE,
    detection_id TEXT REFERENCES detection (id) ON DELETE CASCADE, -- empty: no visible target
    line         TEXT NOT NULL,                      -- GeoJSON line, from the target backwards
    confidence   REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1)
) STRICT;
CREATE INDEX wake_image ON wake (image_id);
CREATE INDEX wake_target ON wake (detection_id);

CREATE TABLE ais_layer (
    id             TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    source_path    TEXT NOT NULL,
    column_mapping TEXT NOT NULL,                    -- JSON
    first_utc      TEXT,                             -- empty: shown but never matched (AIS-4)
    last_utc       TEXT,
    targets        INTEGER,
    positions      INTEGER                           -- empty while the file is being read
) STRICT;

CREATE TABLE ais_position (
    id          INTEGER PRIMARY KEY,
    layer_id    TEXT NOT NULL REFERENCES ais_layer (id) ON DELETE CASCADE,
    mmsi        TEXT NOT NULL,
    time_utc    TEXT,
    lon         REAL NOT NULL,
    lat         REAL NOT NULL,
    speed_kn    REAL,
    course_deg  REAL,
    length_m    REAL
) STRICT;
CREATE INDEX ais_time ON ais_position (layer_id, time_utc);

CREATE TABLE ais_match (
    detection_id TEXT PRIMARY KEY REFERENCES detection (id) ON DELETE CASCADE,
    position_id  INTEGER REFERENCES ais_position (id) ON DELETE CASCADE, -- the nearest in time;
                                                     -- empty: the operator says it is none
    distance_m   REAL,
    made_by      TEXT NOT NULL CHECK (made_by IN ('automatic', 'operator'))
) STRICT;
CREATE INDEX ais_match_position ON ais_match (position_id);

-- Where each AIS target should be in an image. Made again with every matching.
CREATE TABLE ais_target (
    image_id    TEXT NOT NULL REFERENCES image (id) ON DELETE CASCADE,
    mmsi        TEXT NOT NULL,
    position_id INTEGER NOT NULL,
    lon         REAL NOT NULL,
    lat         REAL NOT NULL,
    speed_kn    REAL,
    course_deg  REAL,
    length_m    REAL,
    -- missed: it should be visible, but nothing was detected (AIS-9). unused: not expected.
    state       TEXT NOT NULL CHECK (state IN
                    ('matched', 'ambiguous', 'missed', 'unused', 'rejected')),
    rejected_as TEXT,
    PRIMARY KEY (image_id, mmsi)
) STRICT;

-- Every review step, in order. Rows are only ever added (REV-11).
CREATE TABLE decision (
    id           INTEGER PRIMARY KEY,
    detection_id TEXT NOT NULL,                      -- kept after the detection is gone
    time_utc     TEXT NOT NULL,
    field        TEXT NOT NULL,
    old_value    TEXT,
    new_value    TEXT,
    person       TEXT                                -- who it was, on a shared server
) STRICT;
CREATE INDEX decision_detection ON decision (detection_id, id);
CREATE TRIGGER decision_is_final BEFORE UPDATE ON decision BEGIN
    SELECT RAISE(ABORT, 'the decision log cannot be changed');
END;
CREATE TRIGGER decision_is_kept BEFORE DELETE ON decision BEGIN
    SELECT RAISE(ABORT, 'the decision log cannot be changed');
END;

-- The geo-registration of an image, at most one (GEO-4). The image files are never changed.
CREATE TABLE registration (
    image_id  TEXT PRIMARY KEY REFERENCES image (id) ON DELETE CASCADE,
    state     TEXT NOT NULL CHECK (state IN ('waiting', 'running', 'done', 'failed')),
    reference TEXT NOT NULL,                         -- name of the map it was compared with
    heights   TEXT,
    options   TEXT NOT NULL,                         -- JSON
    run       TEXT,                                  -- JSON: the run that begins afterwards
    result    TEXT,                                  -- JSON: what was measured
    note      TEXT,                                  -- in plain words
    -- Everything that shows or reads the image adds this to what its files say.
    east_m    REAL NOT NULL DEFAULT 0 CHECK (abs(east_m) < 5000),
    north_m   REAL NOT NULL DEFAULT 0 CHECK (abs(north_m) < 5000),
    asked_utc TEXT NOT NULL
) STRICT;

-- What a job does by itself: looks for new images and searches them. At most one for each group.
CREATE TABLE workflow (
    group_id    TEXT PRIMARY KEY REFERENCES image_group (id) ON DELETE CASCADE,
    plan        TEXT NOT NULL,                       -- JSON: WorkflowPlan
    state       TEXT NOT NULL CHECK (state IN ('active', 'paused', 'ended')),
    looked_utc  TEXT,                                -- the last look that worked
    next_utc    TEXT NOT NULL,
    problem     TEXT,                                -- why the last look did not work
    created_utc TEXT NOT NULL
) STRICT;

-- Every image that a workflow saw, so that none is taken twice.
CREATE TABLE workflow_item (
    group_id    TEXT NOT NULL REFERENCES workflow (group_id) ON DELETE CASCADE,
    key         TEXT NOT NULL,                       -- its path, or its number in the archive
    name        TEXT NOT NULL,
    -- before: it was there when the workflow began to watch, so it is left alone.
    state       TEXT NOT NULL CHECK (state IN
                    ('before', 'arriving', 'found', 'fetching', 'ready', 'registering',
                     'searching', 'done', 'failed', 'skipped')),
    image_id    TEXT REFERENCES image (id) ON DELETE SET NULL,
    satellite   TEXT,
    time_utc    TEXT,
    cloud       REAL,
    covered     REAL,
    signature   TEXT,                                -- of a path: changes while it is copied
    earlier_key TEXT,                                -- the older radar image fetched along with it
    began       TEXT NOT NULL DEFAULT '',            -- the downloads that were begun for it alone
    tries       INTEGER NOT NULL DEFAULT 0,
    after_utc   TEXT,                                -- not tried again before this
    note        TEXT,
    seen        INTEGER NOT NULL DEFAULT 0 CHECK (seen IN (0, 1)),
    changed_utc TEXT NOT NULL,
    PRIMARY KEY (group_id, key)
) STRICT;
CREATE INDEX workflow_item_state ON workflow_item (group_id, state);
CREATE INDEX workflow_item_image ON workflow_item (image_id);

PRAGMA user_version = 5;
