"""Per-month record of what was exported, and verification against it.

The manifest is the gate for deletion: nothing is deleted from the Photos
library unless this file says it was exported and the files are still on disk
with the recorded size.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

MANIFEST_DIRNAME = ".export-manifests"
SCHEMA_VERSION = 1


def manifest_path(dest: Path, year: int, month: int) -> Path:
    return dest / MANIFEST_DIRNAME / f"{year:04d}-{month:02d}.json"


@dataclass
class PhotoRecord:
    """What one photo/video produced on disk."""

    uuid: str
    original_filename: str
    date: str
    is_movie: bool
    files: list[dict] = field(default_factory=list)  # {"path": relative, "size": int}
    missing: bool = False
    error: str | None = None

    def to_dict(self) -> dict:
        return {
            "uuid": self.uuid,
            "original_filename": self.original_filename,
            "date": self.date,
            "is_movie": self.is_movie,
            "files": self.files,
            "missing": self.missing,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: dict) -> PhotoRecord:
        return cls(
            uuid=data["uuid"],
            original_filename=data.get("original_filename", ""),
            date=data.get("date", ""),
            is_movie=data.get("is_movie", False),
            files=data.get("files", []),
            missing=data.get("missing", False),
            error=data.get("error"),
        )


@dataclass
class Manifest:
    year: int
    month: int
    destination: str
    records: dict[str, PhotoRecord] = field(default_factory=dict)
    last_export: str | None = None

    @classmethod
    def load(cls, dest: Path, year: int, month: int) -> Manifest:
        path = manifest_path(dest, year, month)
        if not path.exists():
            return cls(year=year, month=month, destination=str(dest))
        with path.open(encoding="utf-8") as handle:
            data = json.load(handle)
        records = {
            uuid: PhotoRecord.from_dict(record)
            for uuid, record in data.get("photos", {}).items()
        }
        return cls(
            year=data.get("year", year),
            month=data.get("month", month),
            destination=data.get("destination", str(dest)),
            records=records,
            last_export=data.get("last_export"),
        )

    def save(self, dest: Path) -> Path:
        path = manifest_path(dest, self.year, self.month)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema_version": SCHEMA_VERSION,
            "year": self.year,
            "month": self.month,
            "destination": self.destination,
            "last_export": datetime.now().isoformat(timespec="seconds"),
            "photos": {uuid: record.to_dict() for uuid, record in self.records.items()},
        }
        # Write via a temp file so an interrupted run cannot leave a truncated
        # manifest, which would make verified photos look unexported.
        tmp = path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, sort_keys=True)
        tmp.replace(path)
        return path

    def record(self, record: PhotoRecord) -> None:
        self.records[record.uuid] = record


@dataclass
class VerifyResult:
    verified: list[str] = field(default_factory=list)
    not_in_manifest: list[str] = field(default_factory=list)
    missing_files: list[tuple[str, str]] = field(default_factory=list)  # (uuid, detail)
    size_mismatch: list[tuple[str, str]] = field(default_factory=list)
    no_files: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (
            self.not_in_manifest or self.missing_files or self.size_mismatch or self.no_files
        )

    @property
    def problem_count(self) -> int:
        return (
            len(self.not_in_manifest)
            + len(self.missing_files)
            + len(self.size_mismatch)
            + len(self.no_files)
        )


def verify(manifest: Manifest, dest: Path, uuids: list[str]) -> VerifyResult:
    """Check that every given photo has intact exported files on disk."""
    result = VerifyResult()

    for uuid in uuids:
        record = manifest.records.get(uuid)
        if record is None:
            result.not_in_manifest.append(uuid)
            continue
        if record.missing or record.error or not record.files:
            result.no_files.append(uuid)
            continue

        problem = False
        for entry in record.files:
            file_path = dest / entry["path"]
            if not file_path.exists():
                result.missing_files.append((uuid, entry["path"]))
                problem = True
                continue
            actual = file_path.stat().st_size
            expected = entry.get("size")
            if expected is not None and actual != expected:
                result.size_mismatch.append(
                    (uuid, f"{entry['path']} (expected {expected} bytes, found {actual})")
                )
                problem = True

        if not problem:
            result.verified.append(uuid)

    return result
