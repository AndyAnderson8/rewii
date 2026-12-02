"""Nintendo's certificate chain, from Nintendo's update servers (NUS).

Every channel WAD carries Nintendo's public certificate chain (CA, CP, XS).
:func:`cert_chain` downloads it once with the Wii Menu 4.3U TMD and ticket,
checks Nintendo's signatures on it and caches it.

The HTTP calls go through :mod:`rewii.core.net`. Endpoints and the
``wii libnup/1.0`` User-Agent match libWiiPy's ``title/nus.py``.
"""
from __future__ import annotations

import contextlib
from typing import Optional

import httpx
from libWiiPy.title.cert import CertificateChain, verify_ca_cert, verify_cert_sig

from . import config, console, net
from .errors import ReWiiError
from .fileops import write_atomic

NUS_BASE = "http://nus.cdn.shop.wii.com/ccs/download/"
NUS_USER_AGENT = "wii libnup/1.0"

TMD_HEADER = 0x1E4
TMD_RECORD = 36
TICKET_SIZE = 0x2A4
CERT_RSA2048 = 0x300   # CP / XS certificates (signed by the 4096-bit CA)
CERT_RSA4096 = 0x400   # CA certificate (signed by Root)
MAX_META_BYTES = 1024 * 1024       # a TMD or cetk is a few KB


class NusError(ReWiiError):
    """A download from Nintendo's servers failed or didn't verify."""


# --------------------------------------------------------------------------- HTTP
def _url(title_id: str, name: str) -> str:
    return f"{NUS_BASE}{title_id.lower()}/{name}"


def _fetch(url: str, ok404: bool = False) -> Optional[bytes]:
    """GET a NUS file with the NUS User-Agent.

    Raises :class:`NusError` if the server sends more than ``MAX_META_BYTES``.
    """
    buf = bytearray()
    last_err: Exception | None = None
    what = f"{url.rsplit('/', 2)[-2]}/{url.rsplit('/', 1)[-1]}"
    for _attempt in range(2):
        buf.clear()
        try:
            with net.client().stream("GET", url, headers={"User-Agent": NUS_USER_AGENT}) as r:
                if r.status_code == 404 and ok404:
                    return None
                if r.status_code != 200:
                    raise NusError(f"Nintendo's server returned HTTP {r.status_code} for {what}")
                for chunk in r.iter_bytes(256 * 1024):
                    buf += chunk
                    if len(buf) > MAX_META_BYTES:
                        raise NusError(f"Nintendo's server sent too much data for {what}; "
                                       "the download is not genuine")
            return bytes(buf)
        except (httpx.HTTPError, httpx.InvalidURL) as e:
            last_err = e
    raise NusError(f"Could not reach Nintendo's update server: {last_err}")


def download_tmd(title_id: str, version: Optional[int] = None) -> bytes:
    """Raw TMD (with its certificates appended, as NUS serves it)."""
    name = "tmd" if version is None else f"tmd.{version}"
    data = _fetch(_url(title_id, name), ok404=True)
    if data is None:
        raise NusError(f"Title {title_id} v{version} does not exist on Nintendo's server")
    return data


def download_cetk(title_id: str) -> Optional[bytes]:
    """Raw ``cetk`` (ticket + certificates), or None if the title has no public ticket."""
    return _fetch(_url(title_id, "cetk"), ok404=True)


def tmd_length(raw_tmd: bytes) -> int:
    n = int.from_bytes(raw_tmd[0x1DE:0x1E0], "big")
    return TMD_HEADER + TMD_RECORD * n


def build_cert_chain(raw_tmd: bytes, cetk: bytes) -> bytes:
    """Assemble the WAD certificate chain (CA, CP, XS) from what NUS serves.

    NUS appends CP + CA certs after the TMD and XS + CA certs after the ticket.
    """
    tl = tmd_length(raw_tmd)
    cp = raw_tmd[tl:tl + CERT_RSA2048]
    xs = cetk[TICKET_SIZE:TICKET_SIZE + CERT_RSA2048]
    ca = cetk[TICKET_SIZE + CERT_RSA2048:TICKET_SIZE + CERT_RSA2048 + CERT_RSA4096]
    if len(cp) != CERT_RSA2048 or len(xs) != CERT_RSA2048 or len(ca) != CERT_RSA4096:
        raise NusError("Nintendo's server sent incomplete certificates")
    return ca + cp + xs


CERT_CHAIN_SIZE = CERT_RSA4096 + 2 * CERT_RSA2048        # CA + CP + XS = 2560 bytes
CERT_CHAIN_CACHE = "cert_chain.bin"


def _chain_signed(chain: CertificateChain) -> bool:
    """Nintendo's Root key signed the CA certificate, and the CA signed the other two."""
    return bool(verify_ca_cert(chain.ca_cert) and verify_cert_sig(chain.ca_cert, chain.tmd_cert)
                and verify_cert_sig(chain.ca_cert, chain.ticket_cert))


def _chain_ok(data: bytes) -> bool:
    """A complete chain whose signatures verify. NUS only speaks plain http, and the chain
    goes into every channel ReWii builds, so its shape alone is not enough."""
    if len(data) != CERT_CHAIN_SIZE:
        return False
    try:
        chain = CertificateChain()
        chain.load(data)
        return _chain_signed(chain)
    except Exception:  # noqa: BLE001 - libWiiPy raises assorted errors for bad data
        return False


def cert_chain() -> bytes:
    """Nintendo's public certificate chain (CA, CP, XS) that every WAD carries.

    Read from the cache; downloaded from NUS once (with the Wii Menu 4.3U TMD and
    ticket, through :mod:`rewii.core.net`) and cached atomically. Raises
    :class:`NusError` when it has to be downloaded and can't be.
    This is the one place ReWii gets the chain from.
    """
    p = config.cache_dir() / CERT_CHAIN_CACHE
    try:
        cached = p.read_bytes() if p.is_file() else b""
    except OSError:
        cached = b""
    if _chain_ok(cached):
        return cached
    menu = console.SYSMENU_43[(console.PLATFORM_WII, "NTSC-U")]
    raw_tmd = download_tmd(menu.nus_title_id, menu.version)
    cetk = download_cetk(menu.nus_title_id)
    if cetk is None:
        raise NusError("Nintendo's server didn't send the certificates")
    data = build_cert_chain(raw_tmd, cetk)
    if not _chain_ok(data):
        raise NusError("The certificates Nintendo's server sent aren't genuine (a Wi-Fi login page or a "
                       "proxy can cause this); not using them")
    with contextlib.suppress(OSError):          # a read-only cache only means downloading again
        write_atomic(p, data)
    return data
