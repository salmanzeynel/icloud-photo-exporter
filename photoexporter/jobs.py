"""Background jobs for the web UI.

Exports can take minutes, so the browser starts a job and polls it for progress.
Only one job runs at a time -- concurrent exports into the same folder, or a
delete racing an export, would undermine the verification the delete gate relies
on.
"""

from __future__ import annotations

import threading
import traceback
import uuid as uuid_mod
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import manifest as manifest_mod
from .deleter import DeletionError, delete_photos
from .exporter import ExportSettings, export_month

KINDS = ("dry_run", "export", "verify", "delete")


@dataclass
class Job:
    id: str
    kind: str
    year: int
    month: int
    status: str = "running"  # running | done | failed
    lines: list[str] = field(default_factory=list)
    result: dict = field(default_factory=dict)
    started: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    finished: str | None = None

    def log(self, message: str) -> None:
        self.lines.append(message)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "year": self.year,
            "month": self.month,
            "status": self.status,
            "lines": list(self.lines),
            "result": self.result,
            "started": self.started,
            "finished": self.finished,
        }


class JobRunner:
    def __init__(self, dest: Path, photo_source, on_finish=None):
        """photo_source(year, month) -> list[PhotoInfo]"""
        self.dest = dest
        self.photo_source = photo_source
        self.on_finish = on_finish
        self.jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._active: str | None = None

    def active_job(self) -> Job | None:
        with self._lock:
            return self.jobs.get(self._active) if self._active else None

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def start(self, kind: str, year: int, month: int, **options) -> Job:
        if kind not in KINDS:
            raise ValueError(f"unknown job kind: {kind}")

        with self._lock:
            active = self.jobs.get(self._active) if self._active else None
            if active and active.status == "running":
                raise RuntimeError("Another job is already running.")
            job = Job(id=uuid_mod.uuid4().hex[:12], kind=kind, year=year, month=month)
            self.jobs[job.id] = job
            self._active = job.id

        thread = threading.Thread(target=self._run, args=(job, options), daemon=True)
        thread.start()
        return job

    def _run(self, job: Job, options: dict) -> None:
        try:
            handler = {
                "dry_run": self._run_export,
                "export": self._run_export,
                "verify": self._run_verify,
                "delete": self._run_delete,
            }[job.kind]
            handler(job, options)
            if job.status == "running":
                job.status = "done"
        except Exception as exc:  # noqa: BLE001 - surfaced to the UI
            job.status = "failed"
            job.log(f"ERROR: {type(exc).__name__}: {exc}")
            job.result.setdefault("error", str(exc))
            traceback.print_exc()
        finally:
            job.finished = datetime.now().isoformat(timespec="seconds")
            if self.on_finish:
                try:
                    self.on_finish(job)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()

    # --- handlers -------------------------------------------------------

    def _run_export(self, job: Job, options: dict) -> None:
        dry_run = job.kind == "dry_run"
        job.log(f"{'Previewing' if dry_run else 'Exporting'} {job.year:04d}-{job.month:02d}")

        photos = self.photo_source(job.year, job.month)
        job.log(f"Selected {len(photos)} items from the library.")
        if not photos:
            job.result = {"exported": 0, "skipped": 0, "missing": 0, "errors": 0, "photos": 0}
            job.log("Nothing to do.")
            return

        settings = ExportSettings(
            dest=self.dest,
            dry_run=dry_run,
            include_edited=options.get("include_edited", True),
            include_raw=options.get("include_raw", True),
            download_missing=options.get("download_missing", False),
        )

        summary, manifest = export_month(photos, settings, job.year, job.month)

        if not dry_run:
            path = manifest.save(self.dest)
            job.log(f"Manifest written to {path}")

        verb = "Would write" if dry_run else "Wrote"
        job.log(f"{verb} {len(summary.exported)} files.")
        job.log(f"Skipped {len(summary.skipped)} already-exported files.")

        if summary.missing:
            job.log(f"{len(summary.missing)} items are not stored on this Mac:")
            for _uuid, name in summary.missing[:20]:
                job.log(f"    - {name}")
            if len(summary.missing) > 20:
                job.log(f"    ... and {len(summary.missing) - 20} more")
            job.log("These were NOT exported. Deletion stays blocked until they are.")

        for target, message in summary.errors[:20]:
            job.log(f"ERROR {target}: {message}")

        job.result = {
            "exported": len(summary.exported),
            "skipped": len(summary.skipped),
            "missing": len(summary.missing),
            "errors": len(summary.errors),
            "bytes": summary.total_bytes,
            "photos": len(photos),
            "dry_run": dry_run,
        }
        if dry_run:
            job.log("Preview only -- nothing was copied and nothing was deleted.")

    def _run_verify(self, job: Job, options: dict) -> dict:
        job.log(f"Verifying {job.year:04d}-{job.month:02d} against the manifest")

        photos = self.photo_source(job.year, job.month)
        manifest = manifest_mod.Manifest.load(self.dest, job.year, job.month)

        if not manifest.records:
            job.log("No manifest for this month. Export it first.")
            job.result = {"ok": False, "verified": 0, "total": len(photos),
                          "problems": len(photos), "reason": "no manifest"}
            return job.result

        uuids = [p.uuid for p in photos]
        result = manifest_mod.verify(manifest, self.dest, uuids)

        job.log(f"Verified {len(result.verified)} of {len(uuids)} items.")
        self._log_problems(job, result)

        if result.ok:
            job.log("All items are exported and intact on disk.")
        else:
            job.log(f"Verification FAILED: {result.problem_count} problem(s).")

        job.result = {
            "ok": result.ok,
            "verified": len(result.verified),
            "total": len(uuids),
            "problems": result.problem_count,
            "verified_uuids": result.verified,
        }
        return job.result

    def _run_delete(self, job: Job, options: dict) -> None:
        # Deletion always re-verifies here, regardless of what the UI believed.
        # The browser is not trusted to decide that the export is safe.
        verify_result = self._run_verify(job, options)
        job.result = {}

        if not verify_result.get("ok"):
            job.status = "failed"
            job.log("")
            job.log("Refusing to delete: this month is not fully verified.")
            job.log("Nothing was deleted.")
            job.result = {"deleted": 0, "refused": True, "reason": "verification failed"}
            return

        photos = self.photo_source(job.year, job.month)
        expected = {p.uuid for p in photos}
        verified = [u for u in verify_result["verified_uuids"] if u in expected]

        if len(verified) != len(photos):
            job.status = "failed"
            job.log("Refusing to delete: verified set does not cover the month.")
            job.result = {"deleted": 0, "refused": True, "reason": "set mismatch"}
            return

        job.log("")
        job.log(f"Deleting {len(verified)} items from the Photos library...")
        job.log("This removes them from iCloud and every device on your account.")

        try:
            deletion = delete_photos(verified)
        except DeletionError as exc:
            job.status = "failed"
            job.log(str(exc))
            job.result = {"deleted": 0, "refused": True, "reason": str(exc)}
            return

        job.log(f"Deleted {deletion.deleted} of {deletion.requested} items.")
        if deletion.not_found:
            job.log(f"{len(deletion.not_found)} item(s) were not found (already deleted?).")
        job.log("They are in Photos > Recently Deleted for 30 days.")
        job.log(f"Your export remains at {self.dest}")

        job.result = {
            "deleted": deletion.deleted,
            "requested": deletion.requested,
            "not_found": len(deletion.not_found),
            "refused": False,
        }

    @staticmethod
    def _log_problems(job: Job, result: manifest_mod.VerifyResult) -> None:
        buckets = (
            ("Never exported", result.not_in_manifest, lambda u: u),
            ("Exported no files", result.no_files, lambda u: u),
            ("Files gone", result.missing_files, lambda e: f"{e[0]}: {e[1]}"),
            ("Wrong size", result.size_mismatch, lambda e: f"{e[0]}: {e[1]}"),
        )
        for title, entries, formatter in buckets:
            if not entries:
                continue
            job.log(f"  {title}: {len(entries)}")
            for entry in entries[:10]:
                job.log(f"    - {formatter(entry)}")
            if len(entries) > 10:
                job.log(f"    ... and {len(entries) - 10} more")
