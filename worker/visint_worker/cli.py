"""Command line for the worker: recognise a product, find its targets, or test this computer."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from .limits import limit_memory
from .products import ProductError, recognise


def _detect(args: argparse.Namespace) -> int:
    # Imported here so that `recognise` does not wait for PyTorch to start.
    import torch
    from visint_contracts.plugin import PluginError

    from .detect import detect
    from .device import choose_device
    from .plugins import Check, ModelError, load
    from .scenes import open_scene
    from .shape import measured

    if args.threads:
        torch.set_num_threads(args.threads)
    product = recognise(args.product)
    earlier = recognise(args.earlier) if args.earlier else None
    choice = choose_device(allow_gpu=not args.cpu)
    print(choice.reason, file=sys.stderr)
    try:
        runner = load(
            args.plugin.resolve(),
            product.satellite,
            choice.device,
            args.threads,
            allow_graphics=not args.cpu,
            cutoff=args.cutoff,
        )
        with open_scene(product, earlier, runner.detector.bands) as scene:
            run = detect(
                scene,
                runner,
                args.batch_size,
                args.cutoff,
                progress=lambda done, total: print(f"\r{done}/{total}", end="", file=sys.stderr),
            )
            found = [
                {
                    "lon": target.lon,
                    "lat": target.lat,
                    "score": target.score,
                    "column": target.column,
                    "row": target.row,
                }
                | measured(scene, target.raw)
                for target in run.targets
            ]
            land = args.land.resolve() if args.land else None
            runner.check(Check(scene, product, land, lambda _: None, lambda: False), found)
    except (ModelError, PluginError) as error:
        print(f"\n{error}", file=sys.stderr)
        return 1
    print(
        f"\n{len(run.targets)} targets in {run.seconds:.0f} s on {runner.ran_on}, "
        f"{run.tiles_skipped} of {run.tiles_total} tiles skipped",
        file=sys.stderr,
    )
    args.output.write_text(
        json.dumps({"type": "FeatureCollection", "features": [_feature(one) for one in found]})
    )
    return 0


def _feature(about: dict) -> dict:
    point = {"type": "Point", "coordinates": [about.pop("lon"), about.pop("lat")]}
    return {"type": "Feature", "geometry": about.pop("outline", point), "properties": about}


def _sample(args: argparse.Namespace) -> None:
    from .selftest import make_sample

    print(f"{make_sample(args.plugin.resolve(), args.product, args.lon, args.lat)} targets")


def _recognise(args: argparse.Namespace) -> None:
    product = recognise(args.product)
    print(f"{product.satellite} {product.product_type} {product.time.isoformat()} {product.name}")


def _job(args: argparse.Namespace) -> int:
    from .job import main as run_job

    return run_job(args.folder, args.finish_early)


def _inspect(_: argparse.Namespace) -> None:
    """Answers one line of JSON for each path on the input. Files are opened only here (SEC-3)."""
    from .intake import inspect

    _answer(inspect)


def _place(_: argparse.Namespace) -> None:
    """The same for pictures that are only listed in the catalog."""
    from .intake import place

    _answer(place)


def _answer(look: Callable[[Path], list[dict]]) -> None:
    limit_memory()
    for line in sys.stdin:
        print(json.dumps(look(Path(json.loads(line)))), flush=True)


def _read(_: argparse.Namespace) -> None:
    """Pieces of an image for the job that started this process."""
    from .readers import serve

    serve()


def _picture(args: argparse.Namespace) -> None:
    from .picture import make_picture

    limit_memory()
    make_picture(recognise(args.product, not args.sea_at_zero), args.output)


def _orthophoto(args: argparse.Namespace) -> int:
    from .orthophoto import make_orthophoto

    limit_memory()
    try:
        print(json.dumps({"bounds": make_orthophoto(args.picture, args.folder)}))
    except ProductError as error:
        print(json.dumps({"problem": str(error)}))
        return 1
    return 0


def _training(args: argparse.Namespace) -> None:
    from .training import export

    limit_memory()
    print(json.dumps(export(json.load(sys.stdin), args.folder)))


def _learn(args: argparse.Namespace) -> int:
    from .learning import main as train

    return train(args.folder)


def _align(_: argparse.Namespace) -> None:
    from .align import compare

    limit_memory()
    print(json.dumps(compare(json.load(sys.stdin))))


def _register(args: argparse.Namespace) -> int:
    from .register import main as register

    def end_with_the_app() -> None:
        sys.stdin.read()  # until the app closes it, or is gone
        os._exit(3)

    threading.Thread(target=end_with_the_app, daemon=True).start()
    limit_memory()
    return register(args.step, args.folder)


def _selftest(args: argparse.Namespace) -> int:
    from .selftest import run

    passed, report = run(args.plugins, allow_gpu=not args.cpu)
    if args.report:
        args.report.write_text(report, "utf-8")
    return 0 if passed else 1


def main() -> int:
    parser = argparse.ArgumentParser(prog="visint-worker", description=__doc__)
    commands = parser.add_subparsers(required=True)

    command = commands.add_parser("recognise", help="say what a product is")
    command.add_argument("product", type=Path)
    command.set_defaults(run=_recognise)

    command = commands.add_parser("detect", help="find targets and write them as GeoJSON")
    command.add_argument("product", type=Path)
    command.add_argument("output", type=Path)
    command.add_argument("--plugin", type=Path, required=True, help="folder of the algorithm")
    command.add_argument("--earlier", type=Path, help="older Sentinel-1 image of the same place")
    command.add_argument("--land", type=Path, help="folder of the coastline, for its own checks")
    command.add_argument("--cutoff", type=float)
    command.add_argument("--batch-size", type=int, default=2)
    command.add_argument("--threads", type=int, help="limit on processor use")
    command.add_argument("--cpu", action="store_true", help="use only the processor")
    command.set_defaults(run=_detect)

    command = commands.add_parser(
        "sample", help="save a piece of an image, and what a plug-in finds there, for the self-test"
    )
    command.add_argument("product", type=Path)
    command.add_argument("lon", type=float)
    command.add_argument("lat", type=float)
    command.add_argument("--plugin", type=Path, required=True, help="folder of the algorithm")
    command.set_defaults(run=_sample)

    command = commands.add_parser("job", help="do the job in a folder, or the rest of it")
    command.add_argument("folder", type=Path)
    command.add_argument("--finish-early", action="store_true", help="keep what was found so far")
    command.set_defaults(run=_job)

    command = commands.add_parser("inspect", help="check products named on the input")
    command.set_defaults(run=_inspect)

    command = commands.add_parser("place", help="tell where pictures named on the input lie")
    command.set_defaults(run=_place)

    command = commands.add_parser("read", help="read pieces of an image for a job")
    command.set_defaults(run=_read)

    command = commands.add_parser("picture", help="make a copy of an image for the map")
    command.add_argument("--sea-at-zero", action="store_true", help="for images of older libraries")
    command.add_argument("product", type=Path)
    command.add_argument("output", type=Path)
    command.set_defaults(run=_picture)

    command = commands.add_parser("orthophoto", help="make a copy of a GeoTIFF for the map")
    command.add_argument("picture", type=Path)
    command.add_argument("folder", type=Path)
    command.set_defaults(run=_orthophoto)

    command = commands.add_parser(
        "training", help="save the targets named on the input, with pixels"
    )
    command.add_argument("folder", type=Path)
    command.set_defaults(run=_training)

    command = commands.add_parser("learn", help="train an algorithm further, as a folder says")
    command.add_argument("folder", type=Path)
    command.set_defaults(run=_learn)

    command = commands.add_parser("align", help="compare the places in the pictures on the input")
    command.set_defaults(run=_align)

    command = commands.add_parser("register", help="find the right place of an image on the map")
    command.add_argument("step", choices=["plan", "fit"])
    command.add_argument("folder", type=Path)
    command.set_defaults(run=_register)

    command = commands.add_parser("selftest", help="check results, speed and memory here")
    command.add_argument("--plugins", type=Path, required=True)
    command.add_argument("--report", type=Path, help="also save the result as a text file")
    command.add_argument("--cpu", action="store_true", help="use only the processor")
    command.set_defaults(run=_selftest)

    args = parser.parse_args()
    try:
        return args.run(args) or 0
    except ProductError as error:
        print(error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
