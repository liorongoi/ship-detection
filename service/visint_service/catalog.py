"""The catalog: an index of the images in the operator's folders, for all libraries.

It looks at its folders by itself, has a worker read what is new, and keeps satellite, time, place
and cloud of each image, so that a search opens no file. The images stay where they are. One of the
folders may be the home: each imported image is saved there.

The workflows of jobs use `problem`, `search` and `fetch`. Another kind of store, such as a
database server, would stand behind these three.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import ClassVar

import numpy as np
import shapely
from shapely import make_valid
from shapely.affinity import translate
from shapely.geometry import Polygon
from visint_contracts.api import (
    CatalogEntry,
    CatalogFolder,
    CatalogFound,
    CatalogImage,
    CatalogSearch,
)

from .folders import Kind, is_product, products_in, signature
from .jobs import _ring, now
from .problems import JobProblem
from .processes import WORKER, Stopped, Workers
from .store import Store, StoreError

log = logging.getLogger("visint.catalog")

EVERY_S = 300  # between two looks at a folder
SETTLE_S = 10  # a file that did not change for so long has been copied completely
AT_ONCE = 20  # files for one worker
SHOWN = 5000  # in one list, and on the map
READERS = max(1, min(4, (os.cpu_count() or 2) // 2))  # workers at a time
AFTER_TROUBLE_S = 10  # before the catalog tries again
SPARE = 2 * 10**9  # bytes that stay free beside a saved image
LEFT_OVER_S = 86_400  # an unfinished copy of another computer may still be growing before that
WORLDS = (-360, 0, 360)  # an outline over the date line may lie in the next one
TOUCHES = 0.001  # of the area or of the image. With less, they only meet at the edge
DRAFT = re.compile(r"\.incoming-[0-9a-f]{32}")
PLACED = (".tif", ".tiff", ".jp2")  # pictures that may say where they lie
SATELLITES = {"S1": "Sentinel-1", "S2": "Sentinel-2", "L8": "Landsat-8", "L9": "Landsat-9"}
HOME_AWAY = "The catalog folder cannot be reached. Check that its drive is connected."
AWAY = "The folder cannot be reached. Check the drive, or choose another one."

USABLE = "e.kind = 'product' AND e.problem IS NULL"
# What the app did not save itself. Of a file that got another place only the first entry counts, if
# it was there before the moment that is asked for.
FROM_OUTSIDE = """e.saved = 0
    AND NOT EXISTS (SELECT 1 FROM entry o WHERE o.checksum = e.checksum AND o.number <> e.number
                       AND o.added_utc < ? AND o.problem IS NULL)"""
NOT_AT_FIRST = "e.added_utc > (SELECT f.first_utc FROM folder f WHERE f.id = e.folder_id)"
SHOW = {
    "images": USABLE,
    "others": "e.kind <> 'product' AND e.problem IS NULL",
    "unusable": "e.problem IS NOT NULL",
}


class CatalogStore(Store):
    schema, version = "catalog.sql", 2
    steps: ClassVar = {
        1: """ALTER TABLE folder ADD COLUMN first_utc TEXT;
              UPDATE folder SET first_utc = looked_utc;"""
    }

    @contextmanager
    def reading(self) -> Iterator[sqlite3.Connection]:
        """Sees one state of the catalog, and never waits for the one that writes."""
        with closing(self._open()) as db:
            db.execute("BEGIN")
            yield db


class Catalog:
    def __init__(
        self,
        folder: Path,
        changed: Callable[[], None] = lambda: None,
        worker: Sequence[str] = WORKER,
    ) -> None:
        self.store = _open(folder / "catalog.db")
        self.workers, self._changed = Workers(worker), changed
        self._work = threading.Condition()
        self._closing = False
        self._due: dict[str, float] = {}  # the moment of the next look at each folder
        self._again: set[str] = set()  # folders where files that failed get another chance
        self._progress: dict[str, tuple[int, int]] = {}  # only while a folder is looked at
        self._saving = threading.Lock()
        self._thread = threading.Thread(target=self._loop, name="catalog", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def close(self) -> None:
        with self._work:
            self._closing = True
            self._work.notify_all()
        self.workers.close()
        if self._thread.is_alive():
            self._thread.join(timeout=10)

    # ---- the folders ----

    def folders(self) -> list[CatalogFolder]:
        with self.store.reading() as db:
            rows = db.execute(
                f"""SELECT f.id, f.path, f.home, f.looked_utc, f.problem,
                           count(*) FILTER (WHERE {SHOW["images"]}) AS images,
                           count(*) FILTER (WHERE {SHOW["others"]}) AS others,
                           count(*) FILTER (WHERE {SHOW["unusable"]}) AS unusable
                      FROM folder f LEFT JOIN entry e ON e.folder_id = f.id AND e.gone = 0
                     GROUP BY f.id ORDER BY f.home DESC, f.path"""  # noqa: S608
            ).fetchall()
        progress = dict(self._progress)
        return [
            CatalogFolder(
                **dict(row) | {"home": bool(row["home"])},
                looking=row["id"] in progress,
                done=progress.get(row["id"], (0, 0))[0],
                total=progress.get(row["id"], (0, 0))[1],
            )
            for row in rows
        ]

    @property
    def home(self) -> str | None:
        """Where imported images are saved, if the operator chose a folder for them."""
        try:
            row = self._home()
        except sqlite3.Error:  # the other screens must go on without the catalog
            log.exception("the catalog cannot be read")
            return None
        return row["path"] if row else None

    def away(self) -> str | None:
        """Why an import cannot be saved just now. Workflows wait until it can."""
        home = self.home
        return None if home is None or Path(home).is_dir() else HOME_AWAY

    def _home(self) -> sqlite3.Row | None:
        with self.store.reading() as db:
            return db.execute("SELECT * FROM folder WHERE home = 1").fetchone()

    def add_folder(self, path: Path, home: bool, apart: Path | None = None) -> None:
        """`apart` is the app's own folder, which cannot be catalogued."""
        try:
            path = path.resolve(strict=True)
            names = [name.lower() for name in os.listdir(path)]
        except OSError as error:
            raise JobProblem(AWAY) from error
        if is_product(names):
            raise JobProblem("This folder is one image. Choose the folder that holds the images.")
        if apart and _meet(path, apart.resolve()):
            raise JobProblem("The app keeps its own files there. Choose another folder.")
        with self.store.transaction() as db:
            for row in db.execute("SELECT * FROM folder").fetchall():
                if Path(row["path"]) == path:
                    raise JobProblem("This folder is in the catalog already.")
                if _meet(path, Path(row["path"])):
                    raise JobProblem(
                        f"This folder and {row['path']} lie in one another. "
                        "Take that one out of the catalog first."
                    )
            number = uuid.uuid4().hex
            db.execute("INSERT INTO folder (id, path) VALUES (?, ?)", (number, str(path)))
            if home:
                _make_home(db, number)
        self.look(number)

    def set_home(self, number: str) -> None:
        with self.store.transaction() as db:
            _known(db, number)
            _make_home(db, number)
        self._changed()

    def remove_folder(self, number: str) -> None:
        """Forgets a folder and what is in it. No file is touched."""
        with self.store.transaction() as db:
            db.execute("DELETE FROM folder WHERE id = ?", (number,))
        self._changed()

    def look(self, number: str) -> None:
        """Looks now, and tries again what could not be read before."""
        with self.store.transaction() as db:
            _known(db, number)
        with self._work:
            self._due[number] = 0
            self._again.add(number)
            self._work.notify_all()
        self._changed()

    # ---- searching ----

    def problem(self) -> str | None:
        """Why workflows cannot use it now."""
        with self.store.reading() as db:
            if db.execute("SELECT 1 FROM folder").fetchone():
                return None
        return "The catalog has no folder yet. Add one on the Catalog screen."

    def search(
        self,
        area: dict | None,
        satellites: Iterable[str],
        start: datetime | None,
        end: datetime | None,
        most_cloud: float = 100,
        added_after: datetime | None = None,
        with_folder: bool = True,
    ) -> list[CatalogImage]:
        """Every satellite image that fits, the oldest first.

        With `added_after` only those that came from outside since then: no moved file, and nothing
        that the app saved itself. `with_folder` tells whether what a folder held when it was added
        came with it.
        """
        wanted = list(satellites)
        if not wanted:
            return []
        tests = [(USABLE, ()), _one_of(wanted), _cloud(most_cloud)]
        tests += [("e.time_utc >= ?", (_text(start),))] if start else []
        tests += [("e.time_utc <= ?", (_text(end),))] if end else []
        if added_after:
            since = _text(added_after)
            tests += [("e.added_utc >= ?", (since,)), (FROM_OUTSIDE, (since,))]
            tests += [] if with_folder else [(NOT_AT_FIRST, ())]
        found = self._find(tests, area)[::-1]
        shares = dict(found)
        return [
            CatalogImage(
                id=row["id"],
                name=row["name"],
                satellite=row["satellite"],
                time_utc=row["time_utc"],
                cloud=row["cloud"],
                footprint=json.loads(row["footprint"]),
                covered=1.0 if (share := shares[row["number"]]) is None else share,
                in_library=False,
                added_utc=row["added_utc"],
            )
            for row in self._rows(found)
        ]

    def find(
        self, wanted: CatalogSearch, in_library: Callable[[sqlite3.Row], bool]
    ) -> CatalogFound:
        """What the screen lists."""
        tests = [(SHOW[wanted.show], ()), _cloud(wanted.most_cloud)]
        if wanted.satellites:
            tests.append(_one_of(wanted.satellites))
        for word in wanted.words.split():
            tests.append(("e.path LIKE ? ESCAPE '\\'", (f"%{_plain(word)}%",)))
        if wanted.start:
            tests.append(("e.time_utc >= ?", (wanted.start.isoformat(),)))
        if wanted.end and wanted.end < date.max:
            tests.append(("e.time_utc < ?", ((wanted.end + timedelta(days=1)).isoformat(),)))
        if wanted.start and wanted.end and wanted.end < wanted.start:
            raise JobProblem("The first date must be before the last date.")
        found = self._find(tests, wanted.area)
        shares = dict(found[:SHOWN])
        return CatalogFound(
            total=len(found),
            entries=[
                CatalogEntry(
                    id=row["id"],
                    path=row["path"],
                    name=row["name"],
                    kind=row["kind"],
                    satellite=row["satellite"],
                    time_utc=row["time_utc"],
                    cloud=row["cloud"],
                    footprint=json.loads(row["footprint"]) if row["footprint"] else None,
                    covered=shares[row["number"]],
                    megabytes=round(row["size_bytes"] / 1e6, 1),
                    problem=row["problem"],
                    in_library=in_library(row),
                )
                for row in self._rows(found[:SHOWN])
            ],
        )

    def _find(
        self, tests: list[tuple[str, Sequence]], area: dict | None
    ) -> list[tuple[int, float | None]]:
        """The numbers of what fits, the newest first, with the share of the area that each shows.

        Of several copies of one product only one is listed.
        """
        ring = _home_world(Polygon(_ring(area))) if area else None
        if ring:
            one = "(e.west <= ? AND e.east >= ? AND e.south <= ? AND e.north >= ?)"
            values = [v for w, s, e, n in _boxes(ring) for v in (e, w, n, s)]
            tests = [*tests, (f"({' OR '.join([one] * len(WORLDS))})", values)]
        with self.store.reading() as db:
            rows = db.execute(
                f"""SELECT e.number, e.checksum{", e.footprint, e.kind" if ring else ""}
                      FROM entry e
                     WHERE e.gone = 0 AND {" AND ".join(test for test, _ in tests)}
                     ORDER BY e.time_utc DESC, e.name, e.number""",  # noqa: S608
                [value for _, values in tests for value in values],
            ).fetchall()
        once = {row["checksum"] or row["number"]: row for row in reversed(rows)}
        rows = list(reversed(once.values()))
        if ring is None:
            return [(row["number"], None) for row in rows]
        shares = _covered(
            make_valid(ring), [(json.loads(row["footprint"]), row["kind"]) for row in rows]
        )
        return [
            (row["number"], share)
            for row, share in zip(rows, shares, strict=True)
            if share is not None
        ]

    def _rows(self, found: list[tuple[int, float | None]]) -> list[sqlite3.Row]:
        """All that is known of these, in the same order."""
        with self.store.reading() as db:
            rows = db.execute(
                "SELECT * FROM entry WHERE number IN (SELECT value FROM json_each(?))",
                (json.dumps([number for number, _ in found]),),
            ).fetchall()
        by_number = {row["number"]: row for row in rows}
        return [by_number[number] for number, _ in found if number in by_number]

    def fetch(self, number: str) -> Path:
        """A complete file or product folder on disk. If its drive is away, another copy will do."""
        with self.store.reading() as db:
            rows = db.execute(
                """SELECT e.*, f.path AS folder FROM entry e JOIN entry w ON w.id = ?
                     JOIN folder f ON f.id = e.folder_id
                    WHERE (e.id = w.id OR e.checksum = w.checksum) AND e.problem IS NULL
                    ORDER BY e.id <> w.id, e.gone, e.number""",
                (number,),
            ).fetchall()
        if not rows or rows[0]["id"] != number:
            raise JobProblem("This image is no longer in the catalog.")
        there = [row for row in rows if _there(Path(row["path"]), Path(row["folder"]))]
        for row in there:
            if _stamp(Path(row["path"]), None) == row["stamp"]:
                return Path(row["path"])
        name = rows[0]["name"]
        if there:  # another image may have taken its name
            self.look(there[0]["folder_id"])
            raise JobProblem(
                f"The files of {name} changed since the catalog read them. "
                "They are read again now. Try again in a minute."
            )
        raise JobProblem(
            f"The files of {name} are not in {Path(rows[0]['path']).parent} any more. "
            "Check that the drive is connected."
        )

    def reachable(self, number: str) -> bool:
        """Whether the folder that holds this image is there. Its drive may be away."""
        with self.store.reading() as db:
            row = db.execute(
                "SELECT f.path FROM entry e JOIN folder f ON f.id = e.folder_id WHERE e.id = ?",
                (number,),
            ).fetchone()
        return row is None or Path(row["path"]).is_dir()

    def added(self, number: str) -> str | None:
        """When it came, which is later if another image took its place."""
        with self.store.reading() as db:
            row = db.execute("SELECT added_utc FROM entry WHERE id = ?", (number,)).fetchone()
        return row and row["added_utc"]

    # ---- saving what is imported ----

    def keep(self, found: dict, move: bool) -> Path | None:
        """Saves an imported product in the home folder and lists it. None if there is no home.

        `found` is the worker's answer. With `move` the files are the app's own, so they need no
        copy on the same disk. What lies in a folder of the catalog already is not copied again.
        """
        with self._saving:
            if (home := self._home()) is None:
                return None
            source = _product(Path(found["path"]).resolve())
            stamp, size = _stamp(source, None), _size(source)
            if size is None:
                raise JobProblem(
                    f"The files of {source.name} are not there any more. "
                    "Check that the drive is connected."
                )
            if place := self._place_of(source):
                self._list(place, source, found, stamp, size[1])
                self._changed()
                return source
            if copy := self._copy_of(found["checksum"]):
                return copy
            try:
                target = self._save(Path(home["path"]), source, size, found, move)
            except OSError as error:
                log.warning("an image could not be saved: %s", type(error).__name__)
                raise JobProblem(
                    f"{source.name} could not be saved in the catalog folder. "
                    "Check that its drive is connected and not full, then try again."
                ) from error
            self._list(home["id"], target, found, _stamp(target, None), size[1], True)
        self._changed()
        return target

    def saved(self) -> set[str]:
        """The paths that the app itself filled. Workflows do not take them for new arrivals."""
        with self.store.reading() as db:
            return {row["path"] for row in db.execute("SELECT path FROM entry WHERE saved = 1")}

    def _place_of(self, path: Path) -> str | None:
        with self.store.reading() as db:
            rows = db.execute("SELECT id, path FROM folder").fetchall()
        return next((r["id"] for r in rows if path.is_relative_to(r["path"])), None)

    def _copy_of(self, checksum: str) -> Path | None:
        """The same product in the home folder, if it has been saved before."""
        with self.store.reading() as db:
            rows = db.execute(
                """SELECT e.path FROM entry e JOIN folder f ON f.id = e.folder_id
                    WHERE e.checksum = ? AND e.gone = 0 AND e.problem IS NULL AND f.home = 1""",
                (checksum,),
            ).fetchall()
        return next((Path(r["path"]) for r in rows if Path(r["path"]).exists()), None)

    @staticmethod
    def _save(home: Path, source: Path, size: tuple[int, int], found: dict, move: bool) -> Path:
        """It appears under its name only when it is complete. `size`: how many files and bytes."""
        if not home.is_dir():  # an unplugged drive must not become a folder on another one
            raise OSError("the home folder is away")
        place = home / SATELLITES[found["satellite"]] / found["time_utc"][:7]
        if _size(place / source.name) == size:
            return place / source.name  # it is there, and the catalog has not seen it yet
        if _has_link(source):
            raise JobProblem(
                f"{source.name} has a link to another folder in it, so it was not saved. "
                "Use a copy without the link."
            )
        if move and (target := _moved(home, source, place)):
            return target
        if size[1] + SPARE > shutil.disk_usage(home).free:
            raise OSError("the disk is nearly full")
        draft = home / f".incoming-{uuid.uuid4().hex}"
        draft.mkdir()
        try:
            copy = draft / source.name
            if source.is_dir():
                shutil.copytree(source, copy, symlinks=True)
            else:
                shutil.copy2(source, copy)
            if _size(copy) != size:
                raise OSError("the copy is not complete")
            place.mkdir(parents=True, exist_ok=True)
            target = _free(place / source.name)
            os.rename(copy, target)
        finally:
            shutil.rmtree(draft, ignore_errors=True)
        return target

    def _list(
        self, folder_id: str, path: Path, found: dict, stamp: str, size: int, saved: bool = False
    ) -> None:
        with self.store.transaction() as db:
            # The folder may have been taken out during a long copy. The saved image still counts.
            if db.execute("SELECT 1 FROM folder WHERE id = ?", (folder_id,)).fetchone():
                _put(db, folder_id, path, "product", found, stamp, size, saved)

    # ---- looking at the folders ----

    def _loop(self) -> None:
        while not self._closing:
            try:
                if (row := self._next()) is not None:
                    self._look_once(row)
                    continue
                with self._work:
                    if not self._closing and 0 not in self._due.values():
                        soonest = min(self._due.values(), default=time.monotonic() + EVERY_S)
                        self._work.wait(max(0.01, soonest - time.monotonic()))
            except Exception:  # such as a full disk. The catalog must go on when that is over
                log.exception("the catalog")
                with self._work:
                    self._work.wait_for(lambda: self._closing, AFTER_TROUBLE_S)

    def _look_once(self, row: sqlite3.Row) -> None:
        """Looks at one folder, and writes down how that went."""
        number = row["id"]
        with self._work:
            self._due[number] = time.monotonic() + EVERY_S
            again = number in self._again
            self._again.discard(number)
        self._tell(number, 0, 0)
        problem = None
        try:
            try:
                self._look(row, again)
            except JobProblem as error:
                problem = str(error)
            except Stopped:
                return
            except Exception as error:  # one bad folder must not end the catalog
                log.exception("a folder of the catalog")
                problem = f"Looking for new images did not work ({type(error).__name__})."
            with self.store.transaction() as db:
                db.execute(
                    """UPDATE folder SET problem = ?,
                              looked_utc = iif(?, looked_utc, ?),
                              first_utc = iif(?, first_utc, coalesce(first_utc, ?))
                        WHERE id = ?""",
                    (problem, *(problem is not None, now()) * 2, number),
                )
        finally:
            del self._progress[number]
            self._changed()

    def _next(self) -> sqlite3.Row | None:
        """The folder whose look is due, the longest waiting first."""
        with self.store.reading() as db:
            rows = db.execute("SELECT * FROM folder ORDER BY home DESC, path").fetchall()
        with self._work:
            known = {row["id"] for row in rows}
            self._due = {n: when for n, when in self._due.items() if n in known}
            due = [r for r in rows if self._due.get(r["id"], 0) <= time.monotonic()]
            return min(due, key=lambda r: self._due.get(r["id"], 0), default=None)

    def _look(self, row: sqlite3.Row, again: bool) -> None:
        number, place = row["id"], Path(row["path"])
        if row["home"]:
            _tidy(place)
        # What is known is read first. An import that is listed meanwhile would seem to be gone.
        with self.store.reading() as db:
            rows = db.execute(
                "SELECT path, stamp, gone, problem FROM entry WHERE folder_id = ?", (number,)
            ).fetchall()
        known = {r["path"]: r for r in rows}
        closed: list[Path] = []
        listed = {str(path): (path, kind) for path, kind in products_in(place, closed)}
        away = [
            (1, path)
            for path, r in known.items()
            if path not in listed
            and not r["gone"]
            and not any(Path(path).is_relative_to(one) for one in closed)  # nobody knows
        ]
        new = []
        for text, (path, kind) in listed.items():
            self._go_on()
            old = known.get(text)
            if (
                old is None
                or (again and old["problem"])
                or old["stamp"] != _stamp(path, old["problem"])
            ):
                new.append((path, kind))
            elif old["gone"]:
                away.append((0, text))
        if away:
            with self.store.transaction() as db:
                db.executemany("UPDATE entry SET gone = ? WHERE path = ?", away)
        if new:
            self._read_new(number, new)

    def _read_new(self, number: str, new: list[tuple[Path, Kind]]) -> None:
        """Reads what has been copied completely. The rest gets its turn soon."""
        self._tell(number, 0, len(new))
        before = {}
        for path, _ in new:
            self._go_on()
            before[path] = signature(path)
        with self._work:
            self._work.wait_for(lambda: self._closing, SETTLE_S)
        parts = [new[start : start + AT_ONCE] for start in range(0, len(new), AT_ONCE)]
        done = 0
        readers = ThreadPoolExecutor(READERS, "catalog-reader")
        try:
            answers = readers.map(lambda part: self._read(part, before), parts)
            for part, read in zip(parts, answers, strict=True):
                with self.store.transaction() as db:
                    _known(db, number)
                    for path, kind, found, stamp in read:
                        size = int(before[path].split()[1])
                        _put(db, number, path, kind, found, stamp, size)
                if len(read) < len(part):
                    with self._work:
                        soon = time.monotonic() + SETTLE_S
                        self._due[number] = min(self._due.get(number, soon), soon)
                done += len(part)
                self._tell(number, done, len(new))
        finally:
            readers.shutdown(cancel_futures=True)

    def _read(
        self, part: list[tuple[Path, Kind]], before: dict[Path, str]
    ) -> list[tuple[Path, Kind, dict, str]]:
        """Leaves out each file that changes before or while it is read."""
        self._go_on()
        ready = [(p, k) for p, k in part if _files(before[p]) and signature(p) == before[p]]
        stamps = {path: _stamp(path, None) for path, _ in ready}
        answers = self._ask(ready)
        read = []
        for path, kind in ready:
            if signature(path) != before[path]:
                continue
            found = answers.get(str(path), {})
            read.append((path, kind, found, before[path] if found.get("problem") else stamps[path]))
        return read

    def _ask(self, ready: list[tuple[Path, Kind]]) -> dict[str, dict]:
        """What the worker finds in these files. The service itself opens none (SEC-3)."""
        products = [path for path, kind in ready if kind == "product"]
        pictures = [p for p, kind in ready if kind == "picture" and p.suffix.lower() in PLACED]
        found = self.workers.inspect(products) if products else []
        placed = self.workers.inspect(pictures, "place") if pictures else []
        return {one["path"]: one for one in [*found, *placed]}

    def _tell(self, number: str, done: int, total: int) -> None:
        self._progress[number] = (done, total)
        self._changed()

    def _go_on(self) -> None:
        if self._closing:
            raise Stopped


def _open(path: Path) -> CatalogStore:
    """A damaged catalog must not keep the app from starting: it is made again from the folders."""
    try:
        store = CatalogStore(path)
        with store.reading() as db:
            if db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("the check found damage")
        return store
    except StoreError:
        raise
    except sqlite3.DatabaseError as error:
        if isinstance(error, sqlite3.OperationalError):  # locked, or the disk is full
            raise
        log.exception("the catalog is damaged and begins again")
        for end in ("-wal", "-shm"):
            path.with_name(path.name + end).unlink(missing_ok=True)
        os.replace(path, path.with_name(f"damaged-{uuid.uuid4().hex[:8]}.db"))
        return CatalogStore(path)


def _known(db: sqlite3.Connection, number: str) -> None:
    if not db.execute("SELECT 1 FROM folder WHERE id = ?", (number,)).fetchone():
        raise JobProblem("This folder is no longer in the catalog.")


def _make_home(db: sqlite3.Connection, number: str) -> None:
    db.execute("UPDATE folder SET home = 0 WHERE home = 1")
    db.execute("UPDATE folder SET home = 1 WHERE id = ?", (number,))


def _put(
    db: sqlite3.Connection,
    folder_id: str,
    path: Path,
    kind: Kind,
    found: dict,
    stamp: str,
    size: int,
    saved: bool = False,
) -> None:
    """Writes down what was read. A file seen before keeps its number.

    It also keeps its first day, unless it could not be used before or is another image now.
    Workflows ask for what came after a moment, and would miss it.
    """
    problem, footprint = found.get("problem"), found.get("footprint")
    box = Polygon(_corners(footprint, kind)).bounds if footprint else (None,) * 4
    values = {
        "id": uuid.uuid4().hex,
        "folder_id": folder_id,
        "path": str(path),
        "name": found.get("name") or path.name,
        "kind": kind,
        "footprint": json.dumps(footprint) if footprint else None,
        "size_bytes": size,
        "stamp": stamp,
        "problem": problem,
        "saved": saved,
        "added_utc": now(),
        **dict(zip(("west", "south", "east", "north"), box, strict=True)),
        **{
            name: found.get(name)
            for name in ("satellite", "product_type", "time_utc", "orbit_direction", "cloud",
                         "checksum")
        },
    }  # fmt: skip
    names = list(values)
    kept = ", ".join(
        f"{n} = excluded.{n}" for n in names if n not in ("id", "path", "saved", "added_utc")
    )
    db.execute(
        f"""INSERT INTO entry ({", ".join(names)}) VALUES ({", ".join(":" + n for n in names)})
            ON CONFLICT (path) DO UPDATE SET {kept}, gone = 0, saved = max(saved, excluded.saved),
                added_utc = CASE WHEN problem IS NULL AND checksum IS excluded.checksum
                                 THEN added_utc ELSE excluded.added_utc END""",  # noqa: S608
        values,
    )


def _stamp(path: Path, problem: str | None) -> str:
    """Changes when a file is replaced. Only after a problem it looks at each file of a folder."""
    if problem:
        return signature(path)
    try:
        about = path.stat()
    except OSError:
        return ""
    return f"{about.st_size} {about.st_mtime_ns}"


def _there(path: Path, folder: Path) -> bool:
    """Follows no link that was put there since the look, because it may lead to a network."""
    steps = [path, *path.parents]
    for one in reversed(steps[: steps.index(folder)]):
        if one.is_symlink() or one.is_junction():
            return False
    return path.exists()


def _files(signed: str) -> int:
    """How many files a signature stands for."""
    return int(signed.split()[0]) if signed else 0


def _size(path: Path) -> tuple[int, int] | None:
    """How many files and bytes. None if there is nothing."""
    signed = signature(path)
    return (_files(signed), int(signed.split()[1])) if _files(signed) else None


def _has_link(path: Path) -> bool:
    """A link could bring files from anywhere into a folder that others can read."""
    for place, folders, files in os.walk(path):
        for name in (*folders, *files):
            if (one := Path(place, name)).is_symlink() or one.is_junction():
                return True
    return path.is_symlink() or path.is_junction()


def _product(path: Path) -> Path:
    """The product itself, if it lies alone in a folder that an unpacking program made."""
    if not path.is_dir() or is_product([name.lower() for name in os.listdir(path)]):
        return path
    inside = [one for one, kind in products_in(path) if kind == "product" and one.is_dir()]
    return inside[0] if len(inside) == 1 else path


def _moved(home: Path, source: Path, place: Path) -> Path | None:
    """Moves files of the app. None if that needs a copy, because they lie on another disk.

    One step puts them in their place, so the only copy is never in between.
    """
    try:
        if source.stat().st_dev != home.stat().st_dev:
            return None
        place.mkdir(parents=True, exist_ok=True)
        target = _free(place / source.name)
        os.rename(source, target)
    except OSError:
        return None
    return target


def _free(path: Path) -> Path:
    """This name, or one with a number if another file has it."""
    for number in range(1, 1000):
        end = f" ({number})" if number > 1 else ""
        stem, dot, ending = path.name.partition(".")
        if not os.path.lexists(one := path.with_name(f"{stem}{end}{dot}{ending}")):
            return one
    raise OSError("no free name")


def _tidy(home: Path) -> None:
    """Removes copies that were cut short, by this computer or another one."""
    for draft in home.glob(".incoming-*"):
        try:
            old = time.time() - draft.stat().st_mtime > LEFT_OVER_S
        except OSError:
            continue
        if old and DRAFT.fullmatch(draft.name) and not draft.is_symlink():
            shutil.rmtree(draft, ignore_errors=True)


def _meet(one: Path, other: Path) -> bool:
    return one.is_relative_to(other) or other.is_relative_to(one)


# ---- places. An outline that crosses the date line goes on beyond 180 degrees ----


def _corners(footprint: dict, kind: Kind) -> list[tuple[float, float]]:
    """A satellite image is never half as wide as the world, but another picture may be."""
    ring = [(x, y) for x, y in footprint["coordinates"][0]]
    xs = [x for x, _ in ring]
    if kind == "product" and max(xs) - min(xs) > 180:
        return [(x + 360 if x < 0 else x, y) for x, y in ring]
    return ring


def _home_world(ring: Polygon) -> Polygon:
    """The map repeats the world, so an area may be drawn beside the first one."""
    west = ring.bounds[0]
    return translate(ring, (west + 180) % 360 - 180 - west)


def _boxes(ring: Polygon) -> list[tuple[float, float, float, float]]:
    west, south, east, north = ring.bounds
    return [(west + by, south, east + by, north) for by in WORLDS]


def _covered(ring: Polygon, footprints: list[tuple[dict, Kind]]) -> list[float | None]:
    """The share of the area that each image covers. None if it lies elsewhere."""
    if not footprints:
        return []
    images = np.array([Polygon(_corners(*one)) for one in footprints], dtype=object)
    wrong = ~shapely.is_valid(images)
    images[wrong] = shapely.make_valid(images[wrong])
    shared = sum(shapely.area(shapely.intersection(images, translate(ring, by))) for by in WORLDS)
    least = np.minimum(ring.area, shapely.area(images)) * TOUCHES
    share = np.minimum(1.0, shared / ring.area)
    return [
        round(float(part), 3) if there else None
        for part, there in zip(share, shared > least, strict=True)
    ]


# ---- the words of a question to the database ----


def _one_of(satellites: Sequence[str]) -> tuple[str, Sequence]:
    return f"e.satellite IN ({', '.join('?' * len(satellites))})", list(satellites)


def _cloud(most: float) -> tuple[str, Sequence]:
    """What does not state its cloud always fits, as radar does."""
    return "(e.cloud IS NULL OR e.cloud <= ?)", (most,)


def _plain(word: str) -> str:
    return re.sub(r"([%_\\])", r"\\\1", word)


def _text(moment: datetime) -> str:
    """A moment without a zone is meant as UTC, as everywhere in the app."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
