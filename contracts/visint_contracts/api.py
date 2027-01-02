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
    models: list[Satellite] = Field(description="Satellites that the algorithm in use can read")


Language = Literal["en", "he"]


class Named(Record):
    """Something that a plug-in names itself, in the operator's language."""

    name: str
    title: str


class Algorithm(Record):
    """What an installed plug-in looks for, as far as the page needs to know it."""

    name: str
    title: str
    version: str
    satellites: list[Satellite]
    where: Literal["sea", "land", "anywhere"]
    shape: Literal["box", "area"]
    classes: list[Named]
    features: list[Literal["motion", "ais", "wakes"]]
    learns: bool = Field(description="Whether it can be trained on reviewed targets")
    compares: bool = Field(description="Whether it looks at an earlier radar image too")
    kinds: list[Literal["python", "model", "command"]] = Field(
        description="How it runs. The app cannot check what python and command do"
    )


class Algorithms(Record):
    now: Algorithm | None
    ready: bool = Field(description="Whether the one in use is installed")
    installed: list[Algorithm]
    problems: list[str] = Field(description="Plug-ins that cannot be used, and why")


class AlgorithmChoice(Record):
    name: str


ProcessorShare = Literal["all", "half", "quarter"]


# none: not installed. no_card: installed, but there is no NVIDIA card that it can use.
ChatState = Literal["none", "no_card", "ready"]


Role = Literal["member", "administrator"]


class Person(Record):
    """Someone who may use a shared server."""

    id: str
    name: str
    role: Role
    created_utc: str
    seen_utc: str | None


class NewPerson(Record):
    name: str = Field(min_length=1, max_length=40)
    role: Role = "member"


class RoleChange(Record):
    role: Role


class PersonalLink(Record):
    """Opens the app under the name of a person. It is shown once and kept nowhere."""

    name: str
    address: str


class Me(Record):
    """Who uses this page of a shared server."""

    name: str
    administrator: bool = Field(description="Whether the settings for everyone may be changed")
    makes_pdf: bool = Field(description="Whether the server has a browser that writes a PDF")


class ServerEntry(Record):
    name: str
    path: str
    folder: bool
    bytes: int | None


class ServerFolder(Record):
    """What lies in a folder of a shared server, for choosing in the page."""

    path: str | None = Field(description="Empty: the list of the folders that may be used")
    parent: str | None
    entries: list[ServerEntry]
    more: int = Field(description="So many entries are left out, because there are too many")


class SaveAs(Record):
    """Asks a shared server for a place to write a file that is then fetched by the page."""

    kind: Literal["new_backup", "new_log", "new_pdf", "new_training"]


class Fetch(Record):
    """What the page wants to save on the computer of its user. One of these."""

    path: str | None = Field(None, max_length=4000, description="A file or folder written before")
    shapefile_of: str | None = Field(None, max_length=40, description="An image")
    report: str | None = Field(None, max_length=200)
    to_read: bool = Field(False, description="Only the page of the report, to be read in a tab")


class Status(Record):
    version: str
    air_gapped: bool
    can_go_online: bool = Field(description="Whether the operator may switch the internet on")
    free_disk_gb: float
    folder: str
    processor: ProcessorShare
    graphics_card: str = Field(description="What the self-test found, or empty before it ran")
    language: Language = Field(description="Of the page, its messages and the report (UI-10)")
    extra_shapefiles: bool = Field(
        description="Whether outlines, and wakes if there are any, get files too"
    )
    self_test: Literal["none", "running", "passed", "failed"]
    packages: Coverage
    algorithm: Algorithm | None = Field(description="The one in use")
    georegistration: str | None = Field(
        description="Why a workflow cannot use it now, or empty if it can"
    )
    chat: ChatState = Field(description="Whether questions can be asked (NVIDIA version only)")
    catalog_folder: str | None = Field(description="Where imported images are saved, if chosen")
    me: Me | None = Field(None, description="Only on a shared server")


class RegistrationOptions(Record):
    """How an image is put in its right place on the map (GEO-1)."""

    reference: str = Field(max_length=40, description="The map that it is compared with")
    heights: str | None = Field(
        None, max_length=40, description="Heights of the land, which move it in a radar image"
    )
    target_m: float = Field(
        30, ge=5, le=100, description="The error that is accepted, for 90 percent of the places"
    )


class Registration(Record):
    """What the last geo-registration of an image came to (GEO-4)."""

    state: Literal["waiting", "running", "done", "failed"]
    reference: str = Field(description="Name of the map")
    heights: str | None = Field(None, description="Name of the heights, if any were used")
    moved_m: float | None = Field(None, description="How far the image was moved")
    bearing_deg: float | None = Field(None, description="Where to, clockwise from north")
    before_m: float | None = Field(
        None, description="Error for 90 percent of the check places, before"
    )
    check_m: float | None = Field(None, description="The same after it was moved")
    places: int = Field(0, description="Check places, which the fit did not use")
    target_m: float
    note: str | None = Field(None, description="Why it failed, or what to know about it")
    pictures: int = Field(0, description="Places to look at, before and after")
    applied: bool = Field(False, description="Whether the image now has a corrected position")


class RegistrationRequest(Record):
    image_ids: list[str] = Field(min_length=1, max_length=1000)
    options: RegistrationOptions
    run: JobRequest | None = Field(
        None, description="A run that begins for each image when it has its place"
    )


SourcePurpose = Literal["map", "heights"]
SourceKind = Literal["wms", "wmts", "xyz", "arcgis", "wcs", "online", "file", "folder"]


class Source(Record):
    """A map service or heights that the operator can choose (GEO-2)."""

    id: str
    purpose: SourcePurpose
    kind: SourceKind
    name: str
    place: str = Field(description="Its server, file or folder, without any password")
    layer: str = ""
    local: bool = Field(description="On this computer or the own network, so it works offline")
    built_in: bool = False
    problem: str | None = Field(None, description="Why it cannot be used now")
    credit: str = ""
    deepest: int | None = Field(
        None, description="Last level of its tiles. Empty if it cannot lie under the images"
    )


class SourceLook(Record):
    """Asks a service what it offers."""

    purpose: SourcePurpose
    address: str = Field(min_length=4, max_length=1000)
    user: str = Field("", max_length=200)
    password: str = Field("", max_length=500)


class SourceLayer(Record):
    name: str
    title: str


class SourceOffer(Record):
    kind: SourceKind
    title: str
    local: bool
    layers: list[SourceLayer]


class SourceAdd(SourceLook):
    layer: str = Field("", max_length=500)
    name: str = Field(min_length=1, max_length=80)


class SourceFolder(Record):
    path: str


class SourceCheck(Record):
    """Whether a source answers, with a small picture of a map."""

    seconds: float
    picture: str | None = Field(None, description="A data address of a PNG or JPEG")
    about: str


class Hidden(Record):
    """What clouds hid, so that "no targets" differs from "could not see" (FLT-6)."""

    share: float = Field(description="Of what the satellite saw, from 0 to 1")
    outline: dict[str, Any] = Field(description="GeoJSON polygons")


class Group(Record):
    """What the operator calls a job: images whose runs belong together."""

    id: str
    name: str


class GroupChoice(Record):
    """Where images go. With neither an id nor a name, they are in no group."""

    id: str | None = None
    name: str | None = Field(None, max_length=80, description="Makes a new group")


class GroupMove(Record):
    image_ids: list[str] = Field(min_length=1, max_length=1000)
    group: GroupChoice


class GroupName(Record):
    name: str = Field(max_length=80)


class Image(Record):
    id: str
    group_id: str | None = Field(None, description="The operator's job that it belongs to")
    name: str
    satellite: Satellite
    product_type: str
    time_utc: datetime
    footprint: dict[str, Any] = Field(description="GeoJSON polygon")
    orbit_direction: Literal["ASCENDING", "DESCENDING"] | None = None
    state: Literal[
        "new", "queued", "running", "paused", "stopped", "failed", "needs_review", "reviewed"
    ]
    targets: int = Field(description="Targets that are not declined and not removed by a filter")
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
    registration: Registration | None = Field(None, description="Its last geo-registration")
    ais_targets: int = Field(0, description="AIS targets that should be inside it")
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
    group: GroupChoice | None = Field(None, description="Empty: each image stays where it is")


class Job(Record):
    """One run on one image. The operator's word job stands for a `Group`."""

    id: str
    image_id: str
    earlier_image_id: str | None
    state: JobState
    position: int
    stage: str | None
    progress: float = Field(ge=0, le=1)
    seconds_used: float
    seconds_left: float | None
    targets_so_far: int
    detector: str
    whole_image: bool
    error: str | None = None
    details: str | None = Field(None, description="For whoever repairs the fault (UI-6)")


class JobPlace(Record):
    place: int = Field(ge=0, description="New place among the waiting jobs, from 0")


class Choice(Record):
    kind: Literal[
        "files",
        "folder",
        "heights",
        "orthophoto",
        "backup",
        "new_backup",
        "area",
        "ais",
        "new_log",
        "new_pdf",
    ]


class Orthophoto(Record):
    """A picture of the operator's own, under everything else on the map (MAP-3)."""

    id: str
    name: str
    bounds: list[float] = Field(description="West, south, east, north")


class OrthophotoRequest(Record):
    path: str


class SupportRequest(Record):
    path: str


class PdfRequest(Record):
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


class CatalogImage(FoundImage):
    """A satellite image that lies in a folder of the catalog."""

    name: str
    added_utc: datetime = Field(description="When the catalog first saw it")


class CatalogFolder(Record):
    id: str
    path: str
    home: bool = Field(description="Whether imported images are saved here")
    images: int = Field(description="Satellite images that the app can read")
    others: int = Field(description="Movies and other pictures, which are only listed")
    unusable: int = Field(description="What looks like an image and cannot be read")
    looking: bool
    done: int = Field(description="Of the new files that are being read now")
    total: int
    looked_utc: datetime | None = Field(description="The last look that worked")
    problem: str | None = Field(description="Why the last look did not work")


class CatalogFolderRequest(Record):
    path: str = Field(min_length=1, max_length=1000)
    home: bool = False


class CatalogSearch(Record):
    show: Literal["images", "others", "unusable"] = "images"
    words: str = Field("", max_length=200, description="Parts of the name or the folder")
    satellites: list[Satellite] = Field(default=[], description="Empty: all")
    start: date | None = None
    end: date | None = None
    area: dict[str, Any] | None = Field(None, description="GeoJSON polygon; empty: anywhere")
    most_cloud: int = Field(100, ge=0, le=100, description="Percent, for optical images")


class CatalogEntry(Record):
    """One line of the catalog, also for a movie or a file that cannot be read."""

    id: str
    path: str
    name: str
    kind: Literal["product", "picture", "movie"]
    satellite: Satellite | None
    time_utc: datetime | None
    cloud: float | None
    footprint: dict[str, Any] | None
    covered: float | None = Field(description="Share of the searched area that it shows")
    megabytes: float
    problem: str | None
    in_library: bool


class CatalogFound(Record):
    total: int = Field(description="All that fit, also if the list is cut")
    entries: list[CatalogEntry] = Field(description="The newest first")


class CatalogImport(Record):
    ids: list[str] = Field(min_length=1, max_length=1000)


# folder: what is added to a folder. monitor: what an archive gets from now on. history: what an
# archive holds already. hybrid: first history, then monitor.
WorkflowMode = Literal["folder", "monitor", "history", "hybrid"]


class WorkflowPlan(Record):
    """What a job does by itself: where images come from, which ones, and what follows."""

    mode: WorkflowMode
    source: Literal["online", "catalog", "folder"] = Field(
        description="An online archive, the catalog of the operator's own images, or a folder on "
        "this computer or its network"
    )
    folder: str | None = Field(None, max_length=1000)
    existing: bool = Field(False, description="Folder mode: also what is there at the start")
    area: dict[str, Any] | None = Field(None, description="GeoJSON polygon; empty: anywhere")
    inside_only: bool = Field(True, description="Search for targets only inside the area")
    radar: bool = True
    optical: bool = True
    most_cloud: int = Field(40, ge=0, le=100, description="Percent, for optical images")
    least_cover: int = Field(1, ge=1, le=100, description="Percent of the area; 100: all of it")
    start: datetime | None = Field(None, description="Of the images, for history and hybrid")
    until: datetime | None = Field(None, description="Empty: without an end")
    minutes: int = Field(60, ge=1, le=43_200, description="Between two looks for new images")
    georegister: bool = False
    georegister_options: dict[str, Any] | None = None
    notify: Literal["screen", "alert"] = Field(
        "alert", description="screen: the results open by themselves. alert: a message pops up"
    )
    copy_to_library: bool = False


class WorkflowRequest(Record):
    group: GroupChoice = Field(description="A new job, or one that has no workflow yet")
    plan: WorkflowPlan


class WorkflowAction(StrEnum):
    PAUSE = "pause"
    RESUME = "resume"
    CHECK = "check"
    SEEN = "seen"


class WorkflowCounts(Record):
    waiting: int = Field(description="Found, and not finished yet")
    done: int
    failed: int
    skipped: int = Field(description="Did not fit what was asked for")
    targets: int
    unseen: int = Field(description="Finished or failed since the operator looked")
    unseen_targets: int


class Workflow(Record):
    """The workflow of a job. It has the id and the name of its group."""

    id: str
    name: str
    plan: WorkflowPlan
    state: Literal["active", "paused", "ended"]
    looking: bool = Field(description="Whether it looks for new images at this moment")
    looked_utc: datetime | None = Field(description="The last look that worked")
    next_utc: datetime | None
    problem: str | None = Field(description="Why the last look did not work")
    counts: WorkflowCounts


class WorkflowItem(Record):
    """One image that a workflow found."""

    key: str
    name: str
    state: Literal[
        "arriving", "found", "fetching", "ready", "registering", "searching", "done", "failed",
        "skipped",
    ]  # fmt: skip
    image_id: str | None
    satellite: Satellite | None
    time_utc: datetime | None
    cloud: float | None
    covered: float | None = Field(description="Share of the area that it shows, from 0 to 1")
    targets: int
    note: str | None
    seen: bool = Field(description="The operator looked since it finished or failed")
    changed_utc: datetime


class WorkflowPreview(Record):
    images: int
    first_utc: datetime | None
    last_utc: datetime | None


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
    targets: int
    positions: int
    first_utc: datetime | None = Field(description="Empty: shown, but never matched (AIS-4)")
    last_utc: datetime | None


class AisCandidate(Record):
    """An AIS target that a detection could be (AIS-11)."""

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
    targets: int
    left_out: int = Field(description="Targets whose image files are not there any more")


class CheckedTargets(Record):
    """How a detector did on images that were kept apart, at its cut-off."""

    found: int
    false: int


class OwnVersion(Record):
    """A detector that learned from the operator's own reviewed targets (DET-9)."""

    id: str
    number: int
    made_utc: datetime
    targets: int = Field(description="Targets that it learned from")
    others: int = Field(description="Declined detections that it learned from")
    lost_images: int = Field(description="Reviewed images that could not be read")
    cutoff: float = Field(description="Its own score cut-off, with which it finds as many targets")
    checked: int = Field(description="Reviewed targets that were kept apart for the comparison")
    before: CheckedTargets = Field(description="The published detector on those")
    after: CheckedTargets = Field(description="This version on those")
    in_use: bool


class OwnDetector(Record):
    satellite: Satellite = Field(description="L8 stands for both Landsat satellites")
    targets: int
    others: int
    images: int
    missing: str | None = Field(description="Why a training cannot begin yet")
    versions: list[OwnVersion]


class OwnTraining(Record):
    detectors: list[OwnDetector]
    problem: str | None = Field(description="Why the last training failed")


class TrainingProgress(Record):
    satellite: Satellite
    stage: str
    progress: float | None = None


class TrainRequest(Record):
    satellite: Satellite


class VersionChoice(Record):
    satellite: Satellite
    id: str | None = Field(description="Nothing goes back to the published detector")


class ProcessorLimit(Record):
    share: ProcessorShare


class LanguageChoice(Record):
    language: Language


class Now(Record):
    """What the interface shows live. Sent again after every change."""

    jobs: list[Job]
    library: int = Field(description="Goes up when images or targets changed, so fetch them again")
    catalog: int = Field(description="Goes up when the catalog changed, so fetch it again")
    registering: str | None = Field(None, description="What is being done to the image in work")
    making_pictures: int
    downloads: list[Download]
    training: TrainingProgress | None = None
    locked_shapefiles: list[str] = Field(
        description="Images whose shapefile another program holds open (OUT-6)"
    )


# The corners of an area, drawn one by one. The last one need not repeat the first.
Ring = Annotated[list[tuple[Longitude, Latitude]], Field(min_length=3, max_length=1000)]


class Line(Record):
    """Drawn along a target, from its start to its end. Gives place, length and heading."""

    start: tuple[Longitude, Latitude]
    end: tuple[Longitude, Latitude]


class TargetChange(Record):
    """What an operator can change. Empty fields stay as they are."""

    line: Line | None = None
    outline: Ring | None = None
    note: str | None = Field(None, max_length=1000)

    review: Review | None = None
    lon: Longitude | None = None
    lat: Latitude | None = None
    length_m: float | None = Field(None, gt=0, le=100_000)
    width_m: float | None = Field(None, gt=0, le=100_000)
    heading_deg: float | None = Field(None, ge=0, lt=360)
    motion: Motion | None = None
    target_type: str | None = Field(None, max_length=24)


class Decisions(Record):
    """One decision for several targets (REV-4)."""

    ids: list[str] = Field(min_length=1, max_length=100_000)
    review: Review


class Cutoff(Record):
    """Detections with a lower score are left out (DET-7)."""

    cutoff: float = Field(ge=0.05, lt=1)


class Motions(Record):
    """Whether several targets move, as the operator sees it."""

    ids: list[str] = Field(min_length=1, max_length=100_000)
    motion: Motion


class MotionBefore(Record):
    """What `Motions` replaced in one target, to take it back."""

    id: str
    motion: Motion
    motion_by: MotionBasis
    speed_kn: float | None = Field(ge=0)
    review: Review


class FixedChange(Record):
    """Whether something that is not a target always stands where a detection is (FLT-2)."""

    fixed: bool


class NewTarget(Record):
    """A target that the detector missed (REV-7)."""

    image_id: str
    line: Line | None = None
    outline: Ring | None = Field(None, description="In place of the line, for areas")
    target_type: str | None = Field(None, max_length=24)


class Target(Record):
    id: str
    image_id: str
    lon: float
    lat: float
    source: Literal["auto", "manual"]
    score: float | None
    confidence: float | None
    length_m: float | None
    width_m: float | None
    area_m2: float | None
    heading_deg: float | None
    speed_kn: float | None
    target_type: str | None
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
    decided_by: str | None = Field(None, description="Who reviewed it, on a shared server")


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
        "count_targets",
        "list_targets",
        "target_details",
        "list_images",
        "area_insights",
        "guide",
        "calculate",
        "not_in_data",
    ]
    choices: dict[str, Any] = Field(description="What it asked for, only what it chose itself")
    found: int | None = Field(None, description="How many targets or images fit")


class ChatTarget(Record):
    """A target in an answer, to show it on the map."""

    id: str
    image_id: str


class ChatTable(Record):
    """Numbers behind an answer, straight from the app's records."""

    title: str
    columns: list[str] = Field(description="The first one names the rows")
    rows: list[list[int | float | str | None]] = Field(description="Nothing: not known")
    chart: list[int] = Field(
        description="Columns to draw, on top of each other if there are several. None: only a table"
    )
    note: str = ""


class ChatAnswer(Record):
    text: str
    basis: Literal["data", "no_data", "question", "withheld"] = Field(
        description="no_data: nothing in the records was used. question: the assistant asks the "
        "operator what was meant. withheld: its answer failed a check, so it is not shown"
    )
    options: list[str] = Field(
        default_factory=list, description="Answers to choose from, if it asks something"
    )
    lookups: list[ChatLookup]
    targets: list[ChatTarget]
    tables: list[ChatTable] = Field(
        default_factory=list, description="What it compared. The first one matters most"
    )


class ChatStep(Record):
    """Sent while a question is answered, one line of JSON each. The last one ends it."""

    step: Literal["starting", "thinking", "looking", "checking", "done", "failed"]
    answer: ChatAnswer | None = None
    problem: str | None = None


class InsightsRequest(Record):
    image_ids: list[str] = Field(min_length=1, max_length=1000)
    area: dict[str, Any] | None = Field(
        None, description="GeoJSON polygon, besides the area of each job; empty: no other limit"
    )


class AreaImages(Record):
    """Searched images that show the same place."""

    within: Literal["all", "group", "none"] = Field(
        "all", description="Of all images, of one group, or of those in no group"
    )
    group_id: str | None = None
    image_ids: list[str]
    to_review: dict[str, int] = Field(description="Images with targets that wait for a decision")
    radar: int
    optical: int


class InsightsImage(Record):
    """What one image adds."""

    id: str
    time_utc: datetime
    clock: str = Field(description="Time of day by the sun at this place")
    satellite: Satellite
    seen_km2: float = Field(description="Ground that it shows inside the area")
    seen_share: float = Field(description="Of all ground in the area, from 0 to 1")
    targets: int
    moving: int
    standing: int
    density: float | None = Field(description="Targets on `per_km2`; empty if it shows too little")


class AccuracyPair(Record):
    """How far the second image shows the coast from where the first one shows it."""

    first: str
    second: str
    kind: Literal["optical-optical", "radar-radar", "optical-radar"]
    east_m: float | None = Field(description="Empty: it could not be measured")
    north_m: float | None
    doubt_m: float | None = Field(description="95 % of repeated measurements are this near")
    squares: int = Field(description="Pieces of coast that were compared, of 2.6 km each")
    good: bool = Field(description="Clear enough to be believed")


class Accuracy(Record):
    pairs: list[AccuracyPair]
    typical_m: dict[str, float] = Field(description="Median distance for each kind of pair")
    corrected: dict[str, tuple[float, float]] = Field(
        description="Radar image to the metres east and north that its targets were moved"
    )
    not_measured: list[str] = Field(description="Radar images that stay where they are")
    disagreement_m: float | None = Field(
        description="How much two optical images differ about the same radar image, at most"
    )


class Finding(Record):
    topic: Literal["area", "crowding", "traffic", "standing", "spacing", "time", "targets"]
    text: str
    based_on: str = Field(description="The data behind it, in words")
    strength: Literal["clear", "possible"]


class SelfCheck(Record):
    """A number that was worked out twice, in two ways."""

    what: str
    first: str
    second: str
    passed: bool


class Bar(Record):
    name: str
    value: float


class Gaps(Record):
    """Distances from target to target at the same moment, in metres."""

    count: int
    smallest: float
    low: float = Field(description="A tenth are nearer than this")
    middle: float
    high: float = Field(description="A tenth are farther than this")
    bars: list[Bar]


class InsightsLane(Record):
    name: str
    strength: Literal["clear", "possible"]
    course_deg: float
    towards: str = Field(description="Such as north-west")
    length_km: float
    width_km: float = Field(description="Holds 80 % of its targets")
    targets: int
    images: int = Field(description="Images with a target in it")
    images_seen: int = Field(description="Images that show most of it")
    speed_kn: float | None = Field(description="Median; empty if fewer than 5 speeds are known")
    speeds_known: int
    length_m: float | None = Field(description="Median length of its targets")
    a_day: float | None = Field(description="Targets that pass in a day, an estimate")
    a_day_low: float | None
    a_day_high: float | None
    gap_km: float | None = Field(description="Median distance from a target to the one ahead")
    gaps: int
    line: list[tuple[float, float]]


class InsightsPlace(Record):
    """Where targets lie still together."""

    name: str
    lon: float
    lat: float
    near_shore: bool = Field(description="Most lie less than 1 km from shore")
    targets: int = Field(description="Counted again in each image")
    images: int
    images_seen: int
    at_once: float = Field(description="Mean number in an image that shows it")
    least: int
    most: int
    length_m: float | None
    gap_m: float | None = Field(description="Median distance to the next standing target")


class OddTarget(Record):
    target_id: str
    image_id: str
    lon: float
    lat: float
    why: Literal["against_lane", "alone", "side_by_side", "same_spot"]
    about: str


class InsightsGrid(Record):
    """Values on the map's grid, row by row from the north-west. Empty: outside, or not seen."""

    west: float
    south: float
    east: float
    north: float
    columns: int
    rows: int
    cell_m: float
    all: list[float | None] = Field(description="Targets on `per_km2` at any moment")
    moving: list[float | None]
    standing: list[float | None]
    occupied: list[float | None] = Field(
        description="Share of images with a target within `near_m`"
    )
    seen: list[float | None] = Field(description="Images that show this place without clouds")


class Insights(Record):
    """What the reviewed targets tell about an area."""

    basis: Literal["both", "repeat", "single"] = Field(
        description="Where it looks: seen by radar and optical images, by two images, or by one"
    )
    motion: bool = Field(description="Whether targets can move; if not, all count as standing")
    limited: bool = Field(description="Whether a drawn area limits it")
    coast_known: bool = Field(description="If not, land and water could not be told apart")
    left_out: list[str] = Field(description="Images with targets that still wait for a review")
    first_utc: datetime
    last_utc: datetime
    days: int = Field(description="Different days with an image")
    per_km2: int = Field(
        description="The ground that densities are for: 1 in a small area, else 1000"
    )
    near_m: float = Field(description="How near a target must be to make a place occupied")
    area_km2: float
    images: list[InsightsImage]
    targets: int
    moving: int
    standing: int
    not_corrected: int = Field(
        description="Moving radar targets whose shift is not known, for want of a speed or heading"
    )
    findings: list[Finding]
    withheld: list[str] = Field(description="Topics left out because a check failed")
    checks: list[SelfCheck]
    accuracy: Accuracy
    lanes: list[InsightsLane]
    places: list[InsightsPlace]
    moving_gaps: Gaps | None
    standing_gaps: Gaps | None
    courses: list[Bar] = Field(description="Moving targets for each of 16 directions, from north")
    speeds: list[Bar]
    lengths: list[Bar]
    types: list[Bar]
    ais: list[Bar]
    odd: list[OddTarget]
    grid: InsightsGrid
    shapes: dict[str, Any] = Field(description="GeoJSON: area, lanes, places, targets and gaps")


class Report(Record):
    folder: str
    files: list[str]


class Problem(Record):
    message: str = Field(description="What happened and what to do, in plain words (UI-6)")
    details: str | None = None
