"""Where a workflow gets its images from.

`workflows.py` knows only `Source`. It decides when to look, what becomes of an image and what the
operator is told. A source knows how to look and how to get one image into the library. To add
another one, write a class like those below and name it in `Workflows.__init__`.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Protocol

from visint_contracts.api import CatalogImage, FoundImage, WorkflowPlan

from . import search
from .catalog import Catalog
from .downloads import Downloads
from .folders import GONE, products_in, signature
from .internet import Internet
from .jobs import JobProblem, _ring
from .library import Library
from .plugins import Plugins
from .processes import inspect
from .store import Store

# An archive gets an image hours or days after it was taken, so each look goes back this far.
LATE = timedelta(days=10)
WHOLE = 0.995  # of the area. The corners of an outline are rounded
SETTLE_S = 10  # a file that did not change for so long has been copied completely
RADAR, OPTICAL = ("S1",), ("S2", "L8", "L9")
STILL_READING = "The catalog is still reading a new folder. The search begins when it is done."
# What was listed while the catalog was being searched is found again by the next look.
OVERLAP = timedelta(minutes=10)
# These modes want only what comes after they began.
WATCHING = ("folder", "monitor")

NOTES = {
    "movie": "This is a movie. The algorithm needs Sentinel or Landsat images, so it is left out.",
    "picture": "This picture has no satellite data with it, so it is left out.",
    "kind": "This kind of image is not asked for, so it is left out.",
    "early": "It was taken before the chosen time.",
    "late": "It was taken after the chosen time.",
    "cloud": "It has more cloud than allowed.",
    "cover": "It shows too little of the area.",
    "no_download": "Its download was taken off the list.",
}


# ---- what can come of one step of one image ----


@dataclass
class Arrived:
    """The image is in the library."""

    image_id: str
    about: dict = field(default_factory=dict)


@dataclass
class LeftOut:
    """The image does not fit what was asked for."""

    why: str
    about: dict = field(default_factory=dict)


@dataclass
class Change:
    """The item goes on. `values` are columns of `workflow_item`."""

    values: dict


class Gone:
    """The file is no longer there, so there is nothing to say of it."""


class TryLater(Exception):
    """It did not work now, for the reason given to the operator."""

    def __init__(self, problem: str, about: dict | None = None) -> None:
        super().__init__(problem)
        self.about = about or {}


Step = Arrived | LeftOut | Change | Gone | None  # None: nothing new


class Source(Protocol):
    least_minutes: int  # between two looks
    at_once: int  # images that one workflow gets at the same time
    tries: int  # for one image, before it is given up

    def check(self, plan: WorkflowPlan) -> None:
        """Raises a JobProblem if this plan can never work."""

    def ready(self, plan: WorkflowPlan) -> bool:
        """Whether it can be reached now. If not, its images wait and no try is counted."""

    def satellites(self, plan: WorkflowPlan) -> list[str]:
        """Those of the chosen kinds that the algorithm reads and this source can have."""

    def look(self, plan: WorkflowPlan, looked: datetime | None, began: datetime) -> list[dict]:
        """Items for what fits. `looked` is the last look, or None for the first one."""

    def fitting(
        self, plan: WorkflowPlan, start: datetime | None, end: datetime
    ) -> list[FoundImage]:
        """What fits between two moments, the oldest first, to tell its number beforehand."""

    def saves(self, plan: WorkflowPlan) -> bool:
        """Whether its images are saved in the folder of imports, which may be away."""

    def step(self, plan: WorkflowPlan, row: sqlite3.Row) -> Step:
        """One step of an item that is `arriving`, `found` or `fetching`. May raise TryLater."""

    def wait(self, plan: WorkflowPlan) -> timedelta:
        """How long after a failure it tries an image again."""

    def let_go(self, numbers: Sequence[str]) -> None:
        """Ends what it began under these numbers, as in the column `began`."""


class _Common:
    least_minutes = 1

    def __init__(self, plugins: Plugins) -> None:
        self.plugins = plugins

    def satellites(self, plan: WorkflowPlan) -> list[str]:
        kinds = (RADAR if plan.radar else ()) + (OPTICAL if plan.optical else ())
        return [one for one in kinds if self.plugins.detector(one)]

    def saves(self, plan: WorkflowPlan) -> bool:
        return True

    def let_go(self, numbers: Sequence[str]) -> None:
        """Nothing goes on between two steps."""


class OnlineArchive(_Common):
    """The catalogue of Sentinel-1 and Sentinel-2. The key of an item is its number there."""

    least_minutes = 15  # so that the provider is not asked all the time
    at_once = 2
    tries = 5

    def __init__(
        self,
        store: Store,
        library: Library,
        downloads: Downloads,
        internet: Internet,
        plugins: Plugins,
    ) -> None:
        super().__init__(plugins)
        self.store, self.library = store, library
        self.downloads, self.internet = downloads, internet

    def check(self, plan: WorkflowPlan) -> None:
        if not plan.area:
            raise JobProblem("Choose the area first.")
        if plan.mode in ("history", "hybrid") and plan.start is None:
            raise JobProblem("Choose the first date.")

    def ready(self, plan: WorkflowPlan) -> bool:
        return self.internet.on

    def satellites(self, plan: WorkflowPlan) -> list[str]:
        return [one for one in super().satellites(plan) if one in search.COLLECTIONS]

    def wait(self, plan: WorkflowPlan) -> timedelta:
        return timedelta(minutes=min(max(plan.minutes, 10), 360))

    def look(self, plan: WorkflowPlan, looked: datetime | None, began: datetime) -> list[dict]:
        since, until = utc(plan.start), utc(plan.until)
        end = min(until, began) if until else began
        if plan.mode == "monitor" and looked is None:
            # What the archive has already is not new, also if the operator asks for more later.
            whole = plan.model_copy(update={"radar": True, "optical": True, "most_cloud": 100})
            return [
                {"key": one.id, "name": one.id, "state": "before"}
                for one in self._every(whole, began - LATE, end)
            ]
        if plan.mode == "history" or looked is None:
            start = since
        else:
            start = max(looked - LATE, since) if since else looked - LATE
        return [
            {
                "key": one.id, "name": one.id, "state": "found", "satellite": one.satellite,
                "time_utc": text(one.time_utc), "cloud": one.cloud, "covered": one.covered,
            }
            for one in self.fitting(plan, start, end)
        ]  # fmt: skip

    def fitting(
        self, plan: WorkflowPlan, start: datetime | None, end: datetime
    ) -> list[FoundImage]:
        return [one for one in self._every(plan, start, end) if covers(plan, one.covered)]

    def _every(self, plan: WorkflowPlan, start: datetime, end: datetime) -> list[FoundImage]:
        return search.every(
            self.internet, plan.area, self.satellites(plan), start, end, plan.most_cloud
        )

    def step(self, plan: WorkflowPlan, row: sqlite3.Row) -> Step:
        return self._begin(row["key"]) if row["state"] == "found" else self._go_on(row)

    def _begin(self, number: str) -> Step:
        if image_id := self._in_library(number):
            return Arrived(image_id)
        try:
            begun = self.downloads.add([number])
        except JobProblem:
            if not self.internet.on:  # it was switched off in this moment
                return None
            raise
        return Change({"state": "fetching", "note": None, "began": " ".join(begun)})

    def _go_on(self, row: sqlite3.Row) -> Step:
        # In this order, because an image is in the library before its download is off the list.
        waiting = {one.id: one for one in self.downloads.all()}
        image_id = self._in_library(row["key"])
        if image_id is None:
            one = waiting.get(row["key"])
            if one is None:
                return LeftOut(NOTES["no_download"])
            if one.state != "failed":
                return None
            self.downloads.remove(one.id)
            raise TryLater(one.error or "")
        if row["earlier_key"] is None and (older := self._earlier(image_id, row["key"])):
            number, begun = older
            return Change({"earlier_key": number, "began": " ".join([row["began"], *begun])})
        helper = waiting.get(row["earlier_key"] or "")
        if helper and helper.state != "failed":
            return None
        if helper:
            self.downloads.remove(helper.id)  # the search works without it, and says so
        return Arrived(image_id)

    def _earlier(self, image_id: str, number: str) -> tuple[str, list[str]] | None:
        """Fetches the older radar image that helps to tell platforms from targets (SRC-10).

        Gives its number, and again if its download was begun here.
        """
        about = self.plugins.detector(number[:2])
        if about is None or about.earlier_image is None:
            return None
        image = next((one for one in self.library.images() if one.id == image_id), None)
        if image is None or image.earlier_image_id:
            return None
        try:
            older = search.earlier(self.internet, number)
            if older is None or self._in_library(older.id):
                return None
            return older.id, self.downloads.add([older.id])
        except (JobProblem, LookupError, ValueError):
            return None

    def _in_library(self, number: str) -> str | None:
        with self.store.transaction() as db:
            images = db.execute(
                "SELECT id, name FROM image WHERE satellite = ?", (number[:2],)
            ).fetchall()
        return next((i["id"] for i in images if search.same_image(number, i["name"])), None)

    def let_go(self, numbers: Sequence[str]) -> None:
        for number in numbers:
            self.downloads.remove(number)


class _Files(_Common):
    """What sources of files on a disk have in common: a worker reads one before it is taken."""

    at_once = 1  # a file is read at once and takes a moment, so the others get their turn

    def __init__(self, library: Library, plugins: Plugins, worker: Sequence[str]) -> None:
        super().__init__(plugins)
        self.library, self.worker = library, tuple(worker)

    def _read(self, plan: WorkflowPlan, path: Path, covered: float | None = None) -> Step:
        """`covered` is the share of the area that it shows, if the source knows it."""
        [found, *others] = inspect([path], self.worker)
        if problem := found.get("problem"):
            raise TryLater(problem)
        if others:  # cannot happen for what `products_in` names
            return LeftOut(NOTES["picture"])
        about = {name: found[name] for name in ("name", "satellite", "time_utc", "cloud")}
        if plan.area:
            about["covered"] = (
                search._covered(_ring(plan.area), found["footprint"])
                if covered is None
                else covered
            )
        if why := self._unwanted(plan, about):
            return LeftOut(NOTES[why], about)
        answer = self.library.add_found(found, plan.copy_to_library)
        if answer.image is None:
            raise TryLater(answer.problem or NOTES["picture"], about)
        return Arrived(answer.image.id, about)

    def _unwanted(self, plan: WorkflowPlan, about: dict) -> str | None:
        if about["satellite"] not in self.satellites(plan):
            return "kind"
        taken = datetime.fromisoformat(about["time_utc"])
        if plan.mode in ("history", "hybrid"):
            if (start := utc(plan.start)) and taken < start:
                return "early"
        if plan.mode != "folder" and (until := utc(plan.until)) and taken > until:
            return "late"
        if about["cloud"] is not None and about["cloud"] > plan.most_cloud:
            return "cloud"
        if plan.area and not covers(plan, about["covered"]):
            return "cover"
        return None


class CatalogSource(_Files):
    """The catalog of the operator's own images.

    The key of an item is its number there and when the catalog got it, which changes if another
    image takes the place of this one. The column `signature` has that moment too.
    """

    tries = 5

    def __init__(
        self, catalog: Catalog, library: Library, plugins: Plugins, worker: Sequence[str]
    ) -> None:
        super().__init__(library, plugins, worker)
        self.catalog = catalog

    def check(self, plan: WorkflowPlan) -> None:
        if problem := self.catalog.problem():
            raise JobProblem(problem)

    def ready(self, plan: WorkflowPlan) -> bool:
        return True  # `step` asks for each image, because its folders may lie on many drives

    def saves(self, plan: WorkflowPlan) -> bool:
        return False  # what lies in a folder of the catalog stays there

    def wait(self, plan: WorkflowPlan) -> timedelta:
        return timedelta(minutes=2)  # the catalog reads a changed file again meanwhile

    def look(self, plan: WorkflowPlan, looked: datetime | None, began: datetime) -> list[dict]:
        if problem := self.catalog.problem():
            raise JobProblem(problem)
        if plan.mode == "monitor" and looked is None:
            # Only what came in the last minutes, which the next look asks for once more.
            return [
                {"key": _key(one), "name": one.name, "state": "before"}
                for one in self._arrived(None, began - OVERLAP)
            ]
        if plan.mode != "history" and looked:
            return self._new(plan, looked - OVERLAP)
        if any(
            f.looked_utc is None and (f.looking or not f.problem) for f in self.catalog.folders()
        ):
            raise JobProblem(STILL_READING)
        found = self.fitting(plan, utc(plan.start), utc(plan.until))
        return [self._item(one, one.covered if plan.area else None) for one in found]

    def _new(self, plan: WorkflowPlan, since: datetime) -> list[dict]:
        """All that came, so that the job can say why it left one out, and take it later."""
        hybrid = plan.mode == "hybrid"
        came = self._arrived(None, since, hybrid)
        # Asked for afterwards, so that no image can lack its share because it came in between.
        shares = {}
        if plan.area:
            shares = {one.id: one.covered for one in self._arrived(plan.area, since, hybrid)}
        items = []
        for one in came:
            item = self._item(one, shares.get(one.id, 0.0) if plan.area else None)
            if why := self._unwanted(plan, item):
                if why == "early":
                    continue  # a folder that was added can hold many
                item |= {"state": "skipped", "note": NOTES[why]}
            items.append(item)
        return items

    def _arrived(
        self, area: dict | None, since: datetime, with_folder: bool = False
    ) -> list[CatalogImage]:
        kinds = RADAR + OPTICAL
        return self.catalog.search(
            area, kinds, None, None, added_after=since, with_folder=with_folder
        )

    @staticmethod
    def _item(one: CatalogImage, covered: float | None) -> dict:
        return {
            "key": _key(one), "name": one.name, "state": "found", "satellite": one.satellite,
            "time_utc": text(one.time_utc), "cloud": one.cloud, "covered": covered,
            "signature": text(one.added_utc),
        }  # fmt: skip

    def fitting(
        self, plan: WorkflowPlan, start: datetime | None, end: datetime | None
    ) -> list[FoundImage]:
        found = self.catalog.search(plan.area, self.satellites(plan), start, end, plan.most_cloud)
        return [one for one in found if covers(plan, one.covered)]

    def step(self, plan: WorkflowPlan, row: sqlite3.Row) -> Step:
        number, came = row["key"].split()
        try:
            path = self.catalog.fetch(number)
        except JobProblem as problem:
            if not self.catalog.reachable(number):
                # It waits without a count of tries, and lets images on other drives go first.
                after = text(datetime.now(UTC) + self.wait(plan))
                return Change({"note": str(problem), "after_utc": after})
            raise TryLater(str(problem)) from problem
        # If another image took its place meanwhile, the share is not known.
        same = self.catalog.added(number) == came
        return self._read(plan, path, row["covered"] if same else None)


def _key(one: CatalogImage) -> str:
    return f"{one.id} {text(one.added_utc)}"


class Folder(_Files):
    """A folder on this computer or its network. The key of an item is its path."""

    tries = 2

    def __init__(
        self, catalog: Catalog, library: Library, plugins: Plugins, worker: Sequence[str]
    ) -> None:
        super().__init__(library, plugins, worker)
        self.catalog = catalog

    def fitting(
        self, plan: WorkflowPlan, start: datetime | None, end: datetime
    ) -> list[FoundImage]:
        raise JobProblem("The images of a folder cannot be counted beforehand.")

    def check(self, plan: WorkflowPlan) -> None:
        if not self.ready(plan):
            raise JobProblem(GONE)

    def ready(self, plan: WorkflowPlan) -> bool:
        try:
            return bool(plan.folder) and Path(plan.folder).is_dir()
        except (OSError, ValueError):
            return False

    def wait(self, plan: WorkflowPlan) -> timedelta:
        return timedelta(minutes=1)

    def look(self, plan: WorkflowPlan, looked: datetime | None, began: datetime) -> list[dict]:
        if not self.ready(plan):
            raise JobProblem(GONE)
        existing = plan.mode == "folder" and plan.existing
        leave = looked is None and plan.mode in WATCHING and not existing
        items = []
        listed = products_in(Path(plan.folder))
        saved = set() if looked is None else self._saved(plan)  # after the files were listed
        for path, kind in listed:
            item = {"key": str(path), "name": path.name, "signature": signature(path)}
            if leave or path in saved:
                item["state"] = "before"
            elif kind == "product":
                item["state"] = "arriving"
            elif plan.mode == "folder":
                item |= {"state": "skipped", "note": NOTES[kind]}
            else:
                continue  # an archive may hold anything
            items.append(item)
        return items

    def _saved(self, plan: WorkflowPlan) -> set[Path]:
        """What the app saved in this folder. Other jobs fetched it, so it is no new arrival."""
        folder = Path(plan.folder)
        if plan.mode != "folder" or not (saved := self.catalog.saved()):
            return set()
        real = folder.resolve()
        inside = (Path(one) for one in saved)
        return {folder / one.relative_to(real) for one in inside if one.is_relative_to(real)}

    def step(self, plan: WorkflowPlan, row: sqlite3.Row) -> Step:
        path = Path(row["key"])
        seen = signature(path)
        if not seen and _missing(path):
            return Gone() if self.ready(plan) else None
        if row["state"] == "arriving":
            if seconds_since(row["changed_utc"]) < SETTLE_S:
                return None
            if seen != row["signature"]:
                return Change({"signature": seen})
            # It may have been listed in the moment in which the app saved it.
            own = plan.mode == "folder" and not plan.existing and path in self._saved(plan)
            return Change({"state": "before" if own else "found"})
        try:
            return self._read(plan, path)
        except TryLater:
            if not self.ready(plan):  # the drive went away meanwhile
                return None
            raise


def count_from(plan: WorkflowPlan, looked: str, waiting: Iterable[Sequence]) -> str:
    """The last look that the next one must count from, so that it finds these items again.

    Of each it gets the columns `time_utc` and `signature`.
    """
    past = []
    for taken, signed in waiting:
        moment = _moment(taken if plan.source == "online" else signed)
        if plan.source == "online" and moment:
            past.append(text(moment + LATE))
        elif plan.source == "catalog" and moment:
            past.append(text(moment))  # when the catalog got it
    return min([looked, *past])


def _moment(written: str | None) -> datetime | None:
    """None if it is no time, as a damaged backup may have it."""
    try:
        moment = utc(datetime.fromisoformat(written or ""))
    except (ValueError, OverflowError):
        return None
    return moment if 1970 <= moment.year <= 2100 else None


def _missing(path: Path) -> bool:
    """Whether it is certain. A network that did not answer says nothing about the file."""
    try:
        path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        return False
    return False


def covers(plan: WorkflowPlan, covered: float) -> bool:
    return covered >= (WHOLE if plan.least_cover == 100 else plan.least_cover / 100)


def utc(moment: datetime | None) -> datetime | None:
    """A moment without a zone is meant as UTC, as everywhere in the app."""
    if moment is None:
        return None
    return moment.astimezone(UTC) if moment.tzinfo else moment.replace(tzinfo=UTC)


def text(moment: datetime) -> str:
    return utc(moment).strftime("%Y-%m-%dT%H:%M:%SZ")


def seconds_since(moment: str) -> float:
    return (datetime.now(UTC) - datetime.fromisoformat(moment)).total_seconds()
