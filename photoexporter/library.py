"""Opening the Photos library and selecting the photos for one month."""

from __future__ import annotations

import calendar
import logging
import sys
from datetime import datetime
from pathlib import Path

import osxphotos
from osxphotos.utils import get_last_library_path, get_system_library_path


class LibraryAccessError(Exception):
    """Raised when the Photos library cannot be read."""


FULL_DISK_ACCESS_HELP = """
Cannot read the Photos library.

macOS protects the Photos library with Full Disk Access. The program running
this script (Terminal, iTerm, the Claude app, or your IDE) needs to be granted
that permission:

  1. Open System Settings > Privacy & Security > Full Disk Access
  2. Enable the toggle for the app you are running this from
  3. Quit that app completely (Cmd-Q) and reopen it -- the permission is only
     picked up on a fresh launch

Then run this command again.
""".strip()


PERMISSION_MARKERS = ("operation not permitted", "authorization denied", "permission denied")


def _resolve_library_path(library_path: str | None) -> Path | None:
    if library_path:
        return Path(library_path).expanduser()
    found = get_system_library_path() or get_last_library_path()
    return Path(found) if found else None


def _preflight(library: Path) -> None:
    """Check the library database is readable before osxphotos tries to copy it.

    osxphotos reports a permission failure as an "Error copying ..." message with
    the real cause buried in the exception chain, so testing the read directly
    gives a far clearer diagnosis.
    """
    db_file = library / "database" / "Photos.sqlite"
    if not library.exists():
        raise LibraryAccessError(f"Photos library not found: {library}")
    try:
        with db_file.open("rb") as handle:
            handle.read(1)
    except PermissionError as exc:
        raise LibraryAccessError(FULL_DISK_ACCESS_HELP) from exc
    except FileNotFoundError as exc:
        # An unreadable enclosing directory also surfaces as "not found".
        if not db_file.parent.is_dir():
            raise LibraryAccessError(FULL_DISK_ACCESS_HELP) from exc
        raise LibraryAccessError(f"Photos library database not found: {db_file}") from exc
    except OSError as exc:
        if _looks_like_permission_error(exc):
            raise LibraryAccessError(FULL_DISK_ACCESS_HELP) from exc
        raise LibraryAccessError(f"Cannot read Photos library: {exc}") from exc


def _looks_like_permission_error(exc: BaseException) -> bool:
    """Walk the exception chain, since the real cause is often wrapped."""
    seen = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if any(marker in str(current).lower() for marker in PERMISSION_MARKERS):
            return True
        current = current.__cause__ or current.__context__
    return False


def open_library(library_path: str | None = None, verbose: bool = False) -> osxphotos.PhotosDB:
    """Open the Photos library, turning permission errors into readable advice."""
    if not verbose:
        # osxphotos logs its own warning for the same failure we report clearly.
        logging.getLogger("osxphotos").setLevel(logging.ERROR)

    resolved = _resolve_library_path(library_path)
    if resolved is not None:
        _preflight(resolved)

    try:
        return osxphotos.PhotosDB(dbfile=library_path) if library_path else osxphotos.PhotosDB()
    except (OSError, PermissionError) as exc:
        if _looks_like_permission_error(exc):
            raise LibraryAccessError(FULL_DISK_ACCESS_HELP) from exc
        raise LibraryAccessError(f"Cannot open Photos library: {exc}") from exc


def month_bounds(year: int, month: int) -> tuple[datetime, datetime]:
    """Return naive local datetimes spanning the whole month."""
    last_day = calendar.monthrange(year, month)[1]
    return (
        datetime(year, month, 1, 0, 0, 0),
        datetime(year, month, last_day, 23, 59, 59, 999999),
    )


def photos_for_month(
    db: osxphotos.PhotosDB,
    year: int,
    month: int,
    include_hidden: bool = False,
    include_shared: bool = False,
) -> list[osxphotos.PhotoInfo]:
    """Return every photo and video whose date falls in the given month.

    The from_date/to_date query narrows the work, then each photo's own date is
    re-checked so a timezone or inclusivity quirk in the query cannot pull in a
    neighbouring month -- important because this set later decides what the
    delete step is allowed to touch.
    """
    start, end = month_bounds(year, month)
    photos = db.photos(images=True, movies=True, from_date=start, to_date=end, intrash=False)

    selected = []
    for photo in photos:
        date = photo.date
        if date is None or date.year != year or date.month != month:
            continue
        if photo.shared and not include_shared:
            # Shared-album photos live in someone else's library; exporting them
            # is fine but deleting them here would not be what the user means.
            continue
        if photo.hidden and not include_hidden:
            continue
        selected.append(photo)

    selected.sort(key=lambda p: (p.date, p.original_filename or ""))
    return selected


def describe_library(db: osxphotos.PhotosDB) -> str:
    return f"{db.library_path} (Photos database version {db.photos_version})"


def warn(message: str) -> None:
    print(message, file=sys.stderr)
