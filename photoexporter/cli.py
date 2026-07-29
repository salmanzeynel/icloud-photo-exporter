"""Command line interface."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__, manifest as manifest_mod
from .deleter import DeletionError, delete_photos
from .exporter import ExportSettings, ExportSummary, date_folder, export_month
from .library import LibraryAccessError, describe_library, open_library, photos_for_month

DEFAULT_DEST = Path.home() / "PhotoArchive"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="photo-export",
        description=(
            "Export one month of photos and videos from the macOS Photos library "
            "into a local YYYY/MM/DD folder tree."
        ),
        epilog=(
            "Deletion is a separate step: export, then --verify, then "
            "--confirm-delete. Deleting removes items from iCloud and every "
            "device signed into your account."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--year", type=int, required=True, help="year to process, e.g. 2026")
    parser.add_argument("--month", type=int, required=True, help="month to process, 1-12")
    parser.add_argument(
        "--dest",
        type=Path,
        default=DEFAULT_DEST,
        help=f"destination folder for the export (default: {DEFAULT_DEST})",
    )
    parser.add_argument(
        "--library",
        type=Path,
        default=None,
        help="path to a .photoslibrary (default: your system Photos library)",
    )

    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        "--dry-run",
        action="store_true",
        help="show what would be exported without copying anything",
    )
    modes.add_argument(
        "--verify",
        action="store_true",
        help="check a previous export against the manifest; copies nothing",
    )
    modes.add_argument(
        "--confirm-delete",
        action="store_true",
        help=(
            "DESTRUCTIVE: after verifying the export, delete this month's items "
            "from the Photos library and therefore from iCloud and all devices"
        ),
    )

    parser.add_argument(
        "--skip-edited",
        action="store_true",
        help="do not export edited versions of adjusted photos",
    )
    parser.add_argument(
        "--skip-raw",
        action="store_true",
        help="do not export the RAW component of RAW+JPEG pairs",
    )
    parser.add_argument(
        "--download-missing",
        action="store_true",
        help=(
            "download originals that are not stored on this Mac from iCloud "
            "(slower; needs Photos access and a network connection)"
        ),
    )
    parser.add_argument(
        "--include-hidden", action="store_true", help="include photos in the Hidden album"
    )
    parser.add_argument(
        "--include-shared",
        action="store_true",
        help="include shared-album photos (not owned by your library)",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="skip the typed confirmation prompt for --confirm-delete",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def human_bytes(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(num) < 1024.0:
            return f"{num:.1f} {unit}" if unit != "B" else f"{int(num)} B"
        num /= 1024.0
    return f"{num:.1f} PB"


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not 1 <= args.month <= 12:
        parser.error("--month must be between 1 and 12")

    dest = args.dest.expanduser().resolve()

    if args.verify or args.confirm_delete:
        if not dest.exists():
            print(f"Destination does not exist: {dest}", file=sys.stderr)
            print("Run the export first.", file=sys.stderr)
            return 1

    try:
        db = open_library(str(args.library.expanduser()) if args.library else None)
    except LibraryAccessError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print(f"Library:     {describe_library(db)}")
    print(f"Destination: {dest}")
    print(f"Month:       {args.year:04d}-{args.month:02d}")

    photos = photos_for_month(
        db,
        args.year,
        args.month,
        include_hidden=args.include_hidden,
        include_shared=args.include_shared,
    )

    if not photos:
        print(f"\nNo photos or videos found for {args.year:04d}-{args.month:02d}.")
        return 0

    images = sum(1 for p in photos if p.isphoto)
    movies = sum(1 for p in photos if p.ismovie)
    live = sum(1 for p in photos if p.live_photo)
    edited = sum(1 for p in photos if p.hasadjustments)
    raws = sum(1 for p in photos if p.has_raw)
    not_local = sum(1 for p in photos if p.ismissing)

    print(
        f"Found:       {len(photos)} items "
        f"({images} photos, {movies} videos, {live} Live Photos, "
        f"{edited} edited, {raws} RAW+JPEG)"
    )
    if not_local:
        print(f"             {not_local} not stored on this Mac")

    if args.verify:
        return run_verify(dest, args.year, args.month, photos)
    if args.confirm_delete:
        return run_delete(dest, args.year, args.month, photos, assume_yes=args.yes)
    return run_export(dest, args, photos)


def run_export(dest: Path, args: argparse.Namespace, photos: list) -> int:
    settings = ExportSettings(
        dest=dest,
        dry_run=args.dry_run,
        include_edited=not args.skip_edited,
        include_raw=not args.skip_raw,
        download_missing=args.download_missing,
    )

    header = "DRY RUN - nothing will be copied" if args.dry_run else "Exporting"
    print(f"\n{header}\n" + "-" * 60)

    summary, manifest = export_month(photos, settings, args.year, args.month)

    show_export_plan(dest, photos, summary, dry_run=args.dry_run)

    if not args.dry_run:
        path = manifest.save(dest)
        print(f"\nManifest: {path}")

    print_export_summary(summary, dry_run=args.dry_run)

    if args.dry_run:
        print(
            "\nThis was a preview. Re-run without --dry-run to export.\n"
            "Nothing in your Photos library was touched."
        )
    else:
        print(
            f"\nNext: verify before considering deletion:\n"
            f"  photo-export --year {args.year} --month {args.month} "
            f"--dest {dest} --verify"
        )

    return 1 if summary.errors else 0


def show_export_plan(dest: Path, photos: list, summary: ExportSummary, dry_run: bool) -> None:
    """Print a per-day breakdown so the user can see the shape of the export."""
    by_day: dict[str, list] = {}
    for photo in photos:
        by_day.setdefault(date_folder(photo), []).append(photo)

    verb = "would export" if dry_run else "exported"
    for day in sorted(by_day):
        day_photos = by_day[day]
        day_bytes = sum(p.original_filesize or 0 for p in day_photos)
        extras = []
        live_count = sum(1 for p in day_photos if p.live_photo)
        edited_count = sum(1 for p in day_photos if p.hasadjustments)
        missing_count = sum(1 for p in day_photos if p.ismissing)
        if live_count:
            extras.append(f"{live_count} live")
        if edited_count:
            extras.append(f"{edited_count} edited")
        if missing_count:
            extras.append(f"{missing_count} not on disk")
        suffix = f"  [{', '.join(extras)}]" if extras else ""
        print(
            f"  {day}/  {len(day_photos):4d} items  {human_bytes(day_bytes):>9}"
            f"{suffix}"
        )

    print("-" * 60)
    print(f"{len(by_day)} day folders under {dest}, {verb} {len(photos)} items")


def print_export_summary(summary: ExportSummary, dry_run: bool) -> None:
    print("\nSummary")
    label = "Would write" if dry_run else "Written"
    print(f"  {label:<22} {len(summary.exported)} files")
    print(f"  {'Already exported':<22} {len(summary.skipped)} files (skipped)")
    if summary.total_bytes:
        print(f"  {'Bytes on disk':<22} {human_bytes(summary.total_bytes)}")

    if summary.missing:
        print(f"  {'Not on this Mac':<22} {len(summary.missing)} items")
        for _uuid, name in summary.missing[:10]:
            print(f"      - {name}")
        if len(summary.missing) > 10:
            print(f"      ... and {len(summary.missing) - 10} more")
        print(
            "    These were not exported. Re-run with --download-missing to\n"
            "    fetch them from iCloud. Deletion is blocked while any remain."
        )

    if summary.errors:
        print(f"  {'Errors':<22} {len(summary.errors)}")
        for target, message in summary.errors[:10]:
            print(f"      - {target}: {message}")
        if len(summary.errors) > 10:
            print(f"      ... and {len(summary.errors) - 10} more")


def run_verify(dest: Path, year: int, month: int, photos: list) -> int:
    print("\nVerifying export against manifest\n" + "-" * 60)

    manifest = manifest_mod.Manifest.load(dest, year, month)
    if not manifest.records:
        print(
            f"No manifest found for {year:04d}-{month:02d} at "
            f"{manifest_mod.manifest_path(dest, year, month)}.\n"
            "Run the export first."
        )
        return 1

    uuids = [photo.uuid for photo in photos]
    result = manifest_mod.verify(manifest, dest, uuids)

    print(f"  Verified              {len(result.verified)} / {len(uuids)} items")
    report_verify_problems(result)

    if result.ok:
        print(
            f"\nAll {len(uuids)} items for {year:04d}-{month:02d} are exported and "
            f"intact on disk."
        )
        print(
            "\nOnly if you are satisfied with that export, deletion would be:\n"
            f"  photo-export --year {year} --month {month} --dest {dest} "
            f"--confirm-delete\n"
            "That removes these items from iCloud and every device on your account."
        )
        return 0

    print(f"\nVerification FAILED: {result.problem_count} problem(s). Do not delete.")
    return 1


def report_verify_problems(result: manifest_mod.VerifyResult) -> None:
    def show(title: str, entries: list, formatter) -> None:
        if not entries:
            return
        print(f"  {title:<22} {len(entries)}")
        for entry in entries[:10]:
            print(f"      - {formatter(entry)}")
        if len(entries) > 10:
            print(f"      ... and {len(entries) - 10} more")

    show("Never exported", result.not_in_manifest, lambda u: u)
    show("Exported no files", result.no_files, lambda u: u)
    show("Files gone", result.missing_files, lambda e: f"{e[0]}: {e[1]}")
    show("Wrong size", result.size_mismatch, lambda e: f"{e[0]}: {e[1]}")


def run_delete(dest: Path, year: int, month: int, photos: list, assume_yes: bool) -> int:
    print("\nDeletion requested -- verifying the export first\n" + "-" * 60)

    manifest = manifest_mod.Manifest.load(dest, year, month)
    if not manifest.records:
        print(
            f"No manifest found for {year:04d}-{month:02d}. Nothing was deleted.\n"
            "Export and verify this month before deleting."
        )
        return 1

    uuids = [photo.uuid for photo in photos]
    result = manifest_mod.verify(manifest, dest, uuids)

    print(f"  Verified              {len(result.verified)} / {len(uuids)} items")
    report_verify_problems(result)

    if not result.ok:
        print(
            f"\nRefusing to delete: {result.problem_count} of {len(uuids)} items are "
            "not safely exported."
        )
        print("Nothing was deleted. Fix the export and run --verify again.")
        return 1

    by_uuid = {photo.uuid: photo for photo in photos}
    total_bytes = sum(by_uuid[u].original_filesize or 0 for u in result.verified)

    print(f"\nAll {len(uuids)} items are verified as exported to {dest}.")
    print("\n" + "!" * 60)
    print("This will delete from your Photos library:")
    print(f"  {len(result.verified)} items ({human_bytes(total_bytes)}) from "
          f"{year:04d}-{month:02d}")
    print("\nBecause this library syncs with iCloud Photos, these items will be")
    print("removed from iCloud and from every device signed into your account,")
    print("not just this Mac. Photos keeps them in Recently Deleted for 30 days.")
    print("!" * 60)

    if not assume_yes:
        print(f"\nType DELETE {year:04d}-{month:02d} to confirm, or anything else to abort.")
        try:
            answer = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nAborted. Nothing was deleted.")
            return 1
        if answer != f"DELETE {year:04d}-{month:02d}":
            print("Aborted. Nothing was deleted.")
            return 1

    print("\nDeleting... macOS may ask you to confirm.")
    try:
        deletion = delete_photos(result.verified)
    except DeletionError as exc:
        print(f"\n{exc}", file=sys.stderr)
        return 1

    print(f"Deleted {deletion.deleted} of {deletion.requested} items from the Photos library.")
    if deletion.not_found:
        print(
            f"{len(deletion.not_found)} item(s) were not found in the library "
            "(already deleted?)."
        )
    print(
        "\nThey are in Photos > Recently Deleted for 30 days if you need them back.\n"
        f"Your export remains at {dest}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
