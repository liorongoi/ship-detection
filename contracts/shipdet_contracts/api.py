"""The records that the browser interface and the local service exchange.

docs/openapi.json is made from these, and the interface's types from that file.
"""

from __future__ import annotations

from datetime import date, datetime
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
    MODEL = "model"
    AIS = "ais"
    OPERATOR = "operator"


class Coverage(Record):
    """Whether the offline packages are installed."""

    coastline: bool
    background: bool
    models: list[Satellite] = Field(description="Satellites whose detector is installed")


ProcessorShare = Literal["all", "half", "quarter"]


# none: not installed. no_card: installed, but there is no NVIDIA card that it can use.
ChatState = Literal["none", "no_card", "ready"]


class Status(Record):
    version: str
    air_gapped: bool
    can_go_online: bool = Field(description="Whether the operator may switch the internet on")
    free_disk_gb: float
    folder: str
    processor: ProcessorShare
    graphics_card: str = Field(description="What the self-test found, or empty before it ran")
    extra_shapefiles: bool = Field(description="Whether outlines and wakes get files too")
    self_test: Literal["none", "running", "passed", "failed"]
    packages: Coverage
    chat: ChatState = Field(description="Whether questions can be asked (NVIDIA version only)")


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
    orbit_direction: Literal["ASCENDING", "DESCENDING"] | None = None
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
    ais_ships: int = Field(0, description="AIS ships that should be inside it")
    ais_missed: int = Field(0, description="Those that were not detected (AIS-9)")


class ImportRequest(Record):
    paths: list[str] = Field(min_length=1, max_length=1000)
    copy_to_library: bool = False


class ImportResult(Record):
    path: str
    image: Image | None = None
    already_added: bool = False
    problem: str | None = Field(None, description="Why it was refused, and what to do")


class Levels(Record):
    stretch: str = Field(description="For the pieces of the picture: black-white for each colour")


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
    details: str | None = Field(None, description="For whoever repairs the fault (UI-6)")


class JobPlace(Record):
    place: int = Field(ge=0, description="New place among the waiting jobs, from 0")


class Choice(Record):
    kind: Literal["files", "folder", "orthophoto", "backup", "new_backup", "area", "ais", "new_log"]


class Orthophoto(Record):
    """A picture of the operator's own, under everything else on the map (MAP-3)."""

    id: str
    name: str
    bounds: list[float] = Field(description="West, south, east, north")


class OrthophotoRequest(Record):
    path: str


class SupportRequest(Record):
    path: str


class BackupRequest(Record):
    path: str
    with_images: bool = False


class RestoreRequest(Record):
    path: str


class SearchRequest(Record):
    """Asks online catalogues for images (SRC-2)."""

    area: dict[str, Any] = Field(description="GeoJSON polygon")
    start: date
    end: date
    satellites: list[Literal["S1", "S2"]] = Field(min_length=1, max_length=2)
    most_cloud: int = Field(100, ge=0, le=100, description="Percent, for optical images")


class FoundImage(Record):
    """An image that a provider offers (SRC-6)."""

    id: str
    satellite: Satellite
    time_utc: datetime
    cloud: float | None = Field(description="Percent, for optical images")
    footprint: dict[str, Any]
    covered: float = Field(description="Share of the area that it shows, from 0 to 1")
    in_library: bool


class AreaRequest(Record):
    path: str


class LoadedArea(Record):
    area: dict[str, Any] = Field(description="GeoJSON polygon")
    parts: int = Field(description="Areas in the file")
    exact: bool = Field(description="False when it is an outline around everything in the file")


class AisColumns(Record):
    """Which column of an AIS file holds what (AIS-2). Empty: the file does not have it."""

    mmsi: str | None = None
    lon: str | None = None
    lat: str | None = None
    time: str | None = None
    speed: str | None = None
    course: str | None = None
    length: str | None = None


class AisLook(Record):
    path: str
    columns: AisColumns | None = Field(None, description="Empty: suggest them")
    day_first: bool = True


class AisFile(Record):
    """The beginning of an AIS file, for the operator to check before the import."""

    names: list[str] = Field(description="The columns in the file")
    has_places: bool = Field(description="Positions are shapes, so no columns are needed for them")
    columns: AisColumns
    first: dict[str, str] = Field(description="The first report as it is understood now")
    zone_known: bool = Field(description="The file states its time zone (AIS-3)")
    order_unsure: bool = Field(description="Dates such as 03/04/2026 can be read in two ways")


class AisImport(Record):
    path: str
    columns: AisColumns
    minutes_from_utc: int | None = Field(None, ge=-14 * 60, le=14 * 60)
    day_first: bool = True


class AisLayer(Record):
    id: str
    name: str
    ships: int
    positions: int
    first_utc: datetime | None = Field(description="Empty: shown, but never matched (AIS-4)")
    last_utc: datetime | None


class AisCandidate(Record):
    """An AIS ship that a detection could be (AIS-11)."""

    mmsi: str
    distance_m: float
    length_m: float | None
    speed_kn: float | None


class AisChoice(Record):
    """The operator's own match. Automatic: takes it back."""

    mmsi: str | None = None
    automatic: bool = False


class DownloadRequest(Record):
    ids: list[str] = Field(min_length=1, max_length=100)


class Download(Record):
    id: str
    name: str
    state: Literal["queued", "running", "failed"]
    progress: float
    megabytes: float | None = Field(description="Size of the whole product, once it is known")
    error: str | None


class Switch(Record):
    on: bool


class TrainingRequest(Record):
    folder: str = Field(description="A new folder is made inside it")


class TrainingExport(Record):
    folder: str
    ships: int
    left_out: int = Field(description="Ships whose image files are not there any more")


class ProcessorLimit(Record):
    share: ProcessorShare


class Now(Record):
    """What the interface shows live. Sent again after every change."""

    jobs: list[Job]
    library: int = Field(description="Goes up when images or ships changed, so fetch them again")
    making_pictures: int
    downloads: list[Download]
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
    ais_distance_m: float | None
    ais_by_operator: bool
    flags: list[str]
    filter_reason: str | None
    zone: str
    note: str | None


class ChatTurn(Record):
    """One question or answer that was already on the page."""

    by: Literal["operator", "assistant"]
    text: str = Field(min_length=1, max_length=4000)


class ChatQuestion(Record):
    text: str = Field(min_length=1, max_length=2000)
    before: list[ChatTurn] = Field(default_factory=list, max_length=20)
    image_id: str | None = Field(None, description="The image that is open, for “this image”")


class ChatLookup(Record):
    """Something that the assistant looked up in the app's records."""

    name: Literal[
        "overview",
        "count_ships",
        "list_ships",
        "ship_details",
        "list_images",
        "guide",
        "not_in_data",
    ]
    choices: dict[str, Any] = Field(description="What it asked for, only what it chose itself")
    found: int | None = Field(None, description="How many ships or images fit")


class ChatShip(Record):
    """A ship in an answer, to show it on the map."""

    id: str
    image_id: str


class ChatAnswer(Record):
    text: str
    basis: Literal["data", "no_data", "withheld"] = Field(
        description="no_data: nothing in the records was used. withheld: the assistant wrote "
        "numbers that are not in what it looked up, so its answer is not shown"
    )
    lookups: list[ChatLookup]
    ships: list[ChatShip]


class ChatStep(Record):
    """Sent while a question is answered, one line of JSON each. The last one ends it."""

    step: Literal["starting", "thinking", "looking", "done", "failed"]
    answer: ChatAnswer | None = None
    problem: str | None = None


class Problem(Record):
    message: str = Field(description="What happened and what to do, in plain words (UI-6)")
    details: str | None = None
