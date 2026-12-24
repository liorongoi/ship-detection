"""The records that the browser interface and the local service exchange.

docs/openapi.json is made from these, and the interface's types from that file.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .detector import Satellite

Longitude = Annotated[float, Field(ge=-180, le=180)]
Latitude = Annotated[float, Field(ge=-90, le=90)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPED = "stopped"
    FAILED = "failed"
    DONE = "done"


class JobAction(StrEnum):
    PAUSE = "pause"
    RESUME = "resume"
    STOP = "stop"
    RETRY = "retry"


class Review(StrEnum):
    UNREVIEWED = "unreviewed"
    ACCEPTED = "accepted"
    EDITED = "edited"
    DECLINED = "declined"


class Motion(StrEnum):
    MOVING = "moving"
    STANDING = "standing"


class MotionBasis(StrEnum):
    WAKE = "wake"
    NO_WAKE = "no_wake"
    NO_SEARCH = "no_search"
    BANDS = "bands"
    AIS = "ais"
    OPERATOR = "operator"


class Coverage(Record):
    """Whether the offline packages are installed."""

    coastline: bool
    background: bool
    models: list[Satellite] = Field(description="Satellites whose detector is installed")


class Status(Record):
    version: str
    air_gapped: bool
    free_disk_gb: float
    folder: str
    packages: Coverage


class Hidden(Record):
    """What clouds hid, so that "no ships" differs from "could not see" (FLT-6)."""

    share: float = Field(description="Of what the satellite saw, from 0 to 1")
    outline: dict[str, Any] = Field(description="GeoJSON polygons")


class Image(Record):
    id: str
    name: str
    satellite: Satellite
    product_type: str
    time_utc: datetime
    footprint: dict[str, Any] = Field(description="GeoJSON polygon")
    state: Literal[
        "new", "queued", "running", "paused", "stopped", "failed", "needs_review", "reviewed"
    ]
    ships: int = Field(description="Ships that are not declined and not removed by a filter")
    to_review: int
    removed: int = Field(description="Detections that a filter removed (FLT-4)")
    in_library: bool
    views: list[str] = Field(description="Pictures ready for the map: true, nir, vv, vh")
    earlier_image_id: str | None = Field(
        None, description="Sentinel-1: the older image that a new job would use (DET-5)"
    )
    shapefile: str | None = Field(None, description="Where its shapefile is")
    hidden: Hidden | None = Field(None, description="Empty for radar, or before a run")
    cutoff: float | None = Field(None, description="Score cut-off of its last run (DET-7)")


class ImportRequest(Record):
    paths: list[str] = Field(min_length=1, max_length=1000)
    copy_to_library: bool = False


class ImportResult(Record):
    path: str
    image: Image | None = None
    already_added: bool = False
    problem: str | None = Field(None, description="Why it was refused, and what to do")


class JobRequest(Record):
    image_ids: list[str] = Field(min_length=1, max_length=1000)
    area: dict[str, Any] | None = Field(None, description="GeoJSON polygon; empty: whole image")
    earlier_image_ids: dict[str, str] = Field(
        default_factory=dict, description="Sentinel-1 image to its earlier image"
    )


class Job(Record):
    id: str
    image_id: str
    earlier_image_id: str | None
    state: JobState
    position: int
    stage: str | None
    progress: float = Field(ge=0, le=1)
    seconds_used: float
    seconds_left: float | None
    ships_so_far: int
    detector: str
    whole_image: bool
    error: str | None = None


class JobPlace(Record):
    place: int = Field(ge=0, description="New place among the waiting jobs, from 0")


class Choice(Record):
    kind: Literal["files", "folder", "orthophoto", "backup", "new_backup"]


class Orthophoto(Record):
    """A picture of the operator's own, under everything else on the map (MAP-3)."""

    id: str
    name: str
    bounds: list[float] = Field(description="West, south, east, north")


class OrthophotoRequest(Record):
    path: str


class BackupRequest(Record):
    path: str
    with_images: bool = False


class RestoreRequest(Record):
    path: str


class Now(Record):
    """What the interface shows live. Sent again after every change."""

    jobs: list[Job]
    library: int = Field(description="Goes up when images or ships changed, so fetch them again")
    making_pictures: int
    locked_shapefiles: list[str] = Field(
        description="Images whose shapefile another program holds open (OUT-6)"
    )


class Line(Record):
    """Drawn along a ship, from its stern to its bow. Gives place, length and heading."""

    stern: tuple[Longitude, Latitude]
    bow: tuple[Longitude, Latitude]


class ShipChange(Record):
    """What an operator can change. Empty fields stay as they are."""

    line: Line | None = None
    note: str | None = Field(None, max_length=1000)

    review: Review | None = None
    lon: Longitude | None = None
    lat: Latitude | None = None
    length_m: float | None = Field(None, gt=0, le=600)
    width_m: float | None = Field(None, gt=0, le=100)
    heading_deg: float | None = Field(None, ge=0, lt=360)
    motion: Motion | None = None
    ship_type: str | None = Field(None, max_length=24)


class Decisions(Record):
    """One decision for several ships (REV-4)."""

    ids: list[str] = Field(min_length=1, max_length=100_000)
    review: Review


class Cutoff(Record):
    """Detections with a lower score are left out (DET-7)."""

    cutoff: float = Field(ge=0.05, lt=1)


class FixedChange(Record):
    """Whether something that is not a ship always stands where a detection is (FLT-2)."""

    fixed: bool


class NewShip(Record):
    """A ship that the detector missed (REV-7)."""

    image_id: str
    line: Line


class Ship(Record):
    id: str
    image_id: str
    lon: float
    lat: float
    source: Literal["auto", "manual"]
    score: float | None
    confidence: float | None
    length_m: float | None
    width_m: float | None
    heading_deg: float | None
    speed_kn: float | None
    ship_type: str | None
    motion: Motion
    motion_by: MotionBasis
    review: Review
    ais_status: Literal["matched", "ambiguous", "no_match", "unreliable", "no_coverage"] | None
    mmsi: str | None
    flags: list[str]
    filter_reason: str | None
    zone: str
    note: str | None


class Problem(Record):
    message: str = Field(description="What happened and what to do, in plain words (UI-6)")
    details: str | None = None
