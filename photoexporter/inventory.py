"""Aggregate the library into years and months for the picker UI.

Scanning the whole library is the slow part, so it happens once and the result
is cached until explicitly refreshed.
"""

from __future__ import annotations

import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import manifest as manifest_mod


@dataclass
class MonthSummary:
    year: int
    month: int
    count: int = 0
    photos: int = 0
    videos: int = 0
    live: int = 0
    edited: int = 0
    raw: int = 0
    missing: int = 0
    bytes: int = 0
    days: dict[int, int] = field(default_factory=dict)
    exported: int = 0
    verified: bool = False

    @property
    def label(self) -> str:
        return f"{self.year:04d}-{self.month:02d}"

    def to_dict(self) -> dict:
        data = asdict(self)
        data["label"] = self.label
        data["days"] = [{"day": d, "count": c} for d, c in sorted(self.days.items())]
        return data


@dataclass
class YearSummary:
    year: int
    count: int = 0
    bytes: int = 0
    missing: int = 0
    months: dict[int, MonthSummary] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "year": self.year,
            "count": self.count,
            "bytes": self.bytes,
            "missing": self.missing,
            "months": [m.to_dict() for _, m in sorted(self.months.items())],
        }


class Inventory:
    """Year/month rollup of the library, plus per-month export state."""

    def __init__(self, session, dest: Path, include_hidden: bool = False,
                 include_shared: bool = False):
        self.session = session
        self.dest = dest
        self.include_hidden = include_hidden
        self.include_shared = include_shared
        self._years: dict[int, YearSummary] = {}
        self._lock = threading.Lock()
        self._loaded = False

    def load(self, force: bool = False) -> None:
        # A forced reload re-opens the library first: the PhotosDB object is a
        # snapshot, so rescanning it alone would return the same stale data and
        # newly downloaded originals would never appear.
        if force:
            self.session.reload()
        with self._lock:
            if self._loaded and not force:
                return
            self._years = self._scan()
            self._loaded = True

    def _scan(self) -> dict[int, YearSummary]:
        years: dict[int, YearSummary] = {}

        for photo in self.session.db.photos(intrash=False):
            date = photo.date
            if date is None:
                continue
            if photo.shared and not self.include_shared:
                continue
            if photo.hidden and not self.include_hidden:
                continue

            year = years.setdefault(date.year, YearSummary(year=date.year))
            month = year.months.setdefault(
                date.month, MonthSummary(year=date.year, month=date.month)
            )

            size = photo.original_filesize or 0
            for target in (year, month):
                target.count += 1
                target.bytes += size

            month.days[date.day] = month.days.get(date.day, 0) + 1
            if photo.ismovie:
                month.videos += 1
            else:
                month.photos += 1
            if photo.live_photo:
                month.live += 1
            if photo.hasadjustments:
                month.edited += 1
            if photo.has_raw:
                month.raw += 1
            if photo.ismissing:
                month.missing += 1
                year.missing += 1

        for year in years.values():
            for month in year.months.values():
                self._apply_export_state(month)

        return years

    def _apply_export_state(self, month: MonthSummary) -> None:
        """Fold in what the manifest says has already been exported."""
        record = manifest_mod.Manifest.load(self.dest, month.year, month.month)
        if not record.records:
            month.exported = 0
            month.verified = False
            return
        month.exported = sum(
            1 for r in record.records.values() if r.files and not r.missing and not r.error
        )
        month.verified = month.exported >= month.count and month.count > 0

    def years(self) -> list[dict]:
        self.load()
        return [year.to_dict() for _, year in sorted(self._years.items(), reverse=True)]

    def year(self, year: int) -> dict | None:
        self.load()
        summary = self._years.get(year)
        return summary.to_dict() if summary else None

    def month(self, year: int, month: int) -> dict | None:
        self.load()
        year_summary = self._years.get(year)
        if not year_summary:
            return None
        month_summary = year_summary.months.get(month)
        return month_summary.to_dict() if month_summary else None

    def refresh_month(self, year: int, month: int) -> None:
        """Re-read export state for one month after a job changes it."""
        with self._lock:
            year_summary = self._years.get(year)
            if year_summary and month in year_summary.months:
                self._apply_export_state(year_summary.months[month])

    def totals(self) -> dict:
        self.load()
        return {
            "items": sum(y.count for y in self._years.values()),
            "bytes": sum(y.bytes for y in self._years.values()),
            "missing": sum(y.missing for y in self._years.values()),
            "years": len(self._years),
        }
