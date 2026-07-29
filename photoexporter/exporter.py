"""Export one month of photos and videos into YYYY/MM/DD folders."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import osxphotos
from osxphotos.export_db import ExportDB, ExportDBInMemory
from osxphotos.photoexporter import ExportOptions, PhotoExporter
from osxphotos.stat_cache import DirectoryStatCache

from .manifest import Manifest, PhotoRecord

EXPORT_DB_NAME = ".osxphotos_export.db"


@dataclass
class ExportSettings:
    dest: Path
    dry_run: bool = False
    include_edited: bool = True
    include_raw: bool = True
    download_missing: bool = False
    verbose: bool = False


@dataclass
class ExportSummary:
    exported: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    missing: list[tuple[str, str]] = field(default_factory=list)  # (uuid, filename)
    errors: list[tuple[str, str]] = field(default_factory=list)  # (uuid, message)
    total_photos: int = 0
    total_bytes: int = 0

    @property
    def file_count(self) -> int:
        return len(self.exported) + len(self.skipped)


def date_folder(photo: osxphotos.PhotoInfo) -> str:
    """YYYY/MM/DD from the photo's own (local) date."""
    date = photo.date
    return f"{date.year:04d}/{date.month:02d}/{date.day:02d}"


def _open_export_db(settings: ExportSettings) -> ExportDB | ExportDBInMemory:
    """Open the osxphotos export database that makes re-runs idempotent.

    In dry-run the real database is loaded into memory so the preview reflects
    what would actually be skipped, without writing anything to disk.
    """
    db_path = settings.dest / EXPORT_DB_NAME
    if settings.dry_run:
        return ExportDBInMemory(dbfile=db_path, export_dir=settings.dest)
    return ExportDB(dbfile=db_path, export_dir=settings.dest)


def export_month(
    photos: list[osxphotos.PhotoInfo],
    settings: ExportSettings,
    year: int,
    month: int,
) -> tuple[ExportSummary, Manifest]:
    """Export the given photos, updating the month manifest as we go."""
    summary = ExportSummary(total_photos=len(photos))
    manifest = Manifest.load(settings.dest, year, month)
    manifest.destination = str(settings.dest)

    if not settings.dry_run:
        settings.dest.mkdir(parents=True, exist_ok=True)

    export_db = _open_export_db(settings)
    stat_cache = DirectoryStatCache(ttl_seconds=60) if settings.dry_run else None

    try:
        for photo in photos:
            record = _export_one(photo, settings, export_db, stat_cache, summary)
            manifest.record(record)
    finally:
        close = getattr(export_db, "close", None)
        if callable(close):
            close()

    return summary, manifest


def _export_one(
    photo: osxphotos.PhotoInfo,
    settings: ExportSettings,
    export_db,
    stat_cache,
    summary: ExportSummary,
) -> PhotoRecord:
    relative_dir = date_folder(photo)
    target_dir = settings.dest / relative_dir

    record = PhotoRecord(
        uuid=photo.uuid,
        original_filename=photo.original_filename or photo.filename or "",
        date=photo.date.isoformat(),
        is_movie=bool(photo.ismovie),
    )

    # A photo whose file is not on this Mac (iCloud "Optimise Mac Storage")
    # cannot be exported without downloading it first. Record that plainly --
    # the delete gate refuses to run while any photo is in this state.
    if photo.ismissing and not settings.download_missing:
        record.missing = True
        summary.missing.append((photo.uuid, record.original_filename))
        return record

    if not settings.dry_run:
        target_dir.mkdir(parents=True, exist_ok=True)

    live_photo = bool(photo.live_photo)
    raw_photo = settings.include_raw and bool(photo.has_raw)

    base_options = dict(
        update=True,
        export_db=export_db,
        dry_run=settings.dry_run,
        download_missing=settings.download_missing,
        use_photos_export=settings.download_missing and photo.ismissing,
        live_photo=live_photo,
        raw_photo=raw_photo,
        touch_file=True,
        increment=True,
        overwrite=False,
        stat_cache=stat_cache,
    )

    exporter = PhotoExporter(photo)
    all_files: list[str] = []

    try:
        results = exporter.export(target_dir, options=ExportOptions(**base_options))
        all_files.extend(_collect(results, summary))

        # The edited render is a separate file from the original; without it an
        # archive made before deletion would silently lose the user's edits.
        if settings.include_edited and photo.hasadjustments:
            edited_options = dict(base_options)
            edited_options["edited"] = True
            edited_options["raw_photo"] = False
            edited_results = exporter.export(target_dir, options=ExportOptions(**edited_options))
            all_files.extend(_collect(edited_results, summary))
    except Exception as exc:  # noqa: BLE001 - one bad photo must not stop the month
        record.error = f"{type(exc).__name__}: {exc}"
        summary.errors.append((photo.uuid, record.error))
        return record

    if not all_files:
        record.error = "export produced no files"
        summary.errors.append((photo.uuid, record.error))
        return record

    for path_str in all_files:
        path = Path(path_str)
        try:
            relative = path.relative_to(settings.dest)
        except ValueError:
            relative = Path(relative_dir) / path.name
        size = path.stat().st_size if path.exists() else None
        if size is not None:
            summary.total_bytes += size
        record.files.append({"path": str(relative), "size": size})

    return record


def _collect(results, summary: ExportSummary) -> list[str]:
    """Fold one ExportResults into the summary and return the files it covers."""
    for path in results.exported:
        summary.exported.append(path)
    for path in results.skipped:
        summary.skipped.append(path)
    for uuid_or_path in results.missing:
        summary.missing.append(("", str(uuid_or_path)))
    for entry in results.error:
        # ExportResults.error holds (path, message) tuples
        if isinstance(entry, (tuple, list)) and len(entry) == 2:
            summary.errors.append((str(entry[0]), str(entry[1])))
        else:
            summary.errors.append(("", str(entry)))

    files = list(results.exported) + list(results.skipped)
    return [str(path) for path in files]
