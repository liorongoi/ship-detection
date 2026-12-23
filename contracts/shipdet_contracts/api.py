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


class Status(Record):
    version: str
    air_gapped: bool
    processor: str = Field(description="What detection will run on, in one sentence")
    free_disk_gb: float


class Image(Record):
    id: str
    name: str
    satellite: Satellite
    product_type: str
    time_utc: datetime
    footprint: dict[str, Any] = Field(description="GeoJSON polygon")
    state: Literal["new", "queued", "running", "paused", "needs_review", "reviewed", "failed"]
    ships: int
    to_review: int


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
    state: JobState
    position: int
    stage: str | None
    progress: float = Field(ge=0, le=1)
    seconds_used: float
    seconds_left: float | None
    ships_so_far: int
    detector: str
    error: str | None = None


class ShipChange(Record):
    """What an operator can change. Empty fields stay as they are."""

    review: Review | None = None
    lon: Longitude | None = None
    lat: Latitude | None = None
    length_m: float | None = Field(None, gt=0, le=600)
    width_m: float | None = Field(None, gt=0, le=100)
    heading_deg: float | None = Field(None, ge=0, lt=360)
    motion: Motion | None = None
    ship_type: str | None = Field(None, max_length=24)


class NewShip(Record):
    image_id: str
    lon: Longitude
    lat: Latitude
    outline: dict[str, Any] | None = None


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


class ShipPage(Record):
    """One screenful. Lists come in pages because no screen may scroll (UI-1)."""

    ships: list[Ship]
    total: int
    page: int
    pages: int


class Problem(Record):
    message: str = Field(description="What happened and what to do, in plain words (UI-6)")
    details: str | None = None
