"""Which algorithm the library uses.

Plug-ins are found only in the folder that came with the app, because they run code. The library
remembers what its algorithm was called and what it finds, so that results can still be shown
where that plug-in is not installed.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from visint_contracts.plugin import Detector, Plugin, find_plugins

from . import language
from .problems import JobProblem
from .store import Store

NAMES = {"S1": "Sentinel-1", "S2": "Sentinel-2", "L8": "Landsat 8", "L9": "Landsat 9"}


class Plugins:
    def __init__(self, store: Store, folder: Path, changed: Callable[[], None]) -> None:
        self.store, self.folder, self._changed = store, folder, changed
        self.installed, self.problems = find_plugins(folder)
        with store.transaction() as db:
            row = db.execute("SELECT about FROM plugin").fetchone()
        # Nothing chosen: the first one, until there is a run. Then it is kept.
        self._kept = Plugin.model_validate_json(row["about"]) if row else None
        language.teach(self.now)

    @property
    def now(self) -> Plugin | None:
        """What the library's results are about, whether or not it is installed."""
        if self._kept is None:
            return next(iter(self.installed.values()), None)
        return self.installed.get(self._kept.name, self._kept)

    @property
    def ready(self) -> bool:
        return (now := self.now) is not None and now.name in self.installed

    def path(self) -> Path:
        """The folder of the algorithm, for the worker."""
        if (now := self.now) is None:
            raise JobProblem("No algorithm is installed.")
        if not self.ready:
            raise JobProblem(f"The algorithm {now.name} of this library is not installed.")
        return self.folder / now.name

    def detector(self, satellite: str) -> Detector | None:
        return self.now.detector(satellite) if self.now else None

    def needed(self, satellite: str) -> Detector:
        if found := self.detector(satellite):
            return found
        if self.now is None:
            raise JobProblem("No algorithm is installed.")
        reads = [NAMES[s] for d in self.now.detectors for s in d.satellites]
        raise JobProblem(
            f"The algorithm in use cannot read {NAMES[satellite]} images. "
            f"It reads {', '.join(reads)}."
        )

    @property
    def locked(self) -> bool:
        """Results of two algorithms in one library could not be told apart."""
        with self.store.transaction() as db:
            return bool(
                db.execute("SELECT 1 FROM job UNION ALL SELECT 1 FROM detection LIMIT 1").fetchone()
            )

    def choose(self, name: str) -> None:
        if name not in self.installed:
            raise JobProblem("This algorithm is not installed.")
        if self.locked and (self.now is None or name != self.now.name):
            raise JobProblem(
                "This library already has results. Start another library for another algorithm."
            )
        self.keep(self.installed[name])
        self._changed()

    def keep(self, plugin: Plugin | None = None) -> None:
        """Writes down which one is in use. Called at each new run."""
        plugin = plugin or self.now
        with self.store.transaction() as db:
            db.execute("DELETE FROM plugin")
            db.execute(
                "INSERT INTO plugin (name, about) VALUES (?, ?)",
                (plugin.name, plugin.model_dump_json()),
            )
        self._kept = plugin
        language.teach(plugin)
