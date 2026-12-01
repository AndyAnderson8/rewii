import hashlib
import io
import json
import zipfile

import httpx
import pytest

from rewii.core import config, net
from rewii.core import sysfiles as S
from rewii.core.layout import DriveLayout


@pytest.fixture
def lay(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "cache_dir", lambda: tmp_path / "cache")
    (tmp_path / "usb").mkdir()                 # the drive is plugged in
    yield DriveLayout(tmp_path / "usb")
    net.set_client(None)


def serve(routes):
    def handler(req):
        body = routes.get(str(req.url))
        if body is None:
            return httpx.Response(404)
        return httpx.Response(200, content=body if isinstance(body, bytes) else json.dumps(body).encode())
    net.set_client(httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True))


def _zip(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    return b.getvalue()


HACKS = "[Block Disc Updates]\nmaxversion=518\nminversion=512\namount=1\nhash=0x2c030000\npatch=0x60000000\n"
CUSTOM = "[Clock fix]\nmaxversion=610\nminversion=608\namount=1\nhash=0x7c0802a6\npatch=0x60000000\n"


def test_pinned_mismatch_refused(lay):
    serve({S.D2XL_MINI_URL: _zip({"x": b"tampered"})})
    with pytest.raises(S.SysFileError):
        S.stage_d2xl_mini(lay)


def test_d2xl_rejects_paths_outside_apps(lay, monkeypatch):
    z = _zip({"evil.txt": b"x"})
    monkeypatch.setattr(S, "D2XL_MINI_SHA256", hashlib.sha256(z).hexdigest())
    serve({S.D2XL_MINI_URL: z})
    with pytest.raises(S.SysFileError):
        S.stage_d2xl_mini(lay)


def test_update_check(lay):
    assert S.check_for_update("0.1.0") is None          # no repo configured
    serve({"https://api.github.com/repos/o/r/releases/latest": {"tag_name": "v0.2.0", "html_url": "u"}})
    u = S.check_for_update("0.1.0", "o/r")
    assert u.newer and u.latest == "0.2.0"
    assert not S.check_for_update("0.2.0", "o/r").newer
