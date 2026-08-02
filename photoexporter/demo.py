"""Synthetic library for trying the interface without touching real photos.

Demo mode exists so the whole flow -- browse, preview, export, verify -- can be
exercised safely, including on a machine where Full Disk Access has not been
granted. Deletion is refused outright in demo mode.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


@dataclass
class DemoPhoto:
    uuid: str
    original_filename: str
    date: datetime
    ismovie: bool = False
    live_photo: bool = False
    hasadjustments: bool = False
    has_raw: bool = False
    ismissing: bool = False
    original_filesize: int = 2_400_000
    shared: bool = False
    hidden: bool = False

    @property
    def isphoto(self) -> bool:
        return not self.ismovie

    @property
    def filename(self) -> str:
        return self.original_filename


@dataclass
class DemoDB:
    library_path: str = "(demo library — no real photos)"
    photos_version: str = "demo"
    _photos: list = field(default_factory=list)

    def photos(self, intrash=False, images=True, movies=True,
               from_date=None, to_date=None, **_kwargs):
        selected = self._photos
        if from_date:
            selected = [p for p in selected if p.date >= from_date]
        if to_date:
            selected = [p for p in selected if p.date <= to_date]
        if not images:
            selected = [p for p in selected if p.ismovie]
        if not movies:
            selected = [p for p in selected if not p.ismovie]
        return list(selected)


def build_demo_db(seed: int = 7) -> DemoDB:
    """A few years of plausible-looking photos and videos."""
    rng = random.Random(seed)
    photos: list[DemoPhoto] = []
    counter = 1000

    plan = {
        2022: [2, 3, 6, 7, 8, 12],
        2023: [1, 4, 5, 9, 10, 11],
        2024: [3, 6, 7, 8],
        2025: [1, 2, 5],
    }

    for year, months in plan.items():
        for month in months:
            for _ in range(rng.randint(4, 22)):
                counter += 1
                day = rng.randint(1, 28)
                is_movie = rng.random() < 0.18
                name = f"IMG_{counter}.{'mov' if is_movie else 'HEIC'}"
                photos.append(DemoPhoto(
                    uuid=f"demo-{counter}",
                    original_filename=name,
                    date=datetime(year, month, day, rng.randint(7, 21), rng.randint(0, 59)),
                    ismovie=is_movie,
                    live_photo=(not is_movie) and rng.random() < 0.30,
                    hasadjustments=rng.random() < 0.15,
                    has_raw=(not is_movie) and rng.random() < 0.08,
                    # A few iCloud-only items, so the blocked-delete path is visible.
                    ismissing=rng.random() < 0.05,
                    original_filesize=(
                        rng.randint(18_000_000, 90_000_000) if is_movie
                        else rng.randint(1_400_000, 5_200_000)
                    ),
                ))

    photos.sort(key=lambda p: p.date)
    return DemoDB(_photos=photos)


class DemoExporter:
    """Stand-in for PhotoExporter that writes small placeholder files."""

    def __init__(self, photo, tmpdir=None):
        self.photo = photo

    def export(self, dest, options=None):
        from .exporter import ExportSettings  # noqa: F401  (kept for symmetry)

        dest = Path(dest)
        stem = Path(self.photo.original_filename).stem
        results = _DemoResults()

        if options.edited:
            targets = [dest / f"{stem}_edited.jpeg"]
        else:
            targets = [dest / self.photo.original_filename]
            if options.live_photo and self.photo.live_photo:
                targets.append(dest / f"{stem}.mov")
            if options.raw_photo and self.photo.has_raw:
                targets.append(dest / f"{stem}.dng")

        for target in targets:
            if target.exists():
                results.skipped.append(str(target))
                continue
            if options.dry_run:
                results.exported.append(str(target))
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(
                f"demo placeholder for {self.photo.uuid} ({target.name})\n".encode() * 4
            )
            results.exported.append(str(target))
        return results


@dataclass
class _DemoResults:
    exported: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    missing: list = field(default_factory=list)
    error: list = field(default_factory=list)


def install() -> DemoDB:
    """Swap the real exporter for the demo one and return the demo library."""
    from . import exporter as exporter_mod

    exporter_mod.PhotoExporter = DemoExporter
    return build_demo_db()
