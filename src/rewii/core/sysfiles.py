"""System helpers that aren't on the Open Shop Channel.

* d2xl cIOS installer for the Wii mini (hosted by wii.hacks.guide)
* ReWii's own update check

Downloads are pinned by SHA-256 where the file never changes.
"""
from __future__ import annotations

import hashlib
import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import net
from . import config
from .layout import APPS_DIR, DriveLayout
from .progress import CancelToken, ProgressFn
from .errors import ReWiiError

D2XL_MINI_URL = "https://wii.hacks.guide/assets/files/d2xl-cios-installer-mini.zip"
D2XL_MINI_SHA256 = "c63659112453c6b2d8383d3bdeca5ad60c400781e571d9c32016528b594ab934"

# Set this once ReWii has a public GitHub repo ("owner/name"); empty disables the check.
UPDATE_REPO = "AndyAnderson8/rewii"


class SysFileError(ReWiiError):
    pass


def _fetch_pinned(url: str, sha256: str, name: str, progress: ProgressFn | None,
                  cancel: CancelToken | None) -> bytes:
    p = config.cache_dir() / "sysfiles" / name
    if p.is_file() and hashlib.sha256(p.read_bytes()).hexdigest() == sha256:
        return p.read_bytes()
    try:
        net.download(url, p, sha256=sha256, progress=progress, cancel=cancel)
    except net.ChecksumMismatch:
        raise SysFileError(f"{name}: the download doesn't match the known file - not using it") from None
    return p.read_bytes()


# --------------------------------------------------------------------------- HackMii
HACKMII_META = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<app version="1">
  <name>HackMii Installer</name>
  <coder>Team Twiizers</coder>
  <version>1.2</version>
  <short_description>Install/update the Homebrew Channel and BootMii</short_description>
  <long_description>Staged by ReWii. Use it to update or reinstall the Homebrew Channel, or to install/remove BootMii.</long_description>
  <ahb_access/>
</app>
"""


def stage_d2xl_mini(layout: DriveLayout, progress: ProgressFn | None = None,
                    cancel: CancelToken | None = None) -> Path:
    """Put the Wii mini d2xl cIOS installer in apps/ (from wii.hacks.guide)."""
    layout.require_root()
    data = _fetch_pinned(D2XL_MINI_URL, D2XL_MINI_SHA256, "d2xl-cios-installer-mini.zip", progress, cancel)
    root = layout.require_root().resolve()
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            target = (layout.root / info.filename).resolve()
            if root not in target.parents or not info.filename.startswith(APPS_DIR + "/"):
                raise SysFileError("unexpected file in the d2xl zip")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(zf.read(info))
    return layout.app_dir("d2x-cios-installer-mini")


# --------------------------------------------------------------------------- ReWii update check
@dataclass
class UpdateInfo:
    current: str
    latest: str
    url: str

    @property
    def newer(self) -> bool:
        return _ver(self.latest) > _ver(self.current)


def _ver(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)


def check_for_update(current: str, repo: str = "") -> Optional[UpdateInfo]:
    """Latest ReWii release on GitHub, or None (no repo configured / offline)."""
    repo = repo or UPDATE_REPO
    if not repo:
        return None
    try:
        rel = net.get_json(f"https://api.github.com/repos/{repo}/releases/latest")
    except Exception:
        return None
    tag = str(rel.get("tag_name") or "")
    if not tag:
        return None
    return UpdateInfo(current, tag.lstrip("v"), str(rel.get("html_url") or ""))
