"""What a shared server adds to the web API, and who may use which part of it."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, Query, Request, Response
from fastapi.responses import FileResponse
from visint_contracts.api import (
    Fetch,
    Language,
    Me,
    NewPerson,
    Person,
    PersonalLink,
    Role,
    RoleChange,
    SaveAs,
    ServerFolder,
)

from . import pdf
from .exchange import Exchange
from .people import PERSON, People
from .problems import JobProblem
from .security import TAKE, page_address

# A report holds its pictures and its styles, and no program. It cannot use the app.
REPORT_POLICY = "sandbox allow-modals; default-src 'none'; img-src data:; style-src 'unsafe-inline'"

# Only the app of one operator has a window of the system, or a browser on the same computer.
LOCAL = {
    ("POST", "/api/choose"),
    ("POST", "/api/insights/report/{name}"),
}
SHARED = {
    ("GET", "/api/people"),
    ("POST", "/api/people"),
    ("POST", "/api/people/{number}/link"),
    ("PUT", "/api/people/{number}/role"),
    ("DELETE", "/api/people/{number}"),
    ("GET", "/api/server-files"),
    ("POST", "/api/save-as"),
    ("PUT", "/api/uploads/{name}"),
    ("POST", "/api/fetch"),
    ("GET", "/api/take/{number}"),
}
# What counts for everyone, costs much, or makes the server ask another one.
ADMINISTRATOR = {
    ("GET", "/api/people"),
    ("POST", "/api/people"),
    ("POST", "/api/people/{number}/link"),
    ("PUT", "/api/people/{number}/role"),
    ("DELETE", "/api/people/{number}"),
    ("POST", "/api/close"),
    ("POST", "/api/backup"),
    ("POST", "/api/restore"),
    ("POST", "/api/training"),
    ("POST", "/api/detectors/training"),
    ("DELETE", "/api/detectors/training"),
    ("PUT", "/api/detectors/in-use"),
    ("PUT", "/api/algorithms"),
    ("POST", "/api/self-test"),
    ("POST", "/api/support"),
    ("PUT", "/api/extra-shapefiles"),
    ("PUT", "/api/processor"),
    ("PUT", "/api/online"),
    ("POST", "/api/catalog/folders"),
    ("PUT", "/api/catalog/folders/{folder_id}/home"),
    ("DELETE", "/api/catalog/folders/{folder_id}"),
    ("POST", "/api/sources/look"),
    ("POST", "/api/sources"),
    ("POST", "/api/sources/folder"),
    ("DELETE", "/api/sources/{number}"),
    ("POST", "/api/orthophotos"),
    ("DELETE", "/api/orthophotos/{number}"),
}
# What every person may change. A new part of the API must be put in one of the lists, or nobody
# on a shared server can use it.
MEMBER = {
    ("PUT", "/api/language"),
    ("POST", "/api/search"),
    ("POST", "/api/downloads"),
    ("DELETE", "/api/downloads/{number}"),
    ("POST", "/api/area"),
    ("POST", "/api/ais/look"),
    ("POST", "/api/ais"),
    ("DELETE", "/api/ais/{layer_id}"),
    ("PUT", "/api/targets/{target_id}/ais"),
    ("POST", "/api/images"),
    ("DELETE", "/api/images/{image_id}"),
    ("POST", "/api/drops"),
    ("PUT", "/api/drops/{batch}/{name:path}"),
    ("POST", "/api/drops/{batch}"),
    ("POST", "/api/catalog/folders/{folder_id}/look"),
    ("POST", "/api/catalog/search"),
    ("POST", "/api/catalog/import"),
    ("POST", "/api/jobs"),
    ("POST", "/api/registrations"),
    ("DELETE", "/api/registrations/{image_id}"),
    ("POST", "/api/jobs/{job_id}/{action}"),
    ("PUT", "/api/jobs/{job_id}/place"),
    ("DELETE", "/api/jobs/{job_id}"),
    ("PUT", "/api/images/group"),
    ("PUT", "/api/groups/{group_id}"),
    ("DELETE", "/api/groups/{group_id}"),
    ("POST", "/api/workflows"),
    ("POST", "/api/workflows/preview"),
    ("PUT", "/api/workflows/{group_id}"),
    ("POST", "/api/workflows/{group_id}/{action}"),
    ("DELETE", "/api/workflows/{group_id}"),
    ("PATCH", "/api/targets/{target_id}"),
    ("POST", "/api/targets"),
    ("PATCH", "/api/targets"),
    ("PUT", "/api/targets/motion"),
    ("PUT", "/api/targets/motion/before"),
    ("PUT", "/api/images/{image_id}/cutoff"),
    ("POST", "/api/targets/{target_id}/fixed"),
    ("POST", "/api/chat"),
    ("POST", "/api/insights"),
    ("POST", "/api/insights/report"),
    ("POST", "/api/insights/report/{name}/pdf"),
    ("POST", "/api/sources/{number}/check"),
    ("POST", "/api/save-as"),
    ("PUT", "/api/uploads/{name}"),
    ("POST", "/api/fetch"),
}


@dataclass(frozen=True)
class Shared:
    """What makes a server out of the app of one operator."""

    people: People
    exchange: Exchange
    hosts: Sequence[str]
    language: Language

    def address(self, secret: str) -> str:
        return page_address(f"https://{self.hosts[0]}", secret)


def may(shared: Shared | None) -> Callable[[Request], None]:
    """Refuses what this installation does not have, or what this person may not do."""

    def check(request: Request) -> None:
        part = request.method, request.scope["route"].path
        if part in (SHARED if shared is None else LOCAL):
            raise JobProblem("This installation of the app does not offer that.")
        if shared is None or (part[0] in ("GET", "HEAD") and part not in ADMINISTRATOR):
            return
        if part in ADMINISTRATOR:
            person = PERSON.get()
            if person is None or person.role != "administrator":
                raise JobProblem("Only an administrator can do this.")
        elif part not in MEMBER:
            raise JobProblem("This installation of the app does not offer that.")

    return check


def me() -> Me | None:
    if (person := PERSON.get()) is None:
        return None
    return Me(
        name=person.name,
        administrator=person.role == "administrator",
        makes_pdf=bool(pdf.browsers()),
    )


def add_routes(
    app: FastAPI,
    shared: Shared | None,
    files_of: Callable[[str], list[Path]],
    report_page: Callable[[str], Path],
    receive: Callable[[Request, Path], Awaitable[None]],
    problems: dict[int | str, dict[str, Any]],
) -> None:
    """`files_of` tells the shapefiles of an image, and `report_page` where a report lies."""

    def server() -> Shared:
        if shared is None:  # `may` has refused already
            raise JobProblem("This installation of the app does not offer that.")
        return shared

    @app.get("/api/people", responses=problems)
    def everyone() -> list[Person]:
        return server().people.all()

    @app.post("/api/people", responses=problems)
    def add_person(request: NewPerson) -> PersonalLink:
        person, secret = server().people.add(request.name, request.role)
        return PersonalLink(name=person.name, address=server().address(secret))

    @app.post("/api/people/{number}/link", responses=problems)
    def new_link(number: str) -> PersonalLink:
        """The person's link before stops working."""
        person, secret = server().people.new_link(number)
        return PersonalLink(name=person.name, address=server().address(secret))

    @app.put("/api/people/{number}/role", status_code=204, responses=problems)
    def change_role(number: str, request: RoleChange) -> None:
        role: Role = request.role
        server().people.set_role(number, role)

    @app.delete("/api/people/{number}", status_code=204, responses=problems)
    def remove_person(number: str) -> None:
        """Takes the link away. What the person decided stays, with the name."""
        server().people.remove(number)

    @app.get("/api/server-files", responses=problems)
    def server_files(
        path: Annotated[str | None, Query(max_length=4000)] = None,
    ) -> ServerFolder:
        """The folders of the server that the administrator opened for everyone."""
        return server().exchange.look(path)

    @app.post("/api/save-as", responses=problems)
    def save_as(request: SaveAs) -> str:
        """A place for a file that the server writes next and the page then fetches."""
        return str(server().exchange.new(request.kind))

    @app.put("/api/uploads/{name}", responses=problems)
    async def upload(name: str, request: Request) -> str:
        """Takes one file from the computer of the person. Answers where it lies for a day."""
        path = await asyncio.to_thread(server().exchange.place, name)
        await receive(request, path)
        return str(path)

    @app.post("/api/fetch", responses=problems)
    def fetch(request: Fetch) -> str:
        """Prepares a download, and answers with its address, which works for some minutes."""
        exchange = server().exchange
        if request.path is not None:
            path = exchange.packed(exchange.fresh(request.path))
        elif request.shapefile_of is not None:
            files = files_of(request.shapefile_of)
            if not files:
                raise JobProblem("There is no shapefile of this image yet.")
            path = exchange.pack(f"{files[0].stem}.zip", ((one, one.name) for one in files))
        elif request.report is not None:
            page = report_page(request.report)
            path = page if request.to_read else exchange.packed(page.parent)
        else:
            raise JobProblem("This file is not there any more.")
        return TAKE + exchange.ticket(path, request.to_read and request.report is not None)

    @app.get("/api/take/{number}", response_class=Response, responses=problems)
    def take(number: str) -> Response:
        ticket = server().exchange.take(number)
        if ticket is None:
            return Response(status_code=404)
        headers = {"cache-control": "no-store"}
        if ticket.to_read:
            headers["content-security-policy"] = REPORT_POLICY
            return FileResponse(ticket.path, media_type="text/html", headers=headers)
        return FileResponse(
            ticket.path,
            media_type="application/octet-stream",
            filename=ticket.path.name,
            headers=headers,
        )
