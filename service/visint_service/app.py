"""The web API that the interface talks to, and the interface's own files."""

from __future__ import annotations

import asyncio
import contextvars
import html
import json
import logging
import shutil
import threading
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import BackgroundTasks, Body, Depends, FastAPI, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from visint_contracts.api import (
    AisCandidate,
    AisChoice,
    AisFile,
    AisImport,
    AisLayer,
    AisLook,
    Algorithm,
    AlgorithmChoice,
    Algorithms,
    AreaImages,
    AreaRequest,
    BackupRequest,
    CatalogFolder,
    CatalogFolderRequest,
    CatalogFound,
    CatalogImport,
    CatalogSearch,
    ChatQuestion,
    ChatStep,
    Choice,
    Coverage,
    Cutoff,
    Decisions,
    DownloadRequest,
    FixedChange,
    FoundImage,
    Group,
    GroupMove,
    GroupName,
    Image,
    ImportRequest,
    ImportResult,
    Insights,
    InsightsRequest,
    Job,
    JobAction,
    JobPlace,
    JobRequest,
    LanguageChoice,
    Levels,
    LoadedArea,
    MotionBefore,
    Motions,
    Named,
    NewTarget,
    Now,
    Orthophoto,
    OrthophotoRequest,
    OwnTraining,
    PdfRequest,
    Problem,
    ProcessorLimit,
    RegistrationRequest,
    Report,
    RestoreRequest,
    SearchRequest,
    Source,
    SourceAdd,
    SourceCheck,
    SourceFolder,
    SourceLook,
    SourceOffer,
    Status,
    SupportRequest,
    Switch,
    Target,
    TargetChange,
    TrainingExport,
    TrainingRequest,
    TrainRequest,
    VersionChoice,
    Workflow,
    WorkflowAction,
    WorkflowItem,
    WorkflowPlan,
    WorkflowPreview,
    WorkflowRequest,
)
from visint_contracts.plugin import Plugin

from . import areas, backup, language, online_maps, search, tiles, training
from .ais import Ais
from .catalog import Catalog
from .chat import WITHHELD, Assistant, Stopped
from .checkup import Checkup
from .choose import choose
from .downloads import Downloads
from .facts import Facts
from .groups import Groups, With
from .insights import InsightsMaker
from .internet import Internet
from .jobs import JobManager, JobProblem
from .library import Library
from .map_sources import Sources
from .matcher import Matcher
from .moves import move_of
from .orthophotos import Orthophotos
from .places import load_fixed_objects
from .plugins import Plugins
from .processes import WORKER
from .registration import Registrations
from .security import HEADER, LANGUAGE, LocalOnly, PeopleOnly
from .shapefiles import ShapefileWriter
from .shared import Shared, add_routes, may, me
from .store import Store
from .targets import Targets
from .trainer import Trainer
from .workflows import Workflows

VIEWS = ("true", "nir", "vv", "vh")
BACKGROUND = "background.json"
log = logging.getLogger("visint")
LARGEST_UPLOAD = 20 * 10**9


class Service:
    """Everything that runs for one library folder."""

    def __init__(
        self,
        folder: Path,
        plugins: Path,
        area: Path,
        worker: Sequence[str] = WORKER,
        pictures: bool = True,
        may_go_online: bool = True,
        chat: Path | None = None,
        chat_on_processor: bool = False,
        algorithm: str | None = None,
        catalog: Path | None = None,
        map_servers: Sequence[str] | None = None,
    ) -> None:
        """`catalog` is the folder of the catalog, which all libraries share."""
        folder.mkdir(parents=True, exist_ok=True)
        self.folder, self.area = folder, area
        # What holds everything of the app: the libraries and the catalog, or only this library.
        self.root = catalog.parent if catalog else folder
        self.language = language.Choice(folder)
        self.change = 0
        self.library_change = self.catalog_change = 0
        self._seen: tuple = ()
        backup.finish(folder)
        self.store = store = Store(folder / "project.db")
        self.plugins = Plugins(store, plugins, algorithm)
        with store.transaction() as db:
            load_fixed_objects(db, area / "fixed_objects.json")
        self.matcher = Matcher(store, area, self.library_changed)
        self.shapefiles = ShapefileWriter(
            store,
            folder / "output",
            self.library_changed,
            self.matcher.match_due,
            plugin=lambda: self.plugins.now,
        )
        self.ais = Ais(store, folder, self.library_changed)
        self.catalog = Catalog(catalog or folder / "catalog", self.catalog_changed, worker)
        self.library = Library(
            store, folder, self.plugins, self.catalog, self.library_changed, worker, pictures
        )
        self.jobs = JobManager(
            store, folder / "jobs", self.plugins, area, self.shapefiles, self.changed, worker
        )
        self.groups = Groups(store, self.library, self.jobs, self.library_changed)
        self.trainer = Trainer(
            store,
            folder / "trained",
            self.plugins,
            self.jobs,
            self.changed,
            self.library_changed,
            worker,
        )
        self.orthophotos = Orthophotos(folder / "orthophotos", self.library_changed, worker)
        self.internet = Internet(folder, not may_go_online, map_servers)
        self.sources = Sources(folder, self.internet, self.orthophotos, self.library_changed)
        self.registrations = Registrations(
            store,
            folder / "registration",
            area,
            self.sources,
            self.jobs,
            self.shapefiles,
            self.changed,
            self.library_changed,
            worker,
        )
        self.downloads = Downloads(folder / "downloads", self.internet, self.library, self.changed)
        self.workflows = Workflows(
            store,
            self.library,
            self.jobs,
            self.groups,
            self.downloads,
            self.internet,
            self.plugins,
            self.library_changed,
            worker,
        )
        self.workflows.geo = self.registrations
        self.checkup = Checkup(store, folder, plugins, self.library_changed, worker)
        self.targets = Targets(store, self.shapefiles, self.library_changed)
        self.insights = InsightsMaker(store, folder / "insights", area, worker, self.plugins)
        guide = Path(__file__).parent / "interface" / "guide" / "index.html"
        self.chat = Assistant(
            chat,
            folder,
            Facts(store, self.library.images, guide, self.insights),
            self.library_changed,
            chat_on_processor,
        )

    def try_out(self, folder: Path) -> None:
        """Reads a library that is about to be restored in every way that the page will."""
        try:
            self._try_out(folder)
        finally:
            language.teach(self.plugins.now)

    def _try_out(self, folder: Path) -> None:
        other = Service(
            folder,
            self.plugins.folder,
            self.area,
            self.library.worker,
            pictures=False,
            may_go_online=False,
            catalog=self.catalog.store.path.parent,
        )
        other.library.check_all()
        other.jobs.jobs()
        other.groups.all()
        for one in other.workflows.all():
            other.workflows.items(one.id)
        other.orthophotos.all()
        other.ais.layers()
        other.ais.on_map()
        other.targets.wakes()
        other.targets.on_map(None)
        other.targets.check_all()

    @property
    def busy(self) -> bool:
        """Whether images or a training are under way. Downloads and map pictures go on later."""
        return bool(
            self.trainer.progress
            or self.registrations.stage
            or any(job.state in ("running", "queued") for job in self.jobs.jobs())
        )

    def changed(self) -> None:
        self.change += 1

    def library_changed(self) -> None:
        self.library_change += 1
        self.change += 1

    def catalog_changed(self) -> None:
        self.catalog_change += 1
        self.change += 1

    def start(self) -> None:
        self.shapefiles.start()
        self.catalog.start()
        self.library.start()
        self.jobs.start()
        self.downloads.start()
        self.registrations.begin()
        self.workflows.start()
        self.checkup.start()
        self.chat.start()

    def close(self) -> None:
        self.chat.close()
        self.checkup.close()
        self.workflows.close()
        self.downloads.close()
        self.registrations.close()
        self.trainer.close()
        self.jobs.close()
        self.library.close()
        self.catalog.close()
        self.shapefiles.close()

    def now(self) -> Now:
        jobs, told = self.jobs.jobs(), self.language.told
        locked = sorted(self.shapefiles.locked.values())
        # A job that begins or ends also changes its image and targets.
        seen = (tuple((job.id, job.state) for job in jobs), tuple(locked))
        if seen != self._seen:
            self._seen = seen
            self.library_change += 1
        return Now(
            jobs=[
                job.model_copy(update={"error": told(job.error)}) if job.error else job
                for job in jobs
            ],
            library=self.library_change,
            catalog=self.catalog_change,
            registering=(stage := self.registrations.stage) and told(stage),
            making_pictures=self.library.pictures_left,
            downloads=[
                one.model_copy(update={"error": told(one.error)}) if one.error else one
                for one in self.downloads.all()
            ],
            training=self.trainer.progress,
            locked_shapefiles=locked,
        )

    def move(self, image_id: str) -> tiles.Move:
        with self.store.transaction() as db:
            return move_of(db, image_id)

    def coverage(self) -> Coverage:
        now, ready = self.plugins.now, self.plugins.ready
        return Coverage(
            coastline=(self.area / "land" / "blocks.json").is_file(),
            background=(self.area / BACKGROUND).is_file(),
            models=[s for d in now.detectors for s in d.satellites] if ready else [],
        )

    def algorithm(self, plugin: Plugin | None) -> Algorithm | None:
        """The plug-in with its words in the operator's language."""
        if plugin is None:
            return None
        language = self.language.now
        return Algorithm(
            name=plugin.name,
            title=getattr(plugin.title, language),
            version=plugin.version,
            satellites=[s for d in plugin.detectors for s in d.satellites],
            where=plugin.where,
            shape=plugin.shape,
            classes=[Named(name=n, title=getattr(w, language)) for n, w in plugin.classes.items()],
            features=list(plugin.features),
            learns=any(d.learns for d in plugin.detectors),
            compares=any(d.earlier_image for d in plugin.detectors),
            kinds=sorted({d.run.kind for d in plugin.detectors}),
        )


def _picture(
    path: Path | None,
    z: int,
    x: int,
    y: int,
    stretch: str | None = None,
    move: tiles.Move = tiles.STILL,
) -> Response:
    content = tiles.piece(path, z, x, y, stretch, move) if path and path.is_file() else None
    # An empty answer is normal: the picture does not reach this piece of the map.
    if content is None:
        return Response(status_code=204)
    return Response(
        content, media_type="image/webp", headers={"cache-control": "private, max-age=86400"}
    )


def create_app(
    service: Service,
    secret: str,
    port: int,
    interface: Path | None = None,
    change: Callable[[str], Awaitable[None]] | None = None,
    shared: Shared | None = None,
) -> FastAPI:
    """`shared` makes it a server for several people, and `secret` and `port` then mean nothing."""

    @asynccontextmanager
    async def life(_: FastAPI) -> AsyncIterator[None]:
        service.start()
        yield
        await asyncio.to_thread(service.close)

    # No interactive documentation: that page loads files from the internet.
    app = FastAPI(
        title="Navalytics Plus",
        version="1",
        docs_url=None,
        redoc_url=None,
        openapi_url=None if shared else "/openapi.json",
        lifespan=life,
        dependencies=[Depends(may(shared))],
    )
    problems: dict[int | str, dict] = {n: {"model": Problem} for n in (403, 404, 409, 500)}
    library, jobs, targets = service.library, service.jobs, service.targets
    told = service.language.told
    # A path of a request. On a server it must be in a folder that its people may use.
    given: Callable[[str], Path] = shared.exchange.given if shared else Path
    on_server: Callable[[str], Path] = shared.exchange.on_server if shared else Path
    fresh: Callable[[str], Path] = shared.exchange.fresh if shared else Path

    def allowed(plan: WorkflowPlan) -> WorkflowPlan:
        if plan.folder:
            on_server(plan.folder)
        return plan

    async def receive(request: Request, path: Path) -> None:
        """Writes what a request holds into a file."""
        size = checked = 0
        with path.open("wb") as file:
            async for part in request.stream():
                size += len(part)
                if size > LARGEST_UPLOAD:
                    raise JobProblem("This file is too large to be a satellite product.")
                if shared and size - checked > 64 * 10**6:
                    checked = size
                    shared.exchange.check_room()
                await asyncio.to_thread(file.write, part)

    @app.exception_handler(Exception)
    async def failed(request: Request, error: Exception) -> JSONResponse:
        log.error("%s %s", request.method, request.url.path, exc_info=error)
        problem = Problem(
            message=told("Something went wrong. Try again, and send the log if it happens twice."),
            details=type(error).__name__,
        )
        return JSONResponse(problem.model_dump(), status_code=500)

    @app.exception_handler(JobProblem)
    async def refused(_: Request, error: JobProblem) -> JSONResponse:
        return JSONResponse(Problem(message=told(str(error))).model_dump(), status_code=409)

    def in_words(results: list[ImportResult]) -> list[ImportResult]:
        return [
            one.model_copy(update={"problem": told(one.problem)}) if one.problem else one
            for one in results
        ]

    @app.get("/api/status", responses=problems)
    def status() -> Status:
        return Status(
            version=version("navalytics-plus"),
            air_gapped=not service.internet.on,
            can_go_online=not service.internet.locked,
            free_disk_gb=round(shutil.disk_usage(service.folder).free / 1e9, 1),
            folder=str(service.folder),
            language=service.language.now,
            extra_shapefiles=service.shapefiles.extra,
            self_test=service.checkup.state,
            graphics_card=told(service.checkup.card),
            processor=service.jobs.processor,
            packages=service.coverage(),
            algorithm=service.algorithm(service.plugins.now),
            georegistration=(why := service.workflows.geo_problem()) and told(why),
            chat=service.chat.state,
            catalog_folder=service.catalog.home,
            me=me(),
        )

    @app.get("/api/now", responses=problems)
    def now() -> Now:
        return service.now()

    @app.get("/api/events", response_class=StreamingResponse, responses=problems)
    async def events(request: Request) -> StreamingResponse:
        """Sends `Now` again after every change, for as long as the page is open."""
        key = request.headers.get(HEADER, "")

        def welcome() -> bool:
            """A page that is open must close too when its link is taken away."""
            return shared is None or shared.people.enter(key) is not None

        async def stream() -> AsyncIterator[str]:
            last, quiet, checked = -1, 0, time.monotonic()
            service.workflows.page_opened()
            try:
                while not await request.is_disconnected() and not app.state.ending:
                    if time.monotonic() - checked >= 5:
                        checked = time.monotonic()
                        if not await asyncio.to_thread(welcome):
                            return
                    if service.change != last:
                        last, quiet = service.change, 0
                        content = await asyncio.to_thread(service.now)
                        yield f"data: {content.model_dump_json()}\n\n"
                    elif quiet >= 30:
                        quiet = 0
                        yield ": still here\n\n"
                    quiet += 1
                    await asyncio.sleep(0.5)
            finally:
                service.workflows.page_closed()

        return StreamingResponse(
            stream(), media_type="text/event-stream", headers={"cache-control": "no-store"}
        )

    app.state.ending = False
    app.state.close = lambda: None  # set by whoever runs the server

    @app.post("/api/close", status_code=204, responses=problems)
    def close(after: BackgroundTasks) -> None:
        """Ends the app. A running job is paused first and keeps its progress."""
        after.add_task(app.state.close)

    @app.post("/api/backup", status_code=204, responses=problems)
    def make_backup(request: BackupRequest) -> None:
        backup.make(service.store, service.folder, fresh(request.path), request.with_images)

    @app.post("/api/restore", status_code=204, responses=problems)
    def restore(request: RestoreRequest) -> None:
        """Gets a backup ready. It takes the place of this library at the next start."""
        backup.prepare(
            service.folder,
            given(request.path),
            service.plugins.now,
            service.library.worker,
            service.try_out,
            shared.exchange.offers if shared else lambda _: True,
        )

    @app.post("/api/training", responses=problems)
    def export_training_data(request: TrainingRequest) -> TrainingExport:
        """Reviewed targets with their pixels, for whoever improves the detectors (OUT-9)."""
        folder, targets, left_out = training.export(
            service.store, fresh(request.folder), service.library.worker
        )
        return TrainingExport(folder=str(folder), targets=targets, left_out=left_out)

    @app.get("/api/detectors", responses=problems)
    def own_training() -> OwnTraining:
        """What the detectors can learn from, and the versions that they learned (DET-9)."""
        found = service.trainer.state()
        return found.model_copy(
            update={
                "problem": found.problem and told(found.problem),
                "detectors": [
                    one.model_copy(update={"missing": one.missing and told(one.missing)})
                    for one in found.detectors
                ],
            }
        )

    @app.post("/api/detectors/training", status_code=204, responses=problems)
    def train(request: TrainRequest) -> None:
        """Trains on the reviewed targets. Images wait in the queue until it ends."""
        service.trainer.start(request.satellite)

    @app.delete("/api/detectors/training", status_code=204, responses=problems)
    def stop_training() -> None:
        service.trainer.stop()

    @app.put("/api/detectors/in-use", status_code=204, responses=problems)
    def use_version(choice: VersionChoice) -> None:
        """Counts for images that are processed from now on."""
        service.trainer.use(choice.satellite, choice.id)

    @app.get("/api/algorithms", responses=problems)
    def algorithms() -> Algorithms:
        """The plug-ins that came with the app, and which one this library uses."""
        found = service.plugins
        return Algorithms(
            now=service.algorithm(found.now),
            ready=found.ready,
            installed=[service.algorithm(one) for one in found.installed.values()],
            problems=found.problems,
        )

    @app.put("/api/algorithms", status_code=204, responses=problems)
    async def choose_algorithm(choice: AlgorithmChoice) -> None:
        """Opens the library of another algorithm. The page has to be loaded again."""
        await change(choice.name)

    @app.post("/api/self-test", status_code=204, responses=problems)
    def run_self_test() -> None:
        """Finds the targets in the test images again, and compares (REL-4)."""
        service.checkup.run()

    @app.post("/api/support", status_code=204, responses=problems)
    def save_support_file(request: SupportRequest) -> None:
        """Logs, the self-test and how each job ended, in one file (REL-3)."""
        service.checkup.save(fresh(request.path))

    @app.put("/api/extra-shapefiles", status_code=204, responses=problems)
    def switch_extra_shapefiles(change: Switch) -> None:
        """Files with the outlines and the wakes, beside each shapefile (OUT-8)."""
        service.shapefiles.switch_extra(change.on)
        service.library_changed()

    @app.put("/api/language", status_code=204, responses=problems)
    def choose_language(choice: LanguageChoice, response: Response) -> None:
        """Of the page, its messages and the report. The page has to be loaded again (UI-10)."""
        if shared:  # each person has their own, kept by their browser
            response.set_cookie(
                LANGUAGE,
                choice.language,
                max_age=365 * 86400,
                secure=True,
                httponly=True,
                samesite="strict",
            )
            return
        service.language.set(choice.language)
        service.library_changed()

    @app.put("/api/processor", status_code=204, responses=problems)
    def limit_processor(change: ProcessorLimit) -> None:
        """How much of the processor a job may use (PER-12)."""
        jobs.limit_processor(change.share)
        service.library_changed()

    # ---- the internet ----

    @app.put("/api/online", status_code=204, responses=problems)
    def switch_online(change: Switch) -> None:
        """The one switch between online and air-gapped (SEC-2)."""
        service.internet.switch(change.on)
        service.library_changed()

    @app.post("/api/search", responses=problems)
    def search_online(request: SearchRequest) -> list[FoundImage]:
        names = [image.name for image in library.images()]
        return search.search(service.internet, request, names)

    @app.get("/api/search/{number}/earlier", responses=problems)
    def earlier_online(number: str) -> FoundImage | None:
        return search.earlier(service.internet, number)

    @app.get("/api/search/{number}/size", responses=problems)
    def size_online(number: str) -> float:
        """In megabytes. The catalogue does not tell it, so it is asked for one image at a time."""
        return search.megabytes(service.internet, number)

    @app.post("/api/downloads", status_code=204, responses=problems)
    def add_downloads(request: DownloadRequest) -> None:
        service.downloads.add(request.ids)

    @app.delete("/api/downloads/{number}", status_code=204, responses=problems)
    def remove_download(number: str) -> None:
        service.downloads.remove(number)

    @app.get("/api/online-maps/{name}/{z}/{x}/{y}")
    def online_map(name: str, z: int, x: int, y: int) -> Response:
        found = online_maps.tile(service.internet, name, z, x, y)
        if found is None:
            return Response(status_code=204, headers={"cache-control": "no-store"})
        content, kind = found
        return Response(
            content, media_type=kind, headers={"cache-control": "private, max-age=604800"}
        )

    @app.post("/api/area", responses=problems)
    def load_area(request: AreaRequest) -> LoadedArea:
        """Reads a search area from the operator's own file (SRC-1)."""
        return areas.load(given(request.path))

    # ---- AIS ----

    @app.get("/api/ais", responses=problems)
    def ais_layers() -> list[AisLayer]:
        return service.ais.layers()

    @app.post("/api/ais/look", responses=problems)
    def look_at_ais(request: AisLook) -> AisFile:
        """Shows how a file is understood, before it is added."""
        return service.ais.look(given(request.path), request.columns, request.day_first)

    @app.post("/api/ais", responses=problems)
    def add_ais(request: AisImport) -> AisLayer:
        layer = service.ais.add(request.model_copy(update={"path": str(given(request.path))}))
        service.shapefiles.look()
        return layer

    @app.delete("/api/ais/{layer_id}", status_code=204, responses=problems)
    def remove_ais(layer_id: str) -> None:
        service.ais.remove(layer_id)
        service.shapefiles.look()

    @app.get("/api/ais/targets", response_model=None, responses=problems)
    def ais_targets() -> dict[str, Any]:
        """Where the AIS targets should be in the images, as GeoJSON for the map."""
        return service.ais.on_map()

    @app.get("/api/targets/{target_id}/ais", responses=problems)
    def ais_candidates(target_id: str) -> list[AisCandidate]:
        return service.matcher.candidates(target_id)

    @app.put("/api/targets/{target_id}/ais", responses=problems)
    def choose_ais(target_id: str, choice: AisChoice) -> Target:
        service.matcher.choose(target_id, choice)
        service.shapefiles.look()
        return targets.one(target_id)

    # ---- images ----

    @app.get("/api/images", responses=problems)
    def images() -> list[Image]:
        return [
            one
            if (found := one.registration) is None
            else one.model_copy(
                update={
                    "registration": found.model_copy(
                        update={
                            "note": found.note and told(found.note),
                            "reference": told(found.reference),
                            "heights": found.heights and told(found.heights),
                        }
                    )
                }
            )
            for one in library.images()
        ]

    @app.post("/api/images", responses=problems)
    def add_images(request: ImportRequest) -> list[ImportResult]:
        return in_words(
            library.add([on_server(path) for path in request.paths], request.copy_to_library)
        )

    @app.delete("/api/images/{image_id}", status_code=204, responses=problems)
    def remove_image(image_id: str) -> None:
        library.remove(image_id)

    @app.post("/api/choose", responses=problems)
    def choose_paths(choice: Choice) -> list[str]:
        """Opens the Windows window for choosing files or a folder, and waits for the answer."""
        return choose(choice.kind, service.language.now)

    @app.post("/api/drops", responses=problems)
    def begin_drop() -> str:
        return uuid.uuid4().hex

    @app.put("/api/drops/{batch}/{name:path}", status_code=204, responses=problems)
    async def drop_file(batch: str, name: str, request: Request) -> None:
        """Receives one dropped file. A browser gives a page the content, never the place."""
        if shared:
            shared.exchange.check_room()
        await receive(request, library.upload_path(batch, name))

    @app.post("/api/drops/{batch}", responses=problems)
    def end_drop(batch: str) -> list[ImportResult]:
        return in_words(library.add_dropped(batch))

    @app.get(
        "/api/images/{image_id}/tiles/{view}/{z}/{x}/{y}",
        response_class=Response,
        responses=problems,
    )
    def tile(
        image_id: str,
        view: str,
        z: int,
        x: int,
        y: int,
        stretch: Annotated[str | None, Query(pattern=f"^{tiles.STRETCH}$")] = None,
    ) -> Response:
        if view not in VIEWS or not image_id.isalnum():
            return Response(status_code=404)
        path = library.cache / image_id / f"{view}.tif"
        return _picture(path, z, x, y, stretch, service.move(image_id))

    @app.get("/api/images/{image_id}/levels/{view}", responses=problems)
    def levels(
        image_id: str,
        view: str,
        west: Annotated[float, Query(ge=-180, le=180)],
        south: Annotated[float, Query(ge=-86, le=86)],
        east: Annotated[float, Query(ge=-180, le=180)],
        north: Annotated[float, Query(ge=-86, le=86)],
    ) -> Levels | None:
        """Shows the seen part of an image at its best."""
        path = library.cache / image_id / f"{view}.tif"
        if view not in VIEWS or not image_id.isalnum() or not path.is_file():
            return None
        found = tiles.levels(path, west, south, east, north, service.move(image_id))
        return Levels(stretch=found) if found else None

    @app.get(
        "/api/land/{theme}/{z}/{x}/{y}",
        response_class=Response,
        responses=problems,
    )
    def land(theme: Literal["light", "dark"], z: int, x: int, y: int) -> Response:
        content = tiles.land_piece(service.area / "land", theme, z, x, y)
        if content is None:
            return Response(status_code=204)
        return Response(
            content, media_type="image/webp", headers={"cache-control": "private, max-age=3600"}
        )

    # ---- the catalog ----

    @app.get("/api/catalog/folders", responses=problems)
    def catalog_folders() -> list[CatalogFolder]:
        return [
            one.model_copy(update={"problem": one.problem and told(one.problem)})
            for one in service.catalog.folders()
        ]

    @app.post("/api/catalog/folders", status_code=204, responses=problems)
    def add_catalog_folder(request: CatalogFolderRequest) -> None:
        """Reads what the folder holds, now and from now on. Its files stay as they are."""
        service.catalog.add_folder(on_server(request.path), request.home, service.root)
        service.library_changed()

    @app.put("/api/catalog/folders/{folder_id}/home", status_code=204, responses=problems)
    def choose_catalog_home(folder_id: str) -> None:
        """Imported images are saved in this folder from now on."""
        service.catalog.set_home(folder_id)
        service.library_changed()

    @app.post("/api/catalog/folders/{folder_id}/look", status_code=204, responses=problems)
    def look_at_catalog_folder(folder_id: str) -> None:
        service.catalog.look(folder_id)

    @app.delete("/api/catalog/folders/{folder_id}", status_code=204, responses=problems)
    def remove_catalog_folder(folder_id: str) -> None:
        """Takes a folder out of the catalog. Its files stay."""
        service.catalog.remove_folder(folder_id)
        service.library_changed()

    @app.post("/api/catalog/search", responses=problems)
    def search_catalog(request: CatalogSearch) -> CatalogFound:
        found = service.catalog.find(request, library.known())
        for one in found.entries:
            one.problem = one.problem and told(one.problem)
        return found

    @app.post("/api/catalog/import", responses=problems)
    def import_from_catalog(request: CatalogImport) -> list[ImportResult]:
        """Adds images of the catalog to the library. They stay in their folder."""
        paths, missing = [], []
        for number in request.ids:
            try:
                paths.append(service.catalog.fetch(number))
            except JobProblem as problem:  # the others can still be added
                missing.append(ImportResult(path=number, problem=str(problem)))
        return in_words(library.add(paths, False) + missing)

    # ---- jobs ----

    @app.post("/api/jobs", responses=problems)
    def add_jobs(request: JobRequest) -> list[Job]:
        return jobs.add(request)

    @app.post("/api/registrations", status_code=204, responses=problems)
    def register(request: RegistrationRequest) -> None:
        """Puts images in their right place on the map, one after the other (GEO-1)."""
        service.registrations.start_all(request.image_ids, request.options, request.run)

    @app.delete("/api/registrations/{image_id}", status_code=204, responses=problems)
    def undo_registration(image_id: str, only_stop: bool = False) -> None:
        """Stops it, or puts the image back where its files say."""
        service.registrations.undo(image_id, only_stop)

    @app.get(
        "/api/registrations/{image_id}/{number}/{when}",
        response_class=Response,
        responses=problems,
    )
    def registration_picture(
        image_id: str, number: int, when: Literal["before", "after"]
    ) -> Response:
        """A place where the map and the image lie in turn, like the squares of a chessboard."""
        path = service.registrations.picture(image_id, number, when)
        if path is None:
            return Response(status_code=204)
        return FileResponse(path, media_type="image/webp", headers={"cache-control": "no-store"})

    @app.post("/api/jobs/{job_id}/{action}", status_code=204, responses=problems)
    def change_job(job_id: str, action: JobAction) -> None:
        jobs.act(job_id, action)

    @app.put("/api/jobs/{job_id}/place", status_code=204, responses=problems)
    def move_job(job_id: str, place: JobPlace) -> None:
        jobs.move(job_id, place.place)

    @app.delete("/api/jobs/{job_id}", status_code=204, responses=problems)
    def delete_job(job_id: str) -> None:
        jobs.delete(job_id)

    # ---- what the operator calls a job ----

    @app.get("/api/groups", responses=problems)
    def groups() -> list[Group]:
        return service.groups.all()

    @app.put("/api/images/group", status_code=204, responses=problems)
    def move_images(request: GroupMove) -> None:
        """Puts images in a group, in a new one, or in none. Their targets stay as they are."""
        service.groups.move(request.image_ids, request.group)

    @app.put("/api/groups/{group_id}", status_code=204, responses=problems)
    def rename_group(group_id: str, request: GroupName) -> None:
        service.groups.rename(group_id, request.name)

    @app.delete("/api/groups/{group_id}", status_code=204, responses=problems)
    def delete_group(group_id: str, along: Annotated[With, Query()] = "nothing") -> None:
        """Deletes a group, and with it what `along` names."""
        service.groups.delete(group_id, along)

    # ---- what a job does by itself ----

    def in_their_words(one: Workflow) -> Workflow:
        return one.model_copy(update={"problem": one.problem and told(one.problem)})

    @app.get("/api/workflows", responses=problems)
    def workflows() -> list[Workflow]:
        return [in_their_words(one) for one in service.workflows.all()]

    @app.post("/api/workflows", status_code=201, responses=problems)
    def add_workflow(request: WorkflowRequest) -> Workflow:
        """Begins at once."""
        allowed(request.plan)
        return in_their_words(service.workflows.add(request))

    @app.post("/api/workflows/preview", responses=problems)
    def preview_workflow(plan: WorkflowPlan) -> WorkflowPreview:
        """How many images of an online archive fit this plan now."""
        return service.workflows.preview(allowed(plan))

    @app.put("/api/workflows/{group_id}", responses=problems)
    def change_workflow(group_id: str, plan: WorkflowPlan) -> Workflow:
        return in_their_words(service.workflows.change(group_id, allowed(plan)))

    @app.get("/api/workflows/{group_id}/items", responses=problems)
    def workflow_items(group_id: str) -> list[WorkflowItem]:
        return [
            one.model_copy(update={"note": one.note and told(one.note)})
            for one in service.workflows.items(group_id)
        ]

    @app.post("/api/workflows/{group_id}/{action}", status_code=204, responses=problems)
    def act_on_workflow(group_id: str, action: WorkflowAction) -> None:
        service.workflows.act(group_id, action, allowed)

    @app.delete("/api/workflows/{group_id}", status_code=204, responses=problems)
    def remove_workflow(group_id: str) -> None:
        """Ends the workflow. The job, its images and its results stay."""
        service.workflows.remove(group_id)

    # ---- targets ----

    @app.get("/api/targets", responses=problems)
    def targets_on_map(
        image: Annotated[str | None, Query()] = None,
    ) -> dict[str, Any]:
        """Every target as GeoJSON points, with only what the map needs to draw them."""
        return targets.on_map(image)

    @app.get("/api/targets/{target_id}", responses=problems)
    def target(target_id: str) -> Target:
        return targets.one(target_id)

    @app.patch("/api/targets/{target_id}", responses=problems)
    def change_target(target_id: str, change: TargetChange) -> Target:
        return targets.change(target_id, change)

    @app.post("/api/targets", status_code=201, responses=problems)
    def draw_target(new: NewTarget) -> Target:
        return targets.draw(new)

    @app.patch("/api/targets", status_code=204, responses=problems)
    def decide(request: Decisions) -> None:
        targets.decide(request)

    @app.put("/api/targets/motion", responses=problems)
    def correct_motion(request: Motions) -> list[MotionBefore]:
        return targets.correct(request)

    @app.put("/api/targets/motion/before", status_code=204, responses=problems)
    def take_motion_back(before: Annotated[list[MotionBefore], Body(max_length=100_000)]) -> None:
        targets.take_back(before)

    @app.put("/api/images/{image_id}/cutoff", status_code=204, responses=problems)
    def set_cutoff(image_id: str, change: Cutoff) -> None:
        targets.set_cutoff(image_id, change.cutoff)

    @app.get("/api/targets/{target_id}/crop", response_class=Response, responses=problems)
    def crop(target_id: str, metres: Annotated[float, Query(ge=100, le=20_000)] = 800) -> Response:
        """The target in the middle of a small picture."""
        target = targets.one(target_id)
        move = service.move(target.image_id)
        for view in ("vv", "true"):
            path = library.cache / target.image_id / f"{view}.tif"
            if path.is_file() and (
                content := tiles.crop(path, target.lon, target.lat, metres, move)
            ):
                headers = {"cache-control": "private, max-age=86400"}
                return Response(content, media_type="image/webp", headers=headers)
        return Response(status_code=204, headers={"cache-control": "no-store"})

    @app.post("/api/targets/{target_id}/fixed", responses=problems)
    def set_fixed(target_id: str, change: FixedChange) -> Target:
        return targets.set_fixed(target_id, change.fixed)

    @app.get("/api/wakes", response_model=None, responses=problems)
    def wakes() -> dict[str, Any]:
        return targets.wakes()

    @app.get("/api/fixed-objects", responses=problems)
    def fixed_objects() -> dict[str, Any]:
        """Platforms, turbines and what the operator added, as GeoJSON points."""
        return targets.fixed_objects()

    # ---- questions about the data ----

    @app.post(
        "/api/chat",
        response_class=StreamingResponse,
        responses={**problems, 200: {"model": ChatStep}},
    )
    async def ask(question: ChatQuestion) -> StreamingResponse:
        """Tells each step, and at last the answer: one `ChatStep` on each line."""
        name = None
        if question.image_id:
            name = await asyncio.to_thread(service.library.name_of, question.image_id)
        steps: asyncio.Queue[ChatStep] = asyncio.Queue()
        loop, stopped = asyncio.get_running_loop(), threading.Event()

        def tell(step: ChatStep) -> None:
            loop.call_soon_threadsafe(steps.put_nowait, step)

        def work() -> None:
            try:
                answer = service.chat.ask(
                    question, name, lambda step: tell(ChatStep(step=step)), stopped
                )
                answer = language.answer(answer, service.language.now, WITHHELD)
                tell(ChatStep(step="done", answer=answer))
            except JobProblem as error:
                tell(ChatStep(step="failed", problem=told(str(error))))
            except Stopped:
                tell(ChatStep(step="failed", problem="Stopped."))
            except Exception:
                log.exception("a question could not be answered")
                tell(ChatStep(step="failed", problem=told("This did not work. Ask again.")))

        async def stream() -> AsyncIterator[str]:
            # With who asks, and in which language.
            here = contextvars.copy_context()
            threading.Thread(target=here.run, args=(work,), name="question", daemon=True).start()
            try:
                while True:
                    step = await steps.get()
                    yield step.model_dump_json() + "\n"
                    if step.step in ("done", "failed"):
                        return
            finally:
                stopped.set()  # also when the page goes away

        return StreamingResponse(
            stream(), media_type="application/x-ndjson", headers={"cache-control": "no-store"}
        )

    # ---- insights ----

    @app.get("/api/insights", responses=problems)
    def insight_areas() -> list[AreaImages]:
        """Which images can be looked at together, group by group and then all."""
        return service.insights.areas_by_group()

    @app.post("/api/insights", responses=problems)
    def make_insights(request: InsightsRequest) -> Insights:
        """What the reviewed targets tell about an area. The first time it compares the images."""
        found = service.insights.make(request.image_ids, request.area)
        return language.insights(found, service.language.now)

    @app.post("/api/insights/report", responses=problems)
    def write_report(request: InsightsRequest) -> Report:
        return service.insights.report(request.image_ids, request.area, service.language.now)

    @app.post("/api/insights/report/{name}", status_code=204, responses=problems)
    def open_report(name: str) -> None:
        """Opens a written report in the browser of this computer."""
        service.insights.open_report(name)

    @app.post("/api/insights/report/{name}/pdf", status_code=204, responses=problems)
    def save_report_as_pdf(name: str, request: PdfRequest) -> None:
        """Made by the Edge or Chrome of this computer, without a window and without internet."""
        service.insights.save_pdf(name, fresh(request.path))

    # ---- the page itself ----

    @app.get("/api/background", response_class=FileResponse, responses=problems)
    def background() -> Response:
        """The coarse map of the world, as GeoJSON."""
        path = service.area / BACKGROUND
        return FileResponse(path) if path.is_file() else Response(status_code=404)

    @app.get("/api/sources", responses=problems)
    def sources() -> list[Source]:
        """Maps to compare images with, and heights of the land (GEO-2)."""
        return [
            one.model_copy(
                update={
                    "problem": one.problem and told(one.problem),
                    "name": told(one.name) if one.built_in else one.name,
                }
            )
            for one in service.sources.all()
        ]

    @app.post("/api/sources/look", responses=problems)
    def look_at_source(request: SourceLook) -> SourceOffer:
        """Asks a map service what it offers, before it is added."""
        return service.sources.look(request)

    @app.post("/api/sources", responses=problems)
    def add_source(request: SourceAdd) -> Source:
        return service.sources.add(request)

    @app.post("/api/sources/folder", responses=problems)
    def add_heights(request: SourceFolder) -> Source:
        return service.sources.add_folder(on_server(request.path))

    @app.post("/api/sources/{number}/check", responses=problems)
    def check_source(number: str) -> SourceCheck:
        found = service.sources.check(number)
        return found.model_copy(update={"about": told(found.about)})

    @app.delete("/api/sources/{number}", status_code=204, responses=problems)
    def remove_source(number: str) -> None:
        service.sources.remove(number)

    @app.get("/api/sources/{number}/tiles/{z}/{x}/{y}", response_class=Response, responses=problems)
    def source_tile(number: str, z: int, x: int, y: int) -> Response:
        """A saved map service as the map background."""
        found = service.sources.tile(number, z, x, y)
        if found is None:
            return Response(status_code=204)
        content, kind = found
        return Response(
            content, media_type=kind, headers={"cache-control": "private, max-age=86400"}
        )

    @app.get("/api/orthophotos", responses=problems)
    def orthophotos() -> list[Orthophoto]:
        return service.orthophotos.all()

    @app.post("/api/orthophotos", status_code=204, responses=problems)
    def add_orthophoto(request: OrthophotoRequest) -> None:
        service.orthophotos.add(given(request.path))

    @app.delete("/api/orthophotos/{number}", status_code=204, responses=problems)
    def remove_orthophoto(number: str) -> None:
        service.orthophotos.remove(number)

    @app.get(
        "/api/orthophotos/{number}/tiles/{z}/{x}/{y}", response_class=Response, responses=problems
    )
    def orthophoto_tile(number: str, z: int, x: int, y: int) -> Response:
        return _picture(service.orthophotos.picture(number), z, x, y)

    add_routes(app, shared, library.shapefiles_of, service.insights.page_of, receive, problems)

    if interface and interface.is_dir():

        @app.get("/", include_in_schema=False)
        def start_page() -> HTMLResponse:
            """The page learns its language and its words here, before it draws anything."""
            text = (interface / "index.html").read_text("utf-8")
            words = 'lang="he" dir="rtl"' if service.language.now == "he" else 'lang="en"'
            if shared:
                words += " data-shared"
            if now := service.plugins.now:
                about = {
                    "name": now.name,
                    "noun": now.noun.model_dump(),
                    "wakes": "wakes" in now.features,
                }
                words += f' data-algorithm="{html.escape(json.dumps(about))}"'
            text = text.replace('<html lang="en">', f"<html {words}>", 1)
            return HTMLResponse(text, headers={"cache-control": "no-store"})

        @app.get("/guide/{place:path}", include_in_schema=False)
        def guide(place: str) -> Response:
            """With the same word for what the algorithm finds as on the buttons of the page."""
            known = {
                f"{folder}{name}.html" for folder in ("", "he/") for name in ("index", "admin")
            }
            if place in known:
                text = (interface / "guide" / place).read_text("utf-8")
                return HTMLResponse(language.told(text, "en"))
            if place == "guide.css":
                return FileResponse(interface / "guide" / place)
            return Response(status_code=404)

        app.mount("/", StaticFiles(directory=interface, html=True), name="interface")

    if shared:
        app.add_middleware(
            PeopleOnly,
            hosts=shared.hosts,
            who=shared.people.enter,
            language=shared.language,
            told=told,
        )
    else:
        app.add_middleware(LocalOnly, secret=secret, port=port, told=told)
    return app
