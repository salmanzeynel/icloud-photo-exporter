"""Holds the currently-open Photos library.

osxphotos reads the whole library into memory when PhotosDB is constructed, so
the object is a snapshot. Anything that changes in Photos afterwards -- notably
originals downloaded from iCloud by --download-missing -- is invisible until the
library is opened again. This wrapper makes that reopen possible without
restarting the app.
"""

from __future__ import annotations

import threading


class LibrarySession:
    def __init__(self, opener):
        """opener() -> a fresh PhotosDB (or demo equivalent)"""
        self._opener = opener
        self._lock = threading.Lock()
        self._db = opener()

    @property
    def db(self):
        with self._lock:
            return self._db

    def reload(self) -> None:
        """Re-open the library, picking up anything Photos has changed."""
        fresh = self._opener()
        with self._lock:
            self._db = fresh
