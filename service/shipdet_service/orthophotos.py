"""The operator's own pictures under everything else on the map (MAP-3)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path

from shipdet_contracts.api import Orthophoto

from .jobs import JobProblem
from .processes import QUIET, WORKER


class Orthophotos:
    def __init__(
        self, folder: Path, changed: Callable[[], None], worker: Sequence[str] = WORKER
    ) -> None:
        self.folder, self._changed, self.worker = folder, changed, tuple(worker)
        folder.mkdir(parents=True, exist_ok=True)
        for left in folder.glob(".*"):
            shutil.rmtree(left, ignore_errors=True)  # cut short by a crash

    def all(self) -> list[Orthophoto]:
        found = []
        for path in self.folder.glob("*/about.json"):
            found.append(Orthophoto.model_validate_json(path.read_text("utf-8")))
        return sorted(found, key=lambda o: o.name.lower())

    def picture(self, number: str) -> Path | None:
        path = self.folder / number / "picture.tif"
        return path if re.fullmatch(r"[0-9a-f]{32}", number) and path.is_file() else None

    def add(self, path: Path) -> None:
        """Makes a copy for the map. The operator's file is only read."""
        number = uuid.uuid4().hex
        draft = self.folder / f".{number}"
        draft.mkdir()
        try:
            done = subprocess.run(  # noqa: S603
                [*self.worker, "orthophoto", str(path), str(draft)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                check=False,
                **QUIET,
            )
            answer = json.loads(done.stdout or "{}")
            if done.returncode or "bounds" not in answer:
                raise JobProblem(
                    answer.get("problem")
                    or f"{path.name} could not be used. Export it again as a GeoTIFF."
                )
            about = Orthophoto(id=number, name=path.stem, bounds=answer["bounds"])
            (draft / "about.json").write_text(about.model_dump_json(), "utf-8")
            draft.rename(self.folder / number)
        finally:
            shutil.rmtree(draft, ignore_errors=True)
        self._changed()

    def remove(self, number: str) -> None:
        if self.picture(number):
            shutil.rmtree(self.folder / number, ignore_errors=True)
            self._changed()
