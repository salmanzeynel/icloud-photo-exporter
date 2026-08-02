# icloud-photo-exporter

Exports photos and videos from your macOS Photos library (synced via iCloud
Photos) into a plain local folder tree organised as `YYYY/MM/DD`, one month at a
time.

There are two ways to drive it: a **point-and-click app** where you pick a year,
then a month, then step through preview → export → verify → delete; and a **CLI**
that does the same thing one command at a time.

Deleting from the Photos library is a **separate, explicit step** that refuses to
run until the export for that month has been verified file-by-file.

```
~/PhotoArchive/
├── 2026/
│   └── 07/
│       ├── 03/
│       │   ├── IMG_4821.HEIC
│       │   ├── IMG_4821.mov          <- Live Photo video component
│       │   └── IMG_4822.HEIC
│       └── 15/
│           ├── IMG_4901.HEIC
│           ├── IMG_4901_edited.jpeg  <- edited version, if you edited it
│           └── IMG_4903.mov
├── .export-manifests/
│   └── 2026-07.json                  <- what was exported; gates deletion
└── .osxphotos_export.db              <- makes re-runs skip existing files
```

## Requirements

- macOS with the Photos app
- Python 3.10 or newer (verified on Python 3.14.6, macOS 26.6)
- **Full Disk Access** for whichever app you run this from (see below)

## Setup

```bash
cd ~/dev/icloud-photo-exporter
/opt/homebrew/bin/python3.14 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

The explicit interpreter path matters here: the `python3` on this Mac is the
system Python 3.9, which osxphotos does not support. Any Python 3.10+ works —
adjust the path if you install a different version.

You never need to activate the virtual environment. Both `photo-export-app` and
`photo-export` locate `.venv` themselves and run it, so they work from any
directory whether or not the venv is activated.

### Grant Full Disk Access (required)

macOS blocks reads of the Photos library database unless the app running this
script has Full Disk Access. Without it every command fails immediately with a
permission error.

1. Open **System Settings → Privacy & Security → Full Disk Access**
2. Enable the toggle for the app you run the script from — **Terminal**,
   **iTerm**, your IDE, or the **Claude** app
3. **Quit that app completely (Cmd-Q) and reopen it.** The permission is only
   picked up on a fresh launch

To confirm it worked:

```bash
.venv/bin/python -c "import osxphotos; print(len(osxphotos.PhotosDB().photos()), 'items')"
```

## The app

```bash
./photo-export-app
```

This scans your library, starts a small local server, and opens your browser.
You then:

1. **Pick a year** — only years that actually contain photos are shown, with
   item counts and sizes
2. **Pick a month** — same, with badges for months already exported and for items
   that live only in iCloud
3. **Work through the four steps** for that month — Preview, Export, Verify, and
   finally Delete

Progress from each step streams into a panel at the bottom of the window.

The **Delete** button stays disabled until the month is fully exported and
verified, and a message above it says exactly what is still outstanding — for
example `Blocked: 17 of 18 items are exported. 1 item is not stored on this Mac`.

If that message mentions items not stored on this Mac, tick **Download items not
stored on this Mac** in Step 2, export again, then press **Rescan** so the app
re-reads the library and sees the newly downloaded originals. Choosing it opens a
confirmation dialog that spells out the iCloud consequences and requires you to
type `DELETE 2022-02` exactly.

### Try it safely first

```bash
./photo-export-app --demo
```

Demo mode uses synthetic data. Your real library is never read, and deletion is
refused outright. Good for seeing the whole flow before pointing it at your
photos. It exports placeholder files to `~/PhotoArchive-demo`, which you can
delete freely.

### App options

| Option | Description |
| --- | --- |
| `--dest PATH` | Destination folder (default `~/PhotoArchive`) |
| `--demo` | Synthetic data; your library is not read |
| `--port N` | Listen on a specific port (default: pick a free one) |
| `--no-browser` | Don't open a browser automatically |
| `--library PATH` | Use a specific `.photoslibrary` |
| `--include-hidden` | Include the Hidden album |
| `--include-shared` | Include shared-album photos |

The server listens only on `127.0.0.1` and requires a random token that is
printed as part of the URL, so nothing else on your network — or in another
browser tab — can reach it. Press Ctrl-C in the terminal to stop it.

## The CLI

The command line does exactly the same work, if you prefer it or want to script
a backlog. It always works on a single month, in this order:
**dry run → export → verify → (optionally) delete.**

### 1. Preview a month

Copies nothing. Shows the per-day breakdown, sizes, and what it would skip.

```bash
./photo-export --year 2026 --month 7 --dry-run
```

### 2. Export

```bash
./photo-export --year 2026 --month 7
```

Safe to re-run: files already exported are skipped, so an interrupted run just
picks up where it left off.

By default this exports, for every item in the month:

| What | Notes |
| --- | --- |
| Original photos and videos | The untouched originals as they came off the camera |
| Live Photo video components | The paired `.mov` next to the still |
| Edited versions | `IMG_1234_edited.jpeg` — only if you edited the photo |
| RAW components | Both halves of a RAW+JPEG pair |

Edited versions and RAW files are included by default on purpose: if you later
delete the originals from Photos, anything not exported is gone. Use
`--skip-edited` / `--skip-raw` if you would rather not keep them.

### 3. Verify

Re-checks every item in the month against the manifest and confirms each
exported file is still on disk at the recorded size.

```bash
./photo-export --year 2026 --month 7 --verify
```

### 4. Delete from the Photos library (destructive)

> **This library syncs with iCloud Photos.** Deleting here removes the items from
> iCloud and from every device signed into your account — not just this Mac.
> Photos keeps them in **Recently Deleted for 30 days**, and after that they are
> permanently gone.

```bash
./photo-export --year 2026 --month 7 --confirm-delete
```

Before deleting anything, this:

1. Re-runs the full verification and **aborts if even one item** for the month is
   not exported, is missing files, or has a size mismatch
2. Prints exactly what will be deleted, and the iCloud warning
3. Requires you to type `DELETE 2026-07` (pass `--yes` to skip this in a script)
4. Hands the deletion to macOS PhotoKit, which may show its own confirmation

Only items the manifest verifies as exported are ever passed to the delete call.

### Photos not stored on this Mac

If you use "Optimise Mac Storage", some originals live only in iCloud. Those
**cannot be exported** without downloading them first, so they are reported and
counted separately — and **deletion is blocked while any remain unexported**.

To fetch them from iCloud during export:

```bash
./photo-export --year 2026 --month 7 --download-missing
```

This is slower and needs a network connection. It also needs Photos access:
**System Settings → Privacy & Security → Photos**.

## Options

| Option | Description |
| --- | --- |
| `--year YEAR` | Year to process (required) |
| `--month MONTH` | Month to process, 1–12 (required) |
| `--dest PATH` | Destination folder (default `~/PhotoArchive`) |
| `--library PATH` | A specific `.photoslibrary` (default: system library) |
| `--dry-run` | Preview only; copies nothing |
| `--verify` | Check a previous export; copies nothing |
| `--confirm-delete` | Destructive: delete the month from Photos after verifying |
| `--yes` | Skip the typed confirmation for `--confirm-delete` |
| `--skip-edited` | Do not export edited versions |
| `--skip-raw` | Do not export RAW components |
| `--download-missing` | Download originals not held on this Mac from iCloud |
| `--include-hidden` | Include the Hidden album |
| `--include-shared` | Include shared-album photos |

Shared-album and hidden photos are excluded by default. Shared photos belong to
someone else's library, so they are not yours to delete; hidden ones are hidden
deliberately.

## Working through a backlog

```bash
for m in 1 2 3 4 5 6 7 8 9 10 11 12; do
  ./photo-export --year 2025 --month "$m"
done
```

Verify each month, and keep deletion as a deliberate, one-month-at-a-time
decision made only after you have confirmed the export — ideally after you also
have a backup of the export folder itself.

## How re-runs stay cheap

Two independent records are kept in the destination folder:

- `.osxphotos_export.db` — osxphotos' own export database, which tracks each
  file's signature and skips anything already written
- `.export-manifests/YYYY-MM.json` — this tool's record of which photo produced
  which files, at which size. This is what `--verify` checks and what the delete
  step requires

The manifest is written atomically, so an interrupted run cannot leave a
truncated file that makes exported photos look unexported.

## Project layout

```
photo-export-app             app entry point
photo-export                 CLI entry point
photoexporter/
├── app.py                   app launcher
├── webapp.py                HTTP server, API, and its security controls
├── web/                     the interface (index.html, style.css, app.js)
├── inventory.py             year/month rollup for the picker
├── jobs.py                  background export/verify/delete jobs
├── cli.py                   argument parsing, output, confirmation prompts
├── library.py               opening the Photos library, month selection
├── exporter.py              the export itself, YYYY/MM/DD layout
├── manifest.py              manifest read/write and verification
├── deleter.py               PhotoKit deletion, kept deliberately separate
└── demo.py                  synthetic library for --demo
```

## Troubleshooting

**`Operation not permitted` / `authorization denied`** — Full Disk Access is not
granted, or the app was not restarted after granting it. See above.

**`Photos library access was not granted`** — only affects `--download-missing`
and `--confirm-delete`. Grant access under **Privacy & Security → Photos** and
restart the app.

**The Photos app is open** — not a problem for exporting, but close it before
deleting so the library is not mid-write.

**A photo fails to export** — the run continues and reports it at the end with a
non-zero exit code. That photo stays unverified, so it will block deletion for
the month until it exports cleanly.
