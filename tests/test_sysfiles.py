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


# --------------------------------------------------------------------------- ReWii's own updates
def test_update_check_counts_prereleases_and_urgent_ones(lay):
    from rewii.core import update as U
    assert U.check_for_update("0.1.0", "o/r") is None                   # offline: nothing to say
    serve({"https://api.github.com/repos/o/r/releases?per_page=20": [
        {"tag_name": "v0.3.0", "draft": True},
        {"tag_name": "v0.2.1", "prerelease": True, "name": "ReWii v0.2.1", "body": "Urgent: fixes X",
         "html_url": "u", "assets": [{"name": "SHA256SUMS.txt", "browser_download_url": "s"}]},
        {"tag_name": "v0.2.0", "prerelease": True}]})
    u = U.check_for_update("0.1.0", "o/r")
    assert u.newer and u.latest == "0.2.1" and u.urgent and u.assets == {"SHA256SUMS.txt": "s"}
    assert not U.check_for_update("0.2.1", "o/r").newer


def test_update_replaces_the_running_app_after_checking_it(lay, tmp_path, monkeypatch):
    import sys
    from rewii.core import update as U
    app = tmp_path / "bin" / "rewii"
    app.parent.mkdir()
    app.write_bytes(b"old app")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(app))
    name = U.asset_name()
    new = b"new app"
    good = f"{hashlib.sha256(new).hexdigest()}  {name}\n".encode()
    info = U.UpdateInfo("0.1.0", "0.2.0", "u", assets={name: "https://x/app", U.SUMS: "https://x/sums"})
    serve({"https://x/app": new, "https://x/sums": f"{'0' * 64}  {name}\n".encode()})
    with pytest.raises(net.ChecksumMismatch):                            # tampered: refused
        U.install_update(info)
    assert app.read_bytes() == b"old app" and not app.with_name("rewii.new").exists()
    serve({"https://x/app": new, "https://x/sums": good})
    assert U.install_update(info) == app.resolve()
    assert app.read_bytes() == b"new app"
    U.remove_leftovers()
    assert sorted(p.name for p in app.parent.iterdir()) == ["rewii"]
    monkeypatch.setattr(sys, "frozen", False)
    with pytest.raises(U.UpdateError):                                   # from source: can't
        U.install_update(info)
