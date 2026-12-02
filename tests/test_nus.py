"""Tests for rewii.core.nus with a mocked NUS (no network)."""
from __future__ import annotations


import httpx
import pytest
from libWiiPy.title import Title

from rewii.core import net, nus

from test_wad import CERTS, make_title  # noqa: E402  (tests dir is on sys.path)

CA, CP, XS = CERTS[:0x400], CERTS[0x400:0x700], CERTS[0x700:0xA00]
REAL_CHAIN_SIGNED = nus._chain_signed
MENU_PATH = "0000000100000002"


class FakeNus:
    """Serves synthetic titles the way NUS does: tmd(+CP+CA) and cetk(ticket+XS+CA)."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.requests: list[httpx.Request] = []

    def add(self, title: Title) -> None:
        tid = title.tmd.title_id.lower()
        self.files[f"{tid}/tmd.{title.tmd.title_version}"] = title.tmd.dump() + CP + CA
        self.files[f"{tid}/cetk"] = title.ticket.dump() + XS + CA

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = request.url.path.split("/ccs/download/", 1)[1]
        if key in self.files:
            return httpx.Response(200, content=self.files[key])
        return httpx.Response(404)


@pytest.fixture
def fake(monkeypatch):
    f = FakeNus()
    net.set_client(httpx.Client(transport=httpx.MockTransport(f.handler)))
    # synthetic certificates can't carry Nintendo's real signatures
    monkeypatch.setattr(nus, "_chain_signed", lambda chain: True)
    yield f
    net.set_client(None)


def menu() -> Title:
    return make_title(MENU_PATH, version=513, ios=80, region=1, name=None, fakesign=False)


def test_cert_chain_layout():
    t = menu()
    raw_tmd = t.tmd.dump() + CP + CA
    cetk = t.ticket.dump() + XS + CA
    assert nus.build_cert_chain(raw_tmd, cetk) == CA + CP + XS


def test_cert_chain_is_fetched_through_net_once_and_cached(fake):
    """The chain every new channel embeds comes from NUS via rewii.core.net (mockable,
    cancellable) - not through libWiiPy's own requests calls - and is cached."""
    from rewii.core import config
    from rewii.core.channels import fetch_cert_chain
    from rewii.core.forwarder import ForwarderError
    with pytest.raises(ForwarderError, match="internet"):       # nothing cached, server has nothing
        fetch_cert_chain()
    fake.add(menu())
    chain = nus.cert_chain()
    assert chain == CA + CP + XS and len(chain) == nus.CERT_CHAIN_SIZE
    assert all(r.headers["user-agent"] == nus.NUS_USER_AGENT for r in fake.requests)
    cache = config.cache_dir() / nus.CERT_CHAIN_CACHE
    assert cache.read_bytes() == chain and not list(cache.parent.glob("*part*"))
    n = len(fake.requests)
    assert {r.url.path.rsplit("/", 1)[1] for r in fake.requests[-2:]} == {"tmd.513", "cetk"}
    assert nus.cert_chain() == chain and fetch_cert_chain() == chain and len(fake.requests) == n
    cache.write_bytes(b"cut off")                               # a damaged cache is replaced
    assert nus.cert_chain() == chain and cache.read_bytes() == chain


def test_login_page_instead_of_certificates_is_a_nus_error(fake):
    html = b"<html><body>Please log in to the hotel Wi-Fi</body></html>"
    fake.files[f"{MENU_PATH}/tmd.513"] = html
    fake.files[f"{MENU_PATH}/cetk"] = html
    with pytest.raises(nus.NusError):
        nus.cert_chain()
    fake.files[f"{MENU_PATH}/cetk"] = bytes(nus.MAX_META_BYTES + 1)   # endless/oversized body
    with pytest.raises(nus.NusError, match="too much"):
        nus.cert_chain()


def test_a_certificate_chain_that_is_not_nintendos_is_refused(fake, monkeypatch):
    """NUS is plain http: a chain of the right shape but without Nintendo's signatures
    (a proxy, a hostile network) must never be cached or built into a channel."""
    from rewii.core import config
    monkeypatch.setattr(nus, "_chain_signed", REAL_CHAIN_SIGNED)
    fake.add(menu())
    assert not nus._chain_ok(CA + CP + XS)
    with pytest.raises(nus.NusError, match="aren't genuine"):
        nus.cert_chain()
    assert not (config.cache_dir() / nus.CERT_CHAIN_CACHE).exists()
