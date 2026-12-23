"""The web API that the interface talks to.

Image import and the status call work now. Jobs, ships and AIS follow the records
in shipdet_contracts.api and arrive with their phase of the plan.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from shipdet_contracts.api import Image, ImportRequest, ImportResult, Problem, Status
from shipdet_worker.products import Product, ProductError, recognise
from shipdet_worker.scenes import footprint

from .security import LocalOnly
from .store import Store


def fingerprint(path: Path) -> str:
    """Tells products apart by their file names and sizes, without reading gigabytes."""
    files = [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())
    root = path.parent if path.is_file() else path
    listing = "\n".join(f"{f.relative_to(root).as_posix()} {f.stat().st_size}" for f in files)
    return hashlib.sha256(listing.encode()).hexdigest()


def _record(row: sqlite3.Row) -> Image:
    return Image(
        id=row["id"],
        name=row["name"],
        satellite=row["satellite"],
        product_type=row["product_type"],
        time_utc=row["time_utc"],
        footprint=json.loads(row["footprint"]),
        state="new",
        ships=0,
        to_review=0,
    )


class Library:
    def __init__(self, store: Store) -> None:
        self.store = store

    def images(self) -> list[Image]:
        with self.store.transaction() as db:
            return [_record(r) for r in db.execute("SELECT * FROM image ORDER BY time_utc DESC")]

    def add(self, path: Path) -> ImportResult:
        """Recognises and registers one product. The file itself is never changed (IMP-6)."""
        try:
            if not path.exists():
                raise ProductError(f"{path.name} was not found. Check that the drive is connected.")
            product = recognise(path)
            outline = footprint(product)
            checksum = fingerprint(path)
        except ProductError as error:
            return ImportResult(path=str(path), problem=str(error))
        except OSError:
            return ImportResult(
                path=str(path), problem=f"{path.name} cannot be read. Copy it again."
            )
        with self.store.transaction() as db:
            row = db.execute(
                "SELECT * FROM image WHERE checksum = ? OR (name = ? AND satellite = ?)",
                (checksum, product.name, product.satellite),
            ).fetchone()
            if row:
                return ImportResult(path=str(path), image=_record(row), already_added=True)
            number = uuid.uuid4().hex
            self._insert(db, number, product, outline, checksum, path)
            row = db.execute("SELECT * FROM image WHERE id = ?", (number,)).fetchone()
            return ImportResult(path=str(path), image=_record(row))

    @staticmethod
    def _insert(
        db: sqlite3.Connection,
        number: str,
        product: Product,
        outline: dict,
        checksum: str,
        path: Path,
    ) -> None:
        db.execute(
            """INSERT INTO image (id, checksum, name, satellite, product_type, time_utc,
                                  orbit_direction, footprint, path, in_library, added_utc)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)""",
            (
                number,
                checksum,
                product.name,
                product.satellite,
                product.product_type,
                product.time.strftime("%Y-%m-%dT%H:%M:%SZ"),
                product.orbit_direction,
                json.dumps(outline),
                str(path.resolve()),
                datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            ),
        )


def create_app(
    folder: Path,
    secret: str,
    port: int,
    processor: Callable[[], str] = lambda: "Not tested yet.",
    air_gapped: bool = True,
) -> FastAPI:
    # No interactive documentation: that page loads files from the internet.
    app = FastAPI(title="Ship detection", version="1", docs_url=None, redoc_url=None)
    library = Library(Store(folder / "library.db"))
    problems: dict[int | str, dict] = {403: {"model": Problem}, 500: {"model": Problem}}

    @app.exception_handler(Exception)
    async def failed(_: Request, error: Exception) -> JSONResponse:
        problem = Problem(
            message="Something went wrong. Try again, and send the log if it happens twice.",
            details=type(error).__name__,
        )
        return JSONResponse(problem.model_dump(), status_code=500)

    @app.get("/api/status", responses=problems)
    def status() -> Status:
        return Status(
            version=version("ship-detection"),
            air_gapped=air_gapped,
            processor=processor(),
            free_disk_gb=round(shutil.disk_usage(folder).free / 1e9, 1),
        )

    @app.get("/api/images", responses=problems)
    def images() -> list[Image]:
        return library.images()

    @app.post("/api/images", responses=problems)
    def add_images(request: ImportRequest) -> list[ImportResult]:
        return [library.add(Path(path)) for path in request.paths]

    app.add_middleware(LocalOnly, secret=secret, port=port)
    return app
