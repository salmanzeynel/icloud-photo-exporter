"""Launcher for the Photo Exporter desktop UI."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .inventory import Inventory
from .jobs import JobRunner
from .library import LibraryAccessError, open_library, photos_for_month
from .session import LibrarySession
from .webapp import AppContext, make_token, serve

DEFAULT_DEST = Path.home() / "PhotoArchive"
DEMO_DEST = Path.home() / "PhotoArchive-demo"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="photo-export-app",
        description="Browse your Photos library by year and month, and export it.",
    )
    parser.add_argument(
        "--dest", type=Path, default=None,
        help=f"destination folder for exports (default: {DEFAULT_DEST})",
    )
    parser.add_argument(
        "--library", type=Path, default=None,
        help="path to a .photoslibrary (default: your system Photos library)",
    )
    parser.add_argument(
        "--port", type=int, default=0,
        help="port to listen on (default: pick a free one)",
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="do not open a browser automatically"
    )
    parser.add_argument(
        "--demo", action="store_true",
        help="use synthetic data to try the interface; your library is not read",
    )
    parser.add_argument(
        "--include-hidden", action="store_true", help="include the Hidden album"
    )
    parser.add_argument(
        "--include-shared", action="store_true", help="include shared-album photos"
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    dest = (args.dest or (DEMO_DEST if args.demo else DEFAULT_DEST)).expanduser().resolve()
    dest.mkdir(parents=True, exist_ok=True)

    if args.demo:
        from . import demo

        demo.install()
        opener = demo.build_demo_db
    else:
        library_path = str(args.library.expanduser()) if args.library else None

        def opener():
            return open_library(library_path)

    try:
        session = LibrarySession(opener)
    except LibraryAccessError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    library_label = (
        "Demo library (synthetic data)" if args.demo else str(session.db.library_path)
    )

    def photo_source(year: int, month: int):
        return photos_for_month(
            session.db, year, month,
            include_hidden=args.include_hidden,
            include_shared=args.include_shared,
        )

    inventory = Inventory(
        session, dest,
        include_hidden=args.include_hidden,
        include_shared=args.include_shared,
    )

    print("Scanning the library…")
    inventory.load()
    totals = inventory.totals()
    print(f"Found {totals['items']} items across {totals['years']} years.\n")

    runner = JobRunner(
        dest, photo_source,
        on_finish=lambda job: inventory.refresh_month(job.year, job.month),
    )

    context = AppContext(
        inventory=inventory,
        runner=runner,
        dest=dest,
        library_label=library_label,
        token=make_token(),
        demo=args.demo,
    )

    serve(context, port=args.port, open_browser=not args.no_browser)
    return 0


if __name__ == "__main__":
    sys.exit(main())
