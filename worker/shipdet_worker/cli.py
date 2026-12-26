"""Command line for the worker: recognise a product, find its ships, or test this computer."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .limits import limit_memory
from .products import ProductError, recognise


def _detect(args: argparse.Namespace) -> None:
    # Imported here so that `recognise` does not wait for PyTorch to start.
    import torch

    from .detect import detect
    from .detectors import load_detector
    from .device import choose_device
    from .scenes import open_scene

    if args.threads:
        torch.set_num_threads(args.threads)
    product = recognise(args.product)
    earlier = recognise(args.earlier) if args.earlier else None
    if product.satellite == "S1" and earlier is None:
        print(
            "Without an earlier image, platforms and other fixed objects are also reported.",
            file=sys.stderr,
        )
    choice = choose_device(allow_gpu=not args.cpu)
    print(choice.reason, file=sys.stderr)
    detector = load_detector(
        product.satellite, args.models, choice.device, args.threads, allow_graphics=not args.cpu
    )
    graphics = detector.fast is not None and detector.fast.on_graphics
    if graphics:
        print("The Intel graphics do the heavy part.", file=sys.stderr)
    with open_scene(product, earlier) as scene:
        run = detect(
            scene,
            detector,
            args.batch_size,
            args.cutoff,
            progress=lambda done, total: print(f"\r{done}/{total}", end="", file=sys.stderr),
        )
    if graphics and not detector.fast.on_graphics:
        print("\nThe Intel graphics failed, so the processor finished the image.", file=sys.stderr)
    print(
        f"\n{len(run.ships)} ships in {run.seconds:.0f} s, "
        f"{run.tiles_skipped} of {run.tiles_total} tiles skipped",
        file=sys.stderr,
    )
    features = [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [ship.lon, ship.lat]},
            "properties": {"score": ship.score, "column": ship.column, "row": ship.row},
        }
        for ship in run.ships
    ]
    args.output.write_text(json.dumps({"type": "FeatureCollection", "features": features}))


def _recognise(args: argparse.Namespace) -> None:
    product = recognise(args.product)
    print(f"{product.satellite} {product.product_type} {product.time.isoformat()} {product.name}")


def _job(args: argparse.Namespace) -> int:
    from .job import main as run_job

    return run_job(args.folder, args.finish_early)


def _inspect(_: argparse.Namespace) -> None:
    """Answers one line of JSON for each path on the input. Files are opened only here (SEC-3)."""
    from .intake import inspect

    limit_memory()
    for line in sys.stdin:
        print(json.dumps(inspect(Path(json.loads(line)))), flush=True)


def _read(_: argparse.Namespace) -> None:
    """Pieces of an image for the job that started this process."""
    from .readers import serve

    serve()


def _picture(args: argparse.Namespace) -> None:
    from .picture import make_picture

    limit_memory()
    make_picture(recognise(args.product), args.output)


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
    from .learn import main as learn

    return learn(args.folder)


def _align(_: argparse.Namespace) -> None:
    from .align import compare

    limit_memory()
    print(json.dumps(compare(json.load(sys.stdin))))


def _selftest(args: argparse.Namespace) -> int:
    from .selftest import run

    passed, report = run(args.models, allow_gpu=not args.cpu)
    if args.report:
        args.report.write_text(report, "utf-8")
    return 0 if passed else 1


def main() -> int:
    parser = argparse.ArgumentParser(prog="shipdet-worker", description=__doc__)
    commands = parser.add_subparsers(required=True)

    command = commands.add_parser("recognise", help="say what a product is")
    command.add_argument("product", type=Path)
    command.set_defaults(run=_recognise)

    command = commands.add_parser("detect", help="find ships and write them as GeoJSON")
    command.add_argument("product", type=Path)
    command.add_argument("output", type=Path)
    command.add_argument("--models", type=Path, required=True)
    command.add_argument("--earlier", type=Path, help="older Sentinel-1 image of the same place")
    command.add_argument("--cutoff", type=float)
    command.add_argument("--batch-size", type=int, default=2)
    command.add_argument("--threads", type=int, help="limit on processor use")
    command.add_argument("--cpu", action="store_true", help="use only the processor")
    command.set_defaults(run=_detect)

    command = commands.add_parser("job", help="do the job in a folder, or the rest of it")
    command.add_argument("folder", type=Path)
    command.add_argument("--finish-early", action="store_true", help="keep what was found so far")
    command.set_defaults(run=_job)

    command = commands.add_parser("inspect", help="check products named on the input")
    command.set_defaults(run=_inspect)

    command = commands.add_parser("read", help="read pieces of an image for a job")
    command.set_defaults(run=_read)

    command = commands.add_parser("picture", help="make a copy of an image for the map")
    command.add_argument("product", type=Path)
    command.add_argument("output", type=Path)
    command.set_defaults(run=_picture)

    command = commands.add_parser("orthophoto", help="make a copy of a GeoTIFF for the map")
    command.add_argument("picture", type=Path)
    command.add_argument("folder", type=Path)
    command.set_defaults(run=_orthophoto)

    command = commands.add_parser("training", help="save the ships named on the input, with pixels")
    command.add_argument("folder", type=Path)
    command.set_defaults(run=_training)

    command = commands.add_parser("learn", help="train a detector on the ships in a folder's order")
    command.add_argument("folder", type=Path)
    command.set_defaults(run=_learn)

    command = commands.add_parser("align", help="compare the places in the pictures on the input")
    command.set_defaults(run=_align)

    command = commands.add_parser("selftest", help="check results, speed and memory here")
    command.add_argument("--models", type=Path, required=True)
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
