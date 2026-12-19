"""Keeps real client details out of the one folder Claude can see.

The adviser tells the app which folder Claude works in (Settings). Finished
documents with the real details put back, and copies of the key file, are
refused if they would land in that folder or anywhere under it.
"""
import os
from pathlib import Path

SYNC_MARKERS = ("onedrive", "dropbox", "google drive", "googledrive", "icloud", "sharepoint")


def _real(p) -> Path:
    return Path(os.path.realpath(os.path.expanduser(str(p))))


def _key(p: Path) -> str:
    # Windows and macOS folders ignore letter case; treat every path that way.
    return os.path.normcase(str(p)).lower()


def inside(path, parent) -> bool:
    """True when path is the parent folder itself or anywhere under it."""
    if not path or not parent:
        return False
    a, b = _key(_real(path)), _key(_real(parent))
    return a == b or a.startswith(b.rstrip("\\/") + os.sep)


def blocked(path, claude_dir, what: str):
    """An error message when real details would be saved where Claude can see them, else None."""
    if inside(path, claude_dir):
        return (f"{what} can't be saved in Claude's working folder ({claude_dir}) or a folder inside it, "
                "because Claude would be able to read the real client details. Choose a different folder.")
    return None


def synced(path):
    """The name of the cloud service a folder looks like it syncs to, or None."""
    if not path:
        return None
    full = _key(_real(path))
    roots = [os.environ.get(k) for k in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer")]
    if any(r and inside(path, r) for r in roots):
        return "OneDrive"
    for m, label in zip(SYNC_MARKERS, ("OneDrive", "Dropbox", "Google Drive", "Google Drive", "iCloud", "SharePoint")):
        if m in full:
            return label
    return None


def sync_warning(path, what: str):
    svc = synced(path)
    if svc:
        return (f"{what} looks like it is in a {svc} folder, which copies files to the cloud. "
                "Check that is allowed for client details before you rely on it.")
    return None
