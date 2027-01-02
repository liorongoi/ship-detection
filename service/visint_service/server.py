"""The app as a server for several people: python -m visint_service.server --folder DATA COMMAND

One process holds the libraries and the only queue for the graphics card. People open it in their
browsers over HTTPS, each with a personal link. It needs no administrator rights: it listens on a
port above 1024, and everything it writes is in one folder that only its own user can read.
"""

from __future__ import annotations

import argparse
import ipaddress
import logging
import os
import re
import socket
import ssl
import sys
import threading
from collections.abc import Sequence
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Annotated

import uvicorn
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from visint_contracts.api import Language

from . import certificate
from .app import Service
from .exchange import Exchange
from .host import Host
from .main import PLUGINS, _claim, _keep_log, _Server
from .people import People
from .problems import JobProblem
from .security import audit, note
from .shared import Shared
from .store import StoreError

SETTINGS = "server.json"
LABEL = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
HOST_NAME = re.compile(rf"(?=.{{1,253}}$){LABEL}(\.{LABEL})*")
CARD = r"[0-9]{1,2}|(GPU|MIG)-[0-9a-fA-F-]{36}"  # as nvidia-smi names them
MOST_CONNECTIONS = 1000


def own_names() -> list[str]:
    """What this computer calls itself, the best for an address first."""
    names = [name.lower() for name in (socket.getfqdn(), socket.gethostname())]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as line:
        try:
            line.connect(("192.0.2.1", 9))  # sends nothing, and only finds the own address
            names.append(line.getsockname()[0])
        except OSError:
            pass  # no network
    usable = [n for n in names if HOST_NAME.fullmatch(n) and not n.startswith("localhost")]
    return list(dict.fromkeys(usable)) or ["localhost"]


class Settings(BaseModel):
    """`server.json` in the data folder. `set` writes it and checks it."""

    model_config = ConfigDict(extra="forbid")

    listen: str = "0.0.0.0"  # noqa: S104 - it is there to be reached, and lets in only known people
    port: Annotated[int, Field(ge=1024, le=65535)] = 8443
    names: list[str] = Field(default_factory=own_names, min_length=1, max_length=20)
    images: Annotated[list[Path], Field(max_length=50)] = []
    certificate: Path | None = None
    key: Path | None = None
    language: Language = "en"
    card: Annotated[str, Field(pattern=rf"^({CARD})$")] | None = None
    may_go_online: bool = False
    map_servers: Annotated[list[str], Field(max_length=50)] = []
    chat: bool = True

    @field_validator("listen")
    @classmethod
    def _an_address(cls, value: str) -> str:
        return str(ipaddress.ip_address(value))

    @field_validator("names")
    @classmethod
    def _host_names(cls, values: list[str]) -> list[str]:
        found = []
        for value in values:
            value = value.strip().lower()
            try:
                found.append(str(ipaddress.IPv4Address(value)))
            except ValueError:
                if not HOST_NAME.fullmatch(value):
                    raise ValueError(f"{value!r} is no name of a computer") from None
                found.append(value)
        return list(dict.fromkeys(found))

    @field_validator("map_servers")
    @classmethod
    def _servers(cls, values: list[str]) -> list[str]:
        for value in values:
            if not re.fullmatch(rf"{LABEL}(\.{LABEL})*(:[0-9]{{1,5}})?", value.lower()):
                raise ValueError(f"{value!r} is no name or address with a port")
        return values

    def hosts(self) -> list[str]:
        """What may stand in the address bar. The first is used for the personal links."""
        names = dict.fromkeys((*self.names, "localhost", "127.0.0.1"))
        return [f"{name}:{self.port}" for name in names]


def read(folder: Path) -> Settings:
    try:
        return Settings.model_validate_json((folder / SETTINGS).read_text("utf-8"))
    except FileNotFoundError:
        return Settings()
    except (OSError, ValidationError) as error:
        sys.exit(f"{folder / SETTINGS} cannot be used:\n{error}")


def write(folder: Path, settings: Settings) -> None:
    draft = folder / f"{SETTINGS}.new"
    draft.write_text(settings.model_dump_json(indent=2) + "\n", "utf-8")
    draft.chmod(0o600)
    draft.replace(folder / SETTINGS)


def faults(folder: Path, program: Path, settings: Settings) -> list[str]:
    """What would keep the server from working, or make it unsafe."""
    found = []
    for root in settings.images:
        if not root.is_absolute() or not root.is_dir():
            found.append(f"{root} is not a folder of this server.")
            continue
        for ours in (folder, program):
            real, own = root.resolve(), ours.resolve()
            if real.is_relative_to(own) or own.is_relative_to(real):
                # People could otherwise read the key, or write beside the algorithms.
                found.append(f"{root} may not hold the app's own folder {own}, or be in it.")
    if (settings.certificate is None) != (settings.key is None):
        found.append("Give both the certificate and its key, or neither.")
    elif settings.certificate and settings.key:
        try:
            ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(
                settings.certificate, settings.key, password=""
            )
        except (OSError, ValueError) as error:
            found.append(f"The certificate and its key do not fit or cannot be read: {error}")
    return found


def sealed_with(folder: Path, settings: Settings) -> Path | None:
    """The certificate that the server uses, if there is one yet."""
    found = settings.certificate or folder / "certificate" / "certificate.pem"
    return found if found.is_file() else None


def _keep_audit(folder: Path) -> None:
    """Who changed what. Kept longer than the errors, and apart from them."""
    file = RotatingFileHandler(
        folder / "audit.log", maxBytes=10_000_000, backupCount=10, encoding="utf-8"
    )
    file.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    audit.handlers[:] = [file]
    audit.propagate = False
    audit.setLevel(logging.INFO)


def run(folder: Path, program: Path, settings: Settings) -> bool:
    """Until it is stopped. True if it shall begin again, as after a restored backup."""
    if wrong := faults(folder, program, settings):
        sys.exit("\n".join(wrong))
    if settings.card:
        # For every program that this one starts. The numbers are those of nvidia-smi.
        os.environ |= {"CUDA_DEVICE_ORDER": "PCI_BUS_ID", "CUDA_VISIBLE_DEVICES": settings.card}
    _keep_log(folder)
    _keep_audit(folder)
    claim = _claim(folder)
    if claim is None:
        sys.exit("The server runs already.")
    with claim, socket.socket(_family(settings.listen)) as listener:
        # A restart must not wait for connections of the run before.
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((settings.listen, settings.port))
        except OSError as error:
            sys.exit(f"Port {settings.port} cannot be used: {error.strerror}. Set another one.")
        listener.listen(256)
        if settings.certificate and settings.key:
            sealed, key = settings.certificate, settings.key
        else:
            sealed, key = certificate.own(folder / "certificate", settings.names)
        shared = Shared(
            People(folder),
            Exchange(folder / "exchange", settings.images),
            settings.hosts(),
            settings.language,
        )
        chat = program / "chat"

        def make(library: Path, algorithm: str) -> Service:
            return Service(
                library,
                _plugins(program),
                program / "area",
                may_go_online=settings.may_go_online,
                chat=chat if settings.chat and chat.is_dir() else None,
                algorithm=algorithm,
                catalog=folder / "catalog",
                map_servers=settings.map_servers,
            )

        beside = Path(__file__).parent / "interface"
        app = Host(folder, _plugins(program), make, "", settings.port, beside, shared)
        server = _Server(
            uvicorn.Config(
                app,
                log_config=None,
                server_header=False,
                proxy_headers=False,  # nobody may tell us another address than their own
                timeout_graceful_shutdown=3,
                limit_concurrency=MOST_CONNECTIONS,
                ssl_certfile=sealed,
                ssl_keyfile=key,
            )
        )
        again = False

        def finish() -> None:
            nonlocal again
            again = True
            server.finish()

        app.on_close(finish)
        note("server started", address=f"{settings.listen}:{settings.port}")
        print(f"https://{settings.hosts()[0]}", flush=True)
        ended = threading.Event()
        threading.Thread(target=_tidy, args=(shared.exchange, ended), daemon=True).start()
        server.run(sockets=[listener])
        ended.set()
        note("server stopped")
        return again


def _tidy(exchange: Exchange, ended: threading.Event) -> None:
    while not ended.wait(3600):
        exchange.tidy()


def _family(address: str) -> socket.AddressFamily:
    return socket.AF_INET6 if ":" in address else socket.AF_INET


def _plugins(program: Path) -> Path:
    found = program / "plugins"
    return found if found.is_dir() else PLUGINS


def answers(folder: Path, settings: Settings) -> bool:
    """Whether our own server answers on its port, and no other program."""
    sealed = sealed_with(folder, settings)
    if sealed is None:
        return False
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False  # it is compared with the very certificate instead
    context.verify_mode = ssl.CERT_NONE
    here = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(settings.listen, settings.listen)  # noqa: S104
    try:
        with (
            socket.create_connection((here, settings.port), timeout=5) as line,
            context.wrap_socket(line) as safe,
        ):
            if safe.getpeercert(binary_form=True) != certificate.first_of(sealed):
                return False
            host = settings.hosts()[0]
            safe.sendall(f"GET / HTTP/1.1\r\nhost: {host}\r\nconnection: close\r\n\r\n".encode())
            return safe.recv(9) == b"HTTP/1.1 "
    except OSError:
        return False


def _person(args: argparse.Namespace, folder: Path, settings: Settings) -> None:
    people = People(folder)
    _keep_audit(folder)
    if args.what == "list":
        for one in people.all():
            print(f"{one.name}\t{one.role}\t{one.seen_utc or 'has not come in yet'}")
        return
    if args.what == "remove":
        people.remove(people.named(args.name).id)
        note("person removed on the server", who=args.name)
        print(f"{args.name} can no longer open the app.")
        return
    if args.what == "add":
        person, secret = people.add(args.name, "administrator" if args.administrator else "member")
    else:
        person, secret = people.new_link(people.named(args.name).id)
    note(f"person {args.what} on the server", who=person.name, role=person.role)
    print(f"https://{settings.hosts()[0]}/#key={secret}")


def _set(args: argparse.Namespace, folder: Path, program: Path, settings: Settings) -> None:
    given = {
        name: getattr(args, name)
        for name in Settings.model_fields
        if getattr(args, name) is not None
    }
    if "images" in given:
        given["images"] = [Path(one).resolve() for one in given["images"]]
    for name in ("certificate", "key"):  # systemd starts in another folder than this shell
        if name in given:
            given[name] = given[name].resolve()
    if args.own_certificate:
        given |= {"certificate": None, "key": None}
    try:
        new = Settings.model_validate(settings.model_dump() | given)
    except ValidationError as error:
        sys.exit("\n".join(f"{one['loc'][0]}: {one['msg']}" for one in error.errors()))
    if wrong := faults(folder, program, new):
        sys.exit("\n".join(wrong))
    write(folder, new)


def _arguments() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="navalytics-plus", description=__doc__)
    parser.add_argument("--folder", type=Path, required=True, help="where everything is kept")
    parser.add_argument("--program", type=Path, required=True, help="the installed app")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="runs until it is stopped")
    commands.add_parser("answers", help="ends with 0 if the server answers")
    commands.add_parser("show", help="the settings, the address and the certificate")
    change = commands.add_parser("set", help="changes settings, which count from the next start")
    change.add_argument("--listen", help="the address of one network card, or 0.0.0.0 for all")
    change.add_argument("--port", type=int)
    change.add_argument("--names", nargs="+", help="how people call this server, the best first")
    change.add_argument("--images", nargs="*", help="folders that people may choose images from")
    change.add_argument("--certificate", type=Path, help="of your organisation, as PEM")
    change.add_argument("--key", type=Path)
    change.add_argument("--own-certificate", action="store_true", help="back to the app's own")
    change.add_argument("--language", choices=("en", "he"), help="before a person chose one")
    change.add_argument("--card", help="the graphics card, by its number or UUID in nvidia-smi")
    change.add_argument(
        "--map-servers", nargs="*", help="map services of the own network, as NAME or NAME:PORT"
    )
    change.add_argument("--may-go-online", action=argparse.BooleanOptionalAction)
    change.add_argument("--chat", action=argparse.BooleanOptionalAction)
    person = commands.add_parser("person", help="who may use the server")
    what = person.add_subparsers(dest="what", required=True)
    what.add_parser("list")
    add = what.add_parser("add", help="prints the personal link, which is shown only once")
    add.add_argument("name")
    add.add_argument("--administrator", action="store_true")
    for name, about in (("link", "a new link; the old one stops"), ("remove", "takes it away")):
        what.add_parser(name, help=about).add_argument("name")
    return parser


def main(given: Sequence[str] | None = None) -> None:
    args = _arguments().parse_args(given)
    os.umask(0o077)  # nobody else on this computer may read what the app writes
    folder, program = args.folder.resolve(), args.program.resolve()
    folder.mkdir(parents=True, exist_ok=True)
    settings = read(folder)
    try:
        if args.command == "run":
            again = run(folder, program, settings)
            if again:
                os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])  # noqa: S606
        elif args.command == "answers":
            sys.exit(0 if answers(folder, settings) else 1)
        elif args.command == "set":
            _set(args, folder, program, settings)
        elif args.command == "person":
            _person(args, folder, settings)
        else:
            sealed = sealed_with(folder, settings)
            print(settings.model_dump_json(indent=2))
            print(f"Address: https://{settings.hosts()[0]}")
            for host in settings.hosts()[1:]:
                print(f"Also: https://{host}")
            if sealed:
                print(f"Certificate, SHA-256: {certificate.fingerprint(sealed)}")
    except (JobProblem, StoreError) as problem:
        sys.exit(str(problem))


if __name__ == "__main__":
    main()
