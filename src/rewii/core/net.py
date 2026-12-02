"""Shared HTTP helpers: one client, a polite User-Agent, on-disk caching, downloads."""

from __future__ import annotations

import errno
import hashlib
import shutil
import re
import json
import os
import time
from pathlib import Path
from typing import Optional
from collections.abc import Callable

import httpx

from .. import __version__
from . import config, fileops
from .progress import CancelToken, ProgressFn, Reporter
from .errors import ReWiiError

USER_AGENT = f"ReWii/{__version__} (+https://github.com/AndyAnderson8/rewii)"
TIMEOUT = httpx.Timeout(30.0, connect=15.0)


class NetError(ReWiiError):
    pass


class Unreachable(NetError):
    """The request never got an answer - nearly always no internet. (Trying another
    address on the same site right away is pointless.)"""


#: Hosts that only speak plain http. Everything fetched from them is verified by the
#: caller (Nintendo's update server: the certificate chain, whose signatures ``nus`` checks).
PLAIN_HTTP_HOSTS = frozenset({"nus.cdn.shop.wii.com"})


def _https_only(request: httpx.Request) -> None:
    """Runs for every request, redirects included: a download never continues over an
    unencrypted hop, where anyone on the network could swap the file."""
    if request.url.scheme != "https" and request.url.host not in PLAIN_HTTP_HOSTS:
        raise NetError(f"{request.url.host} isn't a secure (https) address; not downloading from it")


_client: Optional[httpx.Client] = None
#: Transport for the default client (None = real network). The test suite sets a
#: transport here that refuses every request, so nothing un-mocked reaches the internet.
transport: Optional[httpx.BaseTransport] = None


def client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT,
            follow_redirects=True,
            transport=transport,
            event_hooks={"request": [_https_only]},
        )
    return _client


def set_client(c: Optional[httpx.Client]) -> None:
    """Tests inject an httpx.Client with a MockTransport here."""
    global _client
    _client = c


MAX_BYTES = 64 * 1024**2
"""Default cap for in-memory downloads (:func:`get_bytes`, :func:`get_json`, :func:`cached`)."""


def _host(url: str) -> str:
    try:
        return httpx.URL(url).host or url
    except Exception:
        return url


def _unreachable(url: str, e: BaseException) -> NetError:
    """The error for a request that got no (whole) answer. Only a failure to connect at all
    is :class:`Unreachable`; a timeout or a dropped connection half-way may be a one-off."""
    detail = re.sub(r"^\[(Errno|WinError) -?\d+\]\s*", "", str(e)) or type(e).__name__
    kind = Unreachable if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)) else NetError
    return kind(f"Couldn't connect. Check your internet connection ({_host(url)}: {detail}).")


def get_bytes(url: str, ok404: bool = False, *, max_bytes: int | None = MAX_BYTES) -> bytes | None:
    """GET ``url`` into memory. ``None`` for a 404 when ``ok404``.

    Raises :class:`NetError` for other statuses, network problems, or a body
    larger than ``max_bytes`` (``None`` = unlimited).
    """
    buf = bytearray()
    try:
        with client().stream("GET", url) as r:
            if r.status_code == 404 and ok404:
                return None
            if r.status_code != 200:
                raise NetError(f"{_host(url)} answered with an error (HTTP {r.status_code}). Try again later.")
            for chunk in r.iter_bytes(256 * 1024):
                buf += chunk
                if max_bytes is not None and len(buf) > max_bytes:
                    raise NetError(f"{_host(url)} sent more data than expected")
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        raise _unreachable(url, e) from e
    return bytes(buf)


def get_json(url: str, *, max_bytes: int | None = MAX_BYTES):
    data = get_bytes(url, max_bytes=max_bytes)
    assert data is not None
    try:
        return json.loads(data)
    except ValueError as e:
        raise NetError(f"{_host(url)} sent invalid data") from e


def cached(
    url: str,
    name: str,
    max_age: float = 7 * 86400,
    refresh: bool = False,
    *,
    validate: Callable[[Path], bool] | None = None,
    max_bytes: int | None = MAX_BYTES,
) -> Path:
    """Download ``url`` into the cache as ``name`` unless a fresh copy exists.

    Falls back to a stale copy when offline. ``validate(path)`` is run on the
    downloaded file *before* it replaces the cached one: invalid data (a captive
    portal page, an error document) never overwrites a good copy and is never
    kept - the old copy is returned, or :class:`NetError` raised if there is none.
    """
    p = config.cache_dir() / name
    p.parent.mkdir(parents=True, exist_ok=True)
    fresh = p.exists() and (time.time() - p.stat().st_mtime) < max_age
    if fresh and not refresh:
        return p
    try:
        data = get_bytes(url, max_bytes=max_bytes)
        assert data is not None
    except NetError:
        if p.exists():
            return p
        raise
    tmp = fileops.part_path(p, unique=True)
    try:
        tmp.write_bytes(data)
        if validate is not None and not validate(tmp):
            tmp.unlink(missing_ok=True)
            if p.exists():
                return p
            raise NetError(f"{_host(url)} sent invalid data")
        tmp.replace(p)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return p


class ChecksumMismatch(NetError):
    """A download finished but isn't the file that was expected (nothing was kept)."""


DOWNLOAD_SPACE_MARGIN = 16 * 1024 * 1024  # leave some room for whatever else is writing


def download(
    url: str,
    dest: Path,
    *,
    sha256: str | None = None,
    progress: ProgressFn | None = None,
    cancel: CancelToken | None = None,
    max_bytes: int | None = None,
) -> Path:
    """Stream a download to ``dest`` with progress.

    ``sha256`` (hex) is checked before the file gets its real name: on a mismatch :class:`ChecksumMismatch` is raised and nothing is kept.
    ``max_bytes`` aborts (with :class:`NetError`) a download that is larger.
    """
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = fileops.part_path(dest)
    rep = Reporter(progress, cancel, message=f"Downloading {dest.name}")
    h = hashlib.sha256() if sha256 else None
    got = 0
    try:
        with client().stream("GET", url) as r:
            if r.status_code != 200:
                raise NetError(f"{_host(url)} answered with an error (HTTP {r.status_code}). Try again later.")
            try:
                length = int(r.headers.get("content-length") or 0)
            except ValueError:
                length = 0
            if max_bytes is not None and length > max_bytes:
                raise NetError(f"{dest.name}: the download is larger than expected")
            if length:
                # fail before downloading anything rather than after filling the disk
                free = shutil.disk_usage(dest.parent).free
                if free < length + DOWNLOAD_SPACE_MARGIN:
                    raise OSError(errno.ENOSPC, f"needs {length:,} bytes but only {free:,} are free", str(dest))
            rep.set_total(length)
            with open(tmp, "wb") as f:
                for chunk in r.iter_bytes(256 * 1024):
                    got += len(chunk)
                    if max_bytes is not None and got > max_bytes:
                        raise NetError(f"{dest.name}: the download is larger than expected")
                    f.write(chunk)
                    if h is not None:
                        h.update(chunk)
                    rep.advance(len(chunk))
    except (httpx.HTTPError, httpx.InvalidURL) as e:
        tmp.unlink(missing_ok=True)
        raise _unreachable(url, e) from e
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    if h is not None and sha256 and h.hexdigest() != sha256.lower():
        tmp.unlink(missing_ok=True)
        raise ChecksumMismatch(f"{dest.name}: checksum mismatch")
    os.replace(tmp, dest)
    return dest
