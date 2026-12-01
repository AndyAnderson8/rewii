"""System helpers that aren't on the Open Shop Channel.

* d2xl cIOS installer for the Wii mini (hosted by wii.hacks.guide)

Downloads are pinned by SHA-256 where the file never changes.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from . import archive, config, net
from .errors import ReWiiError
from .layout import APPS_DIR, DriveLayout
from .progress import CancelToken, ProgressFn

D2XL_MINI_URL = "https://wii.hacks.guide/assets/files/d2xl-cios-installer-mini.zip"
D2XL_MINI_SHA256 = "c63659112453c6b2d8383d3bdeca5ad60c400781e571d9c32016528b594ab934"
D2XL_MINI_FOLDER = "d2x-cios-installer-mini"
MAX_BYTES = 64 * 1024 * 1024          # far more than the installer's zip


class SysFileError(ReWiiError):
    pass


def _fetch_pinned(url: str, sha256: str, name: str, progress: ProgressFn | None,
                  cancel: CancelToken | None) -> Path:
    """The file at ``url`` in the cache, downloaded unless a copy with the right hash is there."""
    p = config.cache_dir() / "sysfiles" / name
    if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == sha256:
        return p
    try:
        return net.download(url, p, sha256=sha256, progress=progress, cancel=cancel, max_bytes=MAX_BYTES)
    except net.ChecksumMismatch:
        raise SysFileError(f"{name}: the download doesn't match the known file - not using it") from None


def stage_d2xl_mini(layout: DriveLayout, progress: ProgressFn | None = None,
                    cancel: CancelToken | None = None) -> Path:
    """Put the Wii mini d2xl cIOS installer in apps/ (from wii.hacks.guide)."""
    layout.require_root()
    zpath = _fetch_pinned(D2XL_MINI_URL, D2XL_MINI_SHA256, "d2xl-cios-installer-mini.zip", progress, cancel)
    try:
        res = archive.extract_zip(zpath, layout.root, cancel=cancel)
    except archive.ArchiveError as e:
        raise SysFileError(f"the d2xl installer's zip can't be used ({e})") from e
    if not all(p.relative_to(layout.root.resolve()).parts[0].lower() == APPS_DIR for p in res.written):
        raise SysFileError("unexpected file in the d2xl zip")
    return layout.app_dir(D2XL_MINI_FOLDER)
