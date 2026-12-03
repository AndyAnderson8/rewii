"""ReWii's own updates: is there a newer release, and replacing the app with it.

Releases are published on GitHub with one single-file app per platform plus
``SHA256SUMS.txt`` (see the build workflow). Pre-releases count: every 0.x release
is one. A release whose title or notes say "urgent" (a serious bug was fixed) is
reported more loudly by the app.

Updating replaces the running single-file app (only when ReWii runs as one): the
new file is downloaded next to it, checked against ``SHA256SUMS.txt``, and swapped
in. On Windows a running .exe can't be overwritten but can be renamed, so the old one
is set aside as ``*.old`` and removed at the next start. ReWii then needs a restart.
"""

from __future__ import annotations

import os
import platform
import re
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import fileops, net
from .errors import ReWiiError
from .progress import CancelToken, ProgressFn

UPDATE_REPO = "AndyAnderson8/rewii"
SUMS = "SHA256SUMS.txt"
MAX_APP_BYTES = 300 * 1024 * 1024


class UpdateError(ReWiiError):
    pass


@dataclass
class UpdateInfo:
    current: str
    latest: str
    url: str  # the release page
    notes: str = ""
    urgent: bool = False
    assets: dict[str, str] = field(default_factory=dict)  # file name -> download URL

    @property
    def newer(self) -> bool:
        return _ver(self.latest) > _ver(self.current)


def _ver(v: str) -> tuple[int, int, int]:
    """``v0.2`` -> (0, 2, 0): always three numbers, so 0.2 and 0.2.0 compare equal."""
    a, b, c = ([int(x) for x in re.findall(r"\d+", v)] + [0, 0, 0])[:3]
    return a, b, c


def check_for_update(current: str) -> Optional[UpdateInfo]:
    """The newest ReWii release on GitHub (pre-releases included), or None when it can't
    be told (offline)."""
    try:
        rels = net.get_json(f"https://api.github.com/repos/{UPDATE_REPO}/releases?per_page=20")
    except Exception:  # noqa: BLE001 - offline is not an error here
        return None
    if not isinstance(rels, list):
        return None
    best: Optional[dict] = None
    for rel in rels:
        if not isinstance(rel, dict) or rel.get("draft") or not rel.get("tag_name"):
            continue
        if best is None or _ver(str(rel["tag_name"])) > _ver(str(best["tag_name"])):
            best = rel
    if best is None:
        return None
    text = f"{best.get('name') or ''}\n{best.get('body') or ''}"
    assets = {
        str(a.get("name")): str(a.get("browser_download_url"))
        for a in best.get("assets") or []
        if isinstance(a, dict) and a.get("name")
    }
    return UpdateInfo(
        current,
        str(best["tag_name"]).lstrip("v"),
        str(best.get("html_url") or ""),
        notes=str(best.get("body") or ""),
        urgent=bool(re.search(r"\burgent\b", text, re.I)),
        assets=assets,
    )


def asset_name() -> str:
    """The release file for this computer."""
    if sys.platform == "win32":
        return "rewii-windows-x86_64.exe"
    if sys.platform == "darwin":
        return "rewii-macos-arm64" if platform.machine().lower() in ("arm64", "aarch64") else "rewii-macos-x86_64"
    return "rewii-linux-x86_64"


def running_app() -> Optional[Path]:
    """The single-file app ReWii is running as, or None (running from source)."""
    if not getattr(sys, "frozen", False):
        return None
    return Path(sys.executable).resolve()


def can_update_itself() -> bool:
    return running_app() is not None


def remove_leftovers() -> None:
    """Delete what a previous update left next to the app: the ``*.old`` copy it set aside
    (Windows) and a download that never finished."""
    app = running_app()
    if app is not None:
        new = app.with_name(app.name + ".new")
        fileops.remove_quietly([app.with_name(app.name + ".old"), new, fileops.part_path(new)])


def install_update(info: UpdateInfo, progress: ProgressFn | None = None, cancel: CancelToken | None = None) -> Path:
    """Download the new app for this computer, check it, and put it in place of the running
    one. Returns its path; ReWii must be restarted to use it."""
    app = running_app()
    if app is None:
        raise UpdateError(
            "ReWii isn't running as the downloadable app, so it can't replace itself. "
            "Update it the way you installed it."
        )
    name = asset_name()
    url, sums_url = info.assets.get(name), info.assets.get(SUMS)
    if not url:
        raise UpdateError(f"The {info.latest} release has no {name} to download.")
    if not sums_url:
        raise UpdateError(
            f"The {info.latest} release has no checksum list, so ReWii won't install it. "
            "Download it from the release page instead."
        )
    sums = net.get_bytes(sums_url) or b""
    want = next(
        (
            ln.split()[0]
            for ln in sums.decode("utf-8", "replace").splitlines()
            if ln.split()[1:] and ln.split()[-1].lstrip("*") == name
        ),
        None,
    )
    if not want or not re.fullmatch(r"[0-9a-fA-F]{64}", want):
        raise UpdateError("The release's checksum list doesn't cover this download, so ReWii won't install it.")
    new = app.with_name(app.name + ".new")
    try:
        net.download(url, new, sha256=want.lower(), progress=progress, cancel=cancel, max_bytes=MAX_APP_BYTES)
    except net.ChecksumMismatch as e:
        raise UpdateError(
            "The download didn't match the release's checksum, so it wasn't installed. "
            "Try again, or download it from the release page."
        ) from e
    try:
        new.chmod(new.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        if sys.platform == "win32":
            old = app.with_name(app.name + ".old")
            old.unlink(missing_ok=True)
            os.replace(app, old)  # a running .exe can be renamed, not overwritten
            try:
                os.replace(new, app)
            except OSError:
                os.replace(old, app)  # put the working one back
                raise
        else:
            os.replace(new, app)
    except OSError as e:
        new.unlink(missing_ok=True)
        raise UpdateError(
            f"Couldn't replace {app.name}: {e.strerror or e}. Download it from the release page instead."
        ) from e
    return app
