"""The GameCube channels' Wii Menu tile: the case and disc in 3D (core.gctile)."""

import io
import math
import struct

import pytest
from PIL import Image

from rewii.core import gcforwarder as GC
from rewii.core import gctile as T


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _full() -> bytes:
    """A full cover like GameTDB's: back (blue), spine (green), front (red), 1024 x 680."""
    img = Image.new("RGB", (1024, 680), (20, 40, 200))
    fw = round(680 * 13.6 / 19.1)
    img.paste((30, 160, 40), (1024 - fw - 56, 0, 1024 - fw, 680))
    img.paste((200, 30, 40), (1024 - fw, 0, 1024, 680))
    return _png(img)


def _disc() -> bytes:
    img = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
    from PIL import ImageDraw

    ImageDraw.Draw(img).ellipse((0, 0, 159, 159), fill=(220, 220, 40, 255))
    return _png(img)


COVER = _png(Image.new("RGB", (160, 224), (200, 30, 40)))


# --------------------------------------------------------------------------- reading it back
def _files(raw: bytes) -> dict[str, bytes]:
    return {n: raw[o : o + s] for n, (o, s) in GC._u8_files(raw).items()}


def _layout(lyt: bytes):
    """(texture names, material names and their texture, panes: name -> (kind, material))."""
    assert lyt[:4] == b"RLYT" and struct.unpack(">I", lyt[8:12])[0] == len(lyt)
    nsec = struct.unpack(">H", lyt[14:16])[0]
    p, textures, materials, panes, depth = 16, [], [], {}, 0
    for _ in range(nsec):
        kind, size = struct.unpack(">4sI", lyt[p : p + 8])
        s = lyt[p : p + size]
        if kind == b"txl1":
            n = struct.unpack(">H", s[8:10])[0]
            for i in range(n):
                o = 12 + struct.unpack(">I", s[12 + 8 * i : 16 + 8 * i])[0]
                textures.append(s[o : s.index(b"\0", o)].decode())
        elif kind == b"mat1":
            n = struct.unpack(">H", s[8:10])[0]
            for i in range(n):
                o = struct.unpack(">I", s[12 + 4 * i : 16 + 4 * i])[0]
                materials.append((s[o : o + 20].split(b"\0")[0].decode(), struct.unpack(">H", s[o + 64 : o + 66])[0]))
        elif kind in (b"pan1", b"pic1"):
            name = s[12:28].split(b"\0")[0].decode()
            assert name not in panes
            panes[name] = (kind, struct.unpack(">H", s[0x5C:0x5E])[0] if kind == b"pic1" else None)
        elif kind == b"pas1":
            depth += 1
        elif kind == b"pae1":
            depth -= 1
        p += size
    assert p == len(lyt) and depth == 0
    return textures, materials, panes


def _anim(lan: bytes):
    """(frames, {(name, is material): {(tag, target): keys}})."""
    assert lan[:4] == b"RLAN" and struct.unpack(">I", lan[8:12])[0] == len(lan)
    pai = 16
    frames, loop, _, _nt, ne, eo = struct.unpack(">HBBHHI", lan[pai + 8 : pai + 20])
    assert loop == 1
    out = {}
    for i in range(ne):
        e = pai + struct.unpack(">I", lan[pai + eo + 4 * i : pai + eo + 4 * i + 4])[0]
        name = lan[e : e + 20].split(b"\0")[0].decode()
        ntag, is_mat = lan[e + 20], lan[e + 21]
        tracks = {}
        for t in range(ntag):
            to = e + struct.unpack(">I", lan[e + 24 + 4 * t : e + 28 + 4 * t])[0]
            tag, n = lan[to : to + 4], lan[to + 4]
            for q in range(n):
                a = to + struct.unpack(">I", lan[to + 8 + 4 * q : to + 12 + 4 * q])[0]
                _idx, target, typ, _, nk, _, ko = struct.unpack(">BBBBHHI", lan[a : a + 12])
                assert typ == 2
                tracks[(tag, target)] = [
                    struct.unpack(">3f", lan[a + ko + 12 * k : a + ko + 12 * k + 12]) for k in range(nk)
                ]
        out[(name, bool(is_mat))] = tracks
    return frames, out


def _hermite(keys, f: float) -> float:
    if f <= keys[0][0]:
        return keys[0][1]
    for (f0, v0, s0), (f1, v1, s1) in zip(keys, keys[1:]):
        if f0 <= f <= f1:
            n = f1 - f0
            s = (f - f0) / n
            return (
                (2 * s**3 - 3 * s**2 + 1) * v0
                + (s**3 - 2 * s**2 + s) * n * s0
                + (-2 * s**3 + 3 * s**2) * v1
                + (s**3 - s**2) * n * s1
            )
    return keys[-1][1]


def _tpl_size(tpl: bytes) -> tuple[int, int, int]:
    ih = struct.unpack(">I", tpl[0x0C:0x10])[0]
    h, w, fmt = struct.unpack(">HHI", tpl[ih : ih + 8])
    return w, h, fmt


# --------------------------------------------------------------------------- the tile
@pytest.fixture(scope="module")
def tile() -> bytes:
    return T.tile(COVER, _full(), _disc())


def test_everything_the_layout_and_animation_name_exists(tile):
    files = _files(tile)
    textures, materials, panes = _layout(files["icon.brlyt"])
    for t in textures:
        assert t in files and files[t][:4] == bytes.fromhex("0020af30")
    for _name, tex in materials:
        assert tex < len(textures)
    for kind, mat in panes.values():
        assert kind == b"pan1" or mat < len(materials)
    frames, anims = _anim(files["icon.brlan"])
    names = {m for m, _t in materials}
    for (name, is_mat), tracks in anims.items():
        assert name in (names if is_mat else panes)
        for keys in tracks.values():
            assert keys == sorted(keys, key=lambda k: k[0]) and all(0 <= k[0] <= frames for k in keys)
            assert all(math.isfinite(x) for k in keys for x in k)


def test_it_stays_within_what_the_wii_menu_takes(tile):
    """Bigger tiles crash the Wii Menu at start-up, and it doesn't play an animation of
    479 frames or more (both seen in Dolphin's Wii Menu)."""
    assert len(tile) <= T.MAX_TILE <= 93_920
    frames, _ = _anim(_files(tile)["icon.brlan"])
    assert frames == 420
    # the sizes don't depend on the pictures: big, detailed ones make the same tile size
    import os

    noise = Image.frombytes("RGB", (1024, 680), os.urandom(1024 * 680 * 3))
    assert len(T.tile(COVER, _png(noise), _png(noise.resize((160, 160)).convert("RGBA")))) == len(tile)


def test_the_animation_follows_the_poses(tile):
    """Every keyframed value is where the pose puts it, at every frame, within a fraction
    of a pixel."""
    _, anims = _anim(_files(tile)["icon.brlan"])
    for i in (0, 3, 7):
        tracks = anims[(f"P_front{i}", False)]
        for f in range(0, 421, 7):
            face = T.front_strip(i, T.case_angle(f / 60))
            assert abs(_hermite(tracks[(b"RLPA", T.TX)], f) - face.x) < 0.05
            assert abs(_hermite(tracks[(b"RLPA", T.SX)], f) - face.sx) < 0.005
    rot = anims[("P_disc", False)][(b"RLPA", T.ROT)]
    assert abs(_hermite(rot, 300) - T.disc_rot(5.0)) < 0.01


def test_the_front_is_drawn_in_perspective():
    """Turned with its spine toward us, the front's near (left) side is taller than its far
    side; its strips meet edge to edge, and it faces away (0 wide) when turned past its edge."""
    a = T.TILT
    strips = [T.front_strip(i, a) for i in range(T.STRIPS)]
    assert strips[0].sy > strips[-1].sy > 0.9
    w = T.CASE_W / T.STRIPS
    for s0, s1 in zip(strips, strips[1:]):
        assert abs((s0.x + s0.sx * w / 2) - (s1.x - s1.sx * w / 2)) < 1e-6
    assert T.spine(a).sx > 0  # the spine shows
    assert all(T.front_strip(i, math.radians(91)).sx == 0 for i in range(T.STRIPS))
    assert T.spine(0.0).sx == 0  # seen straight on, no spine


def test_the_case_turns_away_for_the_disc_and_comes_back():
    assert T.case_angle(0.0) == pytest.approx(T.TILT)
    assert T.case_angle(T.T_IN + 0.01) == pytest.approx(math.pi / 2)
    assert T.case_angle(T.LOOP) == pytest.approx(T.case_angle(0.0))  # a seamless loop
    assert T.disc_angle(T.T_IN - 0.01) == pytest.approx(-math.pi / 2)
    assert T.disc_angle((T.T_SPIN + T.T_OUT) / 2) == 0
    assert T.front_shade(T.TILT) > 0.95 and T.spine_shade(T.TILT) < T.front_shade(T.TILT)


def test_without_a_disc_the_case_only_sways():
    raw = T.tile(COVER, _full(), None)
    files = _files(raw)
    _t, _m, panes = _layout(files["icon.brlyt"])
    assert "N_disc" not in panes and "disc.tpl" not in files
    _, anims = _anim(files["icon.brlan"])
    sx = anims[("P_front4", False)][(b"RLPA", T.SX)]
    assert min(_hermite(sx, f) for f in range(421)) > 0.9  # never turns to its spine


def test_the_full_cover_is_split_into_front_and_spine():
    front, spine = T.split_case(_full(), COVER)
    assert front.getpixel((front.width // 2, 10)) == (200, 30, 40)
    assert spine.getpixel((spine.width // 2, 10)) == (30, 160, 40)
    # no full cover: the front cover, and a plain dark spine
    front, spine = T.split_case(None, COVER)
    assert front.getpixel((5, 5)) == (200, 30, 40) and spine.getpixel((0, 0)) == (22, 22, 26)


# --------------------------------------------------------------------------- textures
def test_cmpr_keeps_the_picture():
    grad = Image.linear_gradient("L").resize((64, 48)).convert("RGB")
    img = Image.merge("RGB", (grad.getchannel(0), Image.new("L", (64, 48), 90), grad.getchannel(0).transpose(0)))
    fmt, data = T.enc_cmpr(img)
    assert fmt == 14 and len(data) == 64 * 48 // 2
    back = T.dec_cmpr(data, 64, 48)
    err = max(abs(a - b) for a, b in zip(img.tobytes(), back.tobytes()))
    assert err <= 12
    solid = Image.new("RGB", (8, 8), (10, 200, 90))
    assert T.dec_cmpr(T.enc_cmpr(solid)[1], 8, 8).tobytes() == bytes(T._rgb(T._565((10, 200, 90)))) * 64


def test_rgba8_and_ia8_layouts():
    img = Image.new("RGBA", (4, 4), (0, 0, 0, 0))
    img.putpixel((1, 0), (10, 20, 30, 40))
    fmt, data = T.enc_rgba8(img)
    assert fmt == 6 and len(data) == 64
    assert data[2:4] == bytes((40, 10)) and data[34:36] == bytes((20, 30))  # AR, then GB
    fmt, data = T.enc_ia8(Image.new("LA", (4, 4), (100, 7)))
    assert fmt == 3 and data[:2] == bytes((7, 100))  # alpha, then intensity


def test_the_texture_sizes(tile):
    files = _files(tile)
    w, h, fmt = _tpl_size(files["front.tpl"])
    assert (w, h) == (round(T.CASE_W), round(T.CASE_H)) and fmt == 6
    w, h, fmt = _tpl_size(files["disc.tpl"])
    assert w == h == round(2 * T.DISC_R) and fmt == 6


# --------------------------------------------------------------------------- in the banner
def test_the_banner_has_the_tile_and_the_sizes_of_its_parts():
    banner = GC.build_gc_banner("Game", None, game_id="GTST01", cover_png=COVER, full_png=_full(), disc_png=_disc())
    body = banner[0x640:]
    parts = {n: GC._imd5_unwrap(body[o : o + s]) for n, (o, s) in GC._u8_files(body).items() if n != "sound.bin"}
    assert "icon.brlan" in GC._u8_files(parts["icon.bin"]) and "P_front0" in parts["icon.bin"].decode("latin-1")
    # the IMET header has the parts' unpacked sizes (the Wii Menu reads them)
    icon_size, banner_size = struct.unpack(">II", banner[0x8C:0x94])
    assert icon_size == len(parts["icon.bin"]) and banner_size == len(parts["banner.bin"])
