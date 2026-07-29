"""Deleting photos from the Photos library, via PhotoKit.

This is deliberately kept apart from the export code. Deleting here removes
items from iCloud Photos and therefore from every device signed into the same
account. Photos puts them in "Recently Deleted" for 30 days, which is the only
safety net -- after that they are gone.

Nothing in this module runs unless the caller has already verified the export
against the manifest.
"""

from __future__ import annotations

from dataclasses import dataclass


class DeletionError(Exception):
    """Raised when the deletion could not be carried out."""


PHOTOS_PERMISSION_HELP = """
Photos library access was not granted, so nothing was deleted.

  1. Open System Settings > Privacy & Security > Photos
  2. Enable full library access for the app you are running this from
  3. Quit that app completely (Cmd-Q) and reopen it

Nothing has been changed in your Photos library.
""".strip()


@dataclass
class DeletionResult:
    requested: int
    deleted: int
    not_found: list[str]


def _local_identifier(uuid: str) -> str:
    """PhotoKit addresses assets as '<uuid>/L0/001'."""
    return f"{uuid}/L0/001"


def delete_photos(uuids: list[str]) -> DeletionResult:
    """Move the given photos to Photos' Recently Deleted album.

    Raises DeletionError rather than partially proceeding if anything about the
    request looks wrong.
    """
    if not uuids:
        return DeletionResult(requested=0, deleted=0, not_found=[])

    try:
        import Photos
        from Foundation import NSArray
    except ImportError as exc:  # pragma: no cover - pyobjc is a hard dependency
        raise DeletionError(f"PhotoKit bindings unavailable: {exc}") from exc

    from osxphotos.photokit import request_photokit_authorization

    if not request_photokit_authorization():
        raise DeletionError(PHOTOS_PERMISSION_HELP)

    identifiers = NSArray.arrayWithArray_([_local_identifier(uuid) for uuid in uuids])
    fetch_result = Photos.PHAsset.fetchAssetsWithLocalIdentifiers_options_(identifiers, None)

    assets = [fetch_result.objectAtIndex_(index) for index in range(fetch_result.count())]
    found_uuids = {str(asset.localIdentifier()).split("/")[0] for asset in assets}
    not_found = [uuid for uuid in uuids if uuid not in found_uuids]

    if not assets:
        raise DeletionError(
            "None of the requested photos could be found in the Photos library; "
            "nothing was deleted."
        )

    library = Photos.PHPhotoLibrary.sharedPhotoLibrary()
    asset_array = NSArray.arrayWithArray_(assets)

    def change_block() -> None:
        Photos.PHAssetChangeRequest.deleteAssets_(asset_array)

    success, error = library.performChangesAndWait_error_(change_block, None)

    if not success:
        detail = str(error.localizedDescription()) if error else "unknown error"
        raise DeletionError(f"Photos refused the deletion: {detail}")

    return DeletionResult(requested=len(uuids), deleted=len(assets), not_found=not_found)
