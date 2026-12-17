"""The Wii Menu tile of a GameCube channel: the game's case and disc, in 3D.

The case (front, spine and back from GameTDB's full cover) stands turned a little so its
spine shows, swaying gently, with a reflection sliding over its clear sleeve. Every few
seconds it turns to its spine, the disc turns in from its edge, spins, and turns away
again, and the case turns back. Over a blurred copy of the cover.

The Wii Menu draws a tile from a layout (BRLYT), an animation (BRLAN) and textures (TPL)
in a U8 archive (icon.bin). It can move, scale and turn flat rectangles (panes) and
change their colours, but it draws them without perspective (checked in Dolphin: a pane
turned 50 degrees just gets narrower). So the case's front is drawn as vertical strips,
each as tall as that part of the front looks from where we stand: together they make
the front's true shape in perspective, the near side taller than the far one. The spine
is one more pane; both are shaded as under a light in front of the case. The disc is
one pane that spins; its light (a bright rim toward the light, streaks of reflection)
is another pane on top that doesn't spin, which is what makes it look like a disc and
not a turning picture.

Every pose is worked out here per frame, and the animation keeps only the keyframes
needed to follow it within a fraction of a pixel. Sizes are in tile units (128 x 96),
which is about the size the Wii Menu draws a tile at, so the sharp textures are that
size too (bigger ones would shimmer: the Wii doesn't smooth a picture it shrinks).

Limits found in Dolphin's Wii Menu (which runs the real Wii Menu): a tile over about
100 KiB unpacked crashes it at start-up (see MAX_TILE), and an animation of 479 frames
or more isn't played at all (420 is), so the loop is 7 seconds at 60 frames a second.
"""

from __future__ import annotations

import functools
import io
import math
import struct
from dataclasses import dataclass
from typing import Callable, Optional

#: The case's size in cm (width, height, depth) and the disc's radius, as the tile
#: shows them (tile units per cm: the case 72 tall, clear of the tile's edges)
CASE_CM = (13.6, 19.1, 1.5)
DISC_CM = 8.2
UNIT = 72 / CASE_CM[1]
CASE_W, CASE_H, CASE_D = (x * UNIT for x in CASE_CM)
DISC_R = DISC_CM * UNIT
TEX = 1  # texture pixels per tile unit (the Wii Menu draws a tile about its own size)
SOFT = 0.5  # the same, for blurred pictures
#: The biggest icon.bin (unpacked) to make. The Wii Menu crashes at start-up (Dolphin:
#: from 108 KiB; 100 KiB still worked); Nintendo's biggest tile, the Shop Channel's, is
#: 92,576 bytes and ReWii Sync's 93,920 bytes works on a Wii.
MAX_TILE = 93_920

FPS = 60
LOOP = 7.0  # seconds: 420 frames (see the module's docstring)
TILT = math.radians(14)  # how far the case is turned, so its spine and depth show
SWAY = math.radians(4)
DIST = 53 * UNIT  # how far we stand from the case (tile units)
STRIPS = 8  # vertical strips the case's front is drawn in
SHADOW = (1.5, -2.9, 0.55)  # offset (x right, y up) and strength
LIGHT = (0.20, 0.30, 0.93)  # toward the light: in front, a little to the right and up

# the choreography (seconds): the case, its turn to the spine, the disc turning in from
# its edge, spinning, turning away, the case turning back
T_TURN, T_IN, T_SPIN, T_OUT, T_BACK = 2.9, 3.2, 3.5, 6.4, 6.7
SPIN = -2 * math.pi / 2.5  # radians per second, clockwise


def _ease(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def sway(t: float) -> float:
    """How far the case is turned when it only sways (radians)."""
    return TILT + SWAY * math.sin(2 * math.pi * (t % LOOP) / LOOP)


def case_angle(t: float) -> float:
    """How far the case is turned (radians; 90 degrees shows only its spine): it sways,
    turns to its spine for the disc, and back."""
    t %= LOOP
    rest = sway(t)
    side = math.pi / 2
    if t < T_TURN:
        return rest
    if t < T_IN:
        return rest + (side - rest) * _ease((t - T_TURN) / (T_IN - T_TURN)) ** 1.6
    if t < T_BACK:
        return side
    return side + (rest - side) * _ease((t - T_BACK) / (LOOP - T_BACK))


def disc_angle(t: float) -> float:
    """How far the disc is turned from facing us (radians)."""
    t %= LOOP
    if t < T_IN:
        return -math.pi / 2
    if t < T_SPIN:
        return -math.pi / 2 * (1 - _ease((t - T_IN) / (T_SPIN - T_IN)))
    if t < T_OUT:
        return 0.0
    if t < T_BACK:
        return math.pi / 2 * _ease((t - T_OUT) / (T_BACK - T_OUT)) ** 1.6
    return math.pi / 2


def _lit(nx: float, nz: float) -> float:
    """Brightness of a face whose normal is (nx, 0, nz)."""
    d = nx * LIGHT[0] + nz * LIGHT[2]
    return min(1.0, 0.55 + 0.47 * max(0.0, d))


# --------------------------------------------------------------------------- the poses
@dataclass(frozen=True)
class Face:
    """Where a vertical strip of a face is drawn: its middle, how much wider and taller
    than its pane (0 wide when it faces away)."""

    x: float
    sx: float
    sy: float


def _seen(x: float, z: float, a: float) -> tuple[float, float]:
    """Where a point of the case (x across, z toward us; its middle height) is seen when
    the case is turned by ``a``: its x on the tile, and how much things there are scaled."""
    tx, tz = x * math.cos(a) + z * math.sin(a), -x * math.sin(a) + z * math.cos(a)
    s = DIST / (DIST - tz)
    return tx * s, s


def _strip(x0: float, z0: float, x1: float, z1: float, a: float, width: float) -> Face:
    p0, _ = _seen(x0, z0, a)
    p1, _ = _seen(x1, z1, a)
    _, sm = _seen((x0 + x1) / 2, (z0 + z1) / 2, a)
    return Face((p0 + p1) / 2, max(0.0, p1 - p0) / width, sm)


# (the case's are of how far it is turned, ``a``: see case_angle and sway)
def front_strip(i: int, a: float) -> Face:
    w = CASE_W / STRIPS
    x0 = -CASE_W / 2 + i * w
    return _strip(x0, CASE_D / 2, x0 + w, CASE_D / 2, a, w)


def spine(a: float) -> Face:
    return _strip(-CASE_W / 2, -CASE_D / 2, -CASE_W / 2, CASE_D / 2, a, CASE_D)


def case_span(a: float) -> tuple[float, float]:
    """The case's left and right edges on the tile."""
    xs = [_seen(x, z, a)[0] for x in (-CASE_W / 2, CASE_W / 2) for z in (-CASE_D / 2, CASE_D / 2)]
    return min(xs), max(xs)


def front_shade(a: float) -> float:
    return _lit(math.sin(a), math.cos(a))


def spine_shade(a: float) -> float:
    return _lit(-math.cos(a), math.sin(a))


BAND = 0.475  # where the sleeve's reflection sits in its texture (fraction of the width)


def band_shift(a: float) -> float:
    """Texture offset that puts the sleeve's reflection where it is at this angle: it
    slides across the front as the case turns."""
    return -(0.15 + 1.6 * math.sin(a) - BAND)


SHA_PAD = 8.0  # the case shadow's blurred margin (tile units)


def _rest_span() -> float:
    lo, hi = case_span(TILT)
    return hi - lo


def case_shadow_x(a: float) -> float:
    lo, hi = case_span(a)
    return SHADOW[0] + (lo + hi) / 2


def case_shadow_sx(a: float) -> float:
    lo, hi = case_span(a)
    return (hi - lo + 2 * SHA_PAD) / (_rest_span() + 2 * SHA_PAD)


def disc_sx(t: float) -> float:
    return abs(math.cos(disc_angle(t)))


def disc_rot(t: float) -> float:
    t %= LOOP
    return math.degrees(SPIN * (min(max(t, T_IN), T_BACK) - T_IN))


def sheen_alpha(t: float) -> float:
    return 255 * math.cos(disc_angle(t)) ** 4


# --------------------------------------------------------------------------- keyframes
def keyframes(
    fn: Callable[[float], float], tol: float, breaks: tuple[float, ...] = (), frames: int = round(LOOP * FPS)
) -> list[tuple[float, float, float]]:
    """Hermite keyframes (frame, value, slope per frame) that follow ``fn`` (of seconds)
    within ``tol`` at every frame. Keys go at the loop's ends and ``breaks`` (seconds),
    then wherever the curve between two keys strays too far."""
    vals = [fn(f / FPS) for f in range(frames + 1)]

    def slope(f: int) -> float:
        h = 0.25
        return (fn((f + h) / FPS) - fn((f - h) / FPS)) / (2 * h)

    def at(k0: int, k1: int, f: int) -> float:
        n = k1 - k0
        s = (f - k0) / n
        h00, h10, h01, h11 = 2 * s**3 - 3 * s**2 + 1, s**3 - 2 * s**2 + s, -2 * s**3 + 3 * s**2, s**3 - s**2
        return h00 * vals[k0] + h10 * n * slopes[k0] + h01 * vals[k1] + h11 * n * slopes[k1]

    keys = sorted({0, frames, *(round(b * FPS) for b in breaks if 0 < b * FPS < frames)})
    slopes = {f: slope(f) for f in range(frames + 1)}
    # a break is where the motion changes abruptly: its key takes the slope leaving it
    for b in breaks:
        f = round(b * FPS)
        if 0 <= f < frames:
            slopes[f] = (vals[f + 1] - vals[f]) if abs(vals[f + 1] - vals[f]) > 1e-9 else 0.0
    i = 0
    while i < len(keys) - 1:
        k0, k1 = keys[i], keys[i + 1]
        worst, wf = tol, None
        for f in range(k0 + 1, k1):
            e = abs(at(k0, k1, f) - vals[f])
            if e > worst:
                worst, wf = e, f
        if wf is None:
            i += 1
        else:
            keys.insert(i + 1, wf)
    return [(float(f), vals[f], slopes[f]) for f in keys]


def step(points: list[tuple[float, float]]) -> list[tuple[float, float, float]]:
    """Keys that jump between values (seconds, value): each value holds until the next."""
    out: list[tuple[float, float, float]] = []
    for i, (t, v) in enumerate(points):
        f = t * FPS
        if i:
            out.append((f - 0.01, points[i - 1][1], 0.0))
        out.append((f, v, 0.0))
    return out


# --------------------------------------------------------------------------- TPL
def _blocks(w: int, h: int, bw: int, bh: int):
    for by in range(0, h, bh):
        for bx in range(0, w, bw):
            for y in range(by, by + bh):
                for x in range(bx, bx + bw):
                    yield x, y


def _px(img, x: int, y: int):
    return img.getpixel((min(x, img.width - 1), min(y, img.height - 1)))


def enc_rgba8(img) -> tuple[int, bytes]:
    im = img.convert("RGBA")
    out = bytearray()
    coords = list(_blocks(im.width, im.height, 4, 4))
    for b in range(0, len(coords), 16):
        block = [_px(im, x, y) for x, y in coords[b : b + 16]]
        out += bytes(c for p in block for c in (p[3], p[0]))
        out += bytes(c for p in block for c in (p[1], p[2]))
    return 6, bytes(out)


def enc_rgb565(img) -> tuple[int, bytes]:
    im = img.convert("RGB")
    out = bytearray()
    for x, y in _blocks(im.width, im.height, 4, 4):
        r, g, b = _px(im, x, y)
        out += struct.pack(">H", (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3))
    return 4, bytes(out)


def enc_rgb5a3(img) -> tuple[int, bytes]:
    from .gcforwarder import rgb5a3_encode

    im = img.convert("RGBA")
    return 5, rgb5a3_encode(im.tobytes(), im.width, im.height)


def _565(c) -> int:
    r, g, b = (max(0, min(255, round(v))) for v in c)
    return (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3)


def _rgb(v: int) -> tuple[int, int, int]:
    r, g, b = v >> 11, (v >> 5) & 63, v & 31
    return (r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2)


def _palette(c0: int, c1: int) -> list[tuple[int, int, int]]:
    a, b = _rgb(c0), _rgb(c1)
    c = ((2 * a[0] + b[0]) // 3, (2 * a[1] + b[1]) // 3, (2 * a[2] + b[2]) // 3)
    d = ((a[0] + 2 * b[0]) // 3, (a[1] + 2 * b[1]) // 3, (a[2] + 2 * b[2]) // 3)
    return [a, b, c, d]


def _cmpr_block(px: list[tuple[int, int, int]]) -> bytes:
    """One 4x4 block: two RGB565 colours and a 2-bit choice of four per pixel (the two,
    and two between them), the colours picked along the block's main colour axis."""
    n = len(px)
    mean = [sum(p[i] for p in px) / n for i in range(3)]
    d = [[p[i] - mean[i] for i in range(3)] for p in px]
    cov = [[sum(v[i] * v[j] for v in d) for j in range(3)] for i in range(3)]
    axis = [1.0, 1.0, 1.0]
    for _ in range(8):  # power iteration: the direction the colours spread most along
        axis = [sum(cov[i][j] * axis[j] for j in range(3)) for i in range(3)]
        m = max(abs(x) for x in axis) or 1.0
        axis = [x / m for x in axis]
    norm = math.sqrt(sum(x * x for x in axis)) or 1.0
    axis = [x / norm for x in axis]
    proj = [sum(v[i] * axis[i] for i in range(3)) for v in d]
    best: Optional[tuple[int, int, int, list[int]]] = None
    for inset in (0.0, 1 / 16, 1 / 8):
        lo, hi = min(proj), max(proj)
        lo, hi = lo + (hi - lo) * inset, hi - (hi - lo) * inset
        c0 = _565([mean[i] + axis[i] * hi for i in range(3)])
        c1 = _565([mean[i] + axis[i] * lo for i in range(3)])
        if c0 < c1:
            c0, c1 = c1, c0
        if c0 == c1:  # one colour: three-colour mode, every pixel the first
            pal = [_rgb(c0)] * 3
        else:
            pal = _palette(c0, c1)
        idx, err = [], 0
        for p in px:
            e, k = min((sum((p[i] - q[i]) ** 2 for i in range(3)), k) for k, q in enumerate(pal))
            idx.append(k)
            err += e
        if best is None or err < best[0]:
            best = (err, c0, c1, idx)
        if c0 != c1:
            # the two colours that best fit these choices (least squares), if they do better
            wa = [(1, 0), (0, 1), (2 / 3, 1 / 3), (1 / 3, 2 / 3)]
            aa = sum(wa[k][0] ** 2 for k in idx)
            bb = sum(wa[k][1] ** 2 for k in idx)
            ab = sum(wa[k][0] * wa[k][1] for k in idx)
            det = aa * bb - ab * ab
            if abs(det) > 1e-9:
                e0, e1 = [], []
                for i in range(3):
                    xa = sum(wa[k][0] * p[i] for k, p in zip(idx, px))
                    xb = sum(wa[k][1] * p[i] for k, p in zip(idx, px))
                    e0.append((xa * bb - xb * ab) / det)
                    e1.append((xb * aa - xa * ab) / det)
                r0, r1 = _565(e0), _565(e1)
                if r0 < r1:
                    r0, r1 = r1, r0
                if r0 != r1:
                    pal = _palette(r0, r1)
                    idx2, err2 = [], 0
                    for p in px:
                        e, k = min((sum((p[i] - q[i]) ** 2 for i in range(3)), k) for k, q in enumerate(pal))
                        idx2.append(k)
                        err2 += e
                    if err2 < best[0]:
                        best = (err2, r0, r1, idx2)
    assert best is not None
    _err, c0, c1, idx = best
    rows = bytes(idx[r * 4] << 6 | idx[r * 4 + 1] << 4 | idx[r * 4 + 2] << 2 | idx[r * 4 + 3] for r in range(4))
    return struct.pack(">HH", c0, c1) + rows


def enc_cmpr(img) -> tuple[int, bytes]:
    """CMPR (S3TC/DXT1-like): 4 bits a pixel, for opaque pictures. In 8x8 tiles of four
    4x4 blocks (top left, top right, bottom left, bottom right)."""
    im = img.convert("RGB")
    out = bytearray()
    for ty in range(0, im.height, 8):
        for tx in range(0, im.width, 8):
            for sx, sy in ((0, 0), (4, 0), (0, 4), (4, 4)):
                px = [_px(im, tx + sx + x, ty + sy + y) for y in range(4) for x in range(4)]
                out += _cmpr_block(px)
    return 14, bytes(out)


def dec_cmpr(data: bytes, w: int, h: int):
    """The picture a CMPR texture shows (to check the encoder)."""
    from PIL import Image

    im = Image.new("RGB", (w, h))
    pos = 0
    for ty in range(0, h, 8):
        for tx in range(0, w, 8):
            for sx, sy in ((0, 0), (4, 0), (0, 4), (4, 4)):
                c0, c1 = struct.unpack(">HH", data[pos : pos + 4])
                pal = _palette(c0, c1) if c0 > c1 else [_rgb(c0), _rgb(c1)] * 2
                for y in range(4):
                    row = data[pos + 4 + y]
                    for x in range(4):
                        X, Y = tx + sx + x, ty + sy + y
                        if X < w and Y < h:
                            im.putpixel((X, Y), pal[(row >> (6 - 2 * x)) & 3])
                pos += 8
    return im


def enc_ia8(img) -> tuple[int, bytes]:
    im = img.convert("LA")
    out = bytearray()
    for x, y in _blocks(im.width, im.height, 4, 4):
        i, a = _px(im, x, y)
        out += bytes((a, i))
    return 3, bytes(out)


def tpl(img, encode) -> bytes:
    """A TPL of one image: clamped at its edges, filtered linearly."""
    fmt, data = encode(img)
    head = struct.pack(">HHIIIIIIfBBBB", img.height, img.width, fmt, 0x40, 0, 0, 1, 1, 0.0, 0, 0, 0, 0)
    head = struct.pack(">III", 0x0020AF30, 1, 0x0C) + struct.pack(">II", 0x14, 0) + head
    return head + bytes(0x40 - len(head)) + data


# --------------------------------------------------------------------------- BRLYT
def _section(kind: bytes, body: bytes) -> bytes:
    body += bytes(-(len(body) + 8) % 4)
    return kind + struct.pack(">I", 8 + len(body)) + body


class Layout:
    """A layout of picture panes, each with its own material and one texture."""

    def __init__(self, width: float, height: float):
        self.width, self.height = width, height
        self.textures: list[str] = []
        self.materials: list[bytes] = []
        self.material_names: list[str] = []
        self.panes: list[bytes] = []
        self.pane_names: list[str] = []

    def _material(self, name: str, texture: str) -> int:
        if name in self.material_names:  # shared by several panes
            return self.material_names.index(name)
        if texture not in self.textures:
            self.textures.append(texture)
        # black colour see-through, white colour white: the texture as it is (the white
        # colour, TEV colour 1, shades it); one texture, identity SRT, standard
        # coordinates, no alpha test
        rec = name.encode().ljust(20, b"\0")
        rec += struct.pack(">4h", 0, 0, 0, 0) + struct.pack(">4h", 255, 255, 255, 255) * 2
        rec += b"\xff" * 16
        rec += struct.pack(">I", 0x00800111)
        rec += struct.pack(">HBB", self.textures.index(texture), 0, 0)
        rec += struct.pack(">5f", 0, 0, 0, 1, 1)
        rec += bytes((1, 4, 0x1E, 0))
        rec += bytes((0x77, 0, 0, 0))
        self.materials.append(rec)
        self.material_names.append(name)
        return len(self.materials) - 1

    def _pane(self, name: str, x: float, y: float, w: float, h: float) -> bytes:
        if len(name.encode()) > 15 or name in self.pane_names:
            raise ValueError(f"pane name {name!r}")
        self.pane_names.append(name)
        # visible, and its alpha passes to the panes in it
        return (
            bytes((3, 4, 255, 0))
            + name.encode().ljust(16, b"\0")
            + bytes(8)
            + struct.pack(">3f", x, y, 0)
            + struct.pack(">3f", 0, 0, 0)
            + struct.pack(">2f", 1, 1)
            + struct.pack(">2f", w, h)
        )

    def null(self, name: str, w: float = 0, h: float = 0) -> None:
        self.panes.append(_section(b"pan1", self._pane(name, 0, 0, w, h)))

    def pic(
        self,
        name: str,
        texture: str,
        x: float,
        y: float,
        w: float,
        h: float,
        *,
        material: str = "",
        u: tuple[float, float] = (0.0, 1.0),
    ) -> None:
        """A picture pane showing ``texture`` (from ``u[0]`` to ``u[1]`` across it), with
        its own material, or the one named ``material`` (made the first time)."""
        mat = self._material(material or name, texture)
        body = self._pane(name, x, y, w, h) + b"\xff" * 16  # vertex colours: white
        u0, u1 = u
        body += struct.pack(">HBB", mat, 1, 0) + struct.pack(">8f", u0, 0, u1, 0, u0, 1, u1, 1)
        self.panes.append(_section(b"pic1", body))

    def children(self) -> None:
        self.panes.append(_section(b"pas1", b""))

    def end(self) -> None:
        self.panes.append(_section(b"pae1", b""))

    def build(self) -> bytes:
        secs = [_section(b"lyt1", struct.pack(">B3xff", 1, self.width, self.height))]
        names = b"".join(t.encode() + b"\0" for t in self.textures)
        table, off = b"", 8 * len(self.textures)
        for t in self.textures:
            table += struct.pack(">II", off, 0)
            off += len(t) + 1
        secs.append(_section(b"txl1", struct.pack(">HH", len(self.textures), 0) + table + names))
        offs, off = b"", 12 + 4 * len(self.materials)
        for m in self.materials:
            offs += struct.pack(">I", off)
            off += len(m)
        secs.append(_section(b"mat1", struct.pack(">HH", len(self.materials), 0) + offs + b"".join(self.materials)))
        secs += self.panes
        secs.append(_section(b"grp1", b"RootGroup".ljust(16, b"\0") + struct.pack(">HH", 0, 0)))
        body = b"".join(secs)
        return b"RLYT" + struct.pack(">HHIHH", 0xFEFF, 0x0008, 16 + len(body), 16, len(secs)) + body


# --------------------------------------------------------------------------- BRLAN
# targets: pane position, turn and scale (RLPA); pane alpha (RLVC); a material's white
# colour (RLMC: TEV colour 1, red green blue) and texture position (RLTS)
TX, TY, ROT, SX, SY = 0, 1, 5, 6, 7
ALPHA = 16
WHITE_RGB = (8, 9, 10)
TEX_S = 0

Keys = list[tuple[float, float, float]]


@dataclass
class Track:
    tag: bytes  # b"RLPA", b"RLVC" or b"RLTS"
    target: int
    keys: Keys


def brlan(frames: int, anims: list[tuple[str, bool, list[Track]]]) -> bytes:
    """A looping animation: (pane or material name, is a material, tracks) each."""
    entries = []
    for name, is_material, tracks in anims:
        groups: dict[bytes, list[Track]] = {}
        for tr in tracks:
            groups.setdefault(tr.tag, []).append(tr)
        tags = []
        for magic, items in groups.items():
            datas = [
                struct.pack(">BBHHHI", 0, tr.target, 0x200, len(tr.keys), 0, 12)
                + b"".join(struct.pack(">3f", *k) for k in tr.keys)
                for tr in items
            ]
            offs, off = b"", 8 + 4 * len(datas)
            for d in datas:
                offs += struct.pack(">I", off)
                off += len(d)
            tags.append(magic + struct.pack(">B3x", len(datas)) + offs + b"".join(datas))
        offs, off = b"", 24 + 4 * len(tags)
        for t in tags:
            offs += struct.pack(">I", off)
            off += len(t)
        head = name.encode().ljust(20, b"\0") + struct.pack(">BBH", len(tags), is_material, 0)
        entries.append(head + offs + b"".join(tags))
    offs, off = b"", 20 + 4 * len(entries)
    for e in entries:
        offs += struct.pack(">I", off)
        off += len(e)
    pai = struct.pack(">HBBHHI", frames, 1, 0, 0, len(entries), 20) + offs + b"".join(entries)
    sec = _section(b"pai1", pai)
    return b"RLAN" + struct.pack(">HHIHH", 0xFEFF, 0x0008, 16 + len(sec), 16, 1) + sec


# --------------------------------------------------------------------------- U8
def u8(tree: dict) -> bytes:
    """A U8 archive from {"dir": {"file": bytes, ...}, ...}."""
    nodes: list[list] = []  # [type, name, data offset or parent, size or next]
    files: list[tuple[int, bytes]] = []

    def add_dir(name: str, content: dict, parent: int) -> None:
        idx = len(nodes)
        nodes.append([1, name, parent, 0])
        for key in sorted(content, key=lambda k: (isinstance(content[k], dict), k.lower())):
            v = content[key]
            if isinstance(v, dict):
                add_dir(key, v, idx)
            else:
                files.append((len(nodes), v))
                nodes.append([0, key, 0, len(v)])
        nodes[idx][3] = len(nodes)

    add_dir("", tree, 0)
    strings = bytearray()
    name_off = []
    for n in nodes:
        name_off.append(len(strings))
        strings += n[1].encode() + b"\0"
    hdr_size = 12 * len(nodes) + len(strings)
    data_off = (0x20 + hdr_size + 0x1F) & ~0x1F
    data = bytearray()
    for idx, blob in files:
        data += bytes(-(data_off + len(data)) % 0x20)
        nodes[idx][2] = data_off + len(data)
        data += blob
    table = b"".join(struct.pack(">III", n[0] << 24 | name_off[i], n[2], n[3]) for i, n in enumerate(nodes))
    head = struct.pack(">IIII", 0x55AA382D, 0x20, hdr_size, data_off) + bytes(16)
    out = head + table + strings
    return out + bytes(data_off - len(out)) + data


# --------------------------------------------------------------------------- pictures
def _size(w: float, h: float, scale: float = TEX) -> tuple[int, int]:
    return max(4, round(w * scale)), max(4, round(h * scale))


def split_case(full_png: Optional[bytes], front_png: bytes):
    """(front, spine) pictures. From the full cover (back, spine, front side by side)
    when there is one, else the front cover and a black spine."""
    from PIL import Image

    if full_png:
        full = Image.open(io.BytesIO(full_png)).convert("RGB")
        fw = round(full.height * CASE_CM[0] / CASE_CM[1])
        sw = full.width - 2 * fw  # the back is as wide as the front
        if not 0.02 * full.width <= sw <= 0.12 * full.width:
            sw = round(full.height * CASE_CM[2] / CASE_CM[1])
        if 2 * fw + sw <= full.width * 1.01:
            front = full.crop((full.width - fw, 0, full.width, full.height))
            spine = full.crop((full.width - fw - sw, 0, full.width - fw, full.height))
            return front, spine
    front = Image.open(io.BytesIO(front_png)).convert("RGB")
    return front, Image.new("RGB", (8, 64), (22, 22, 26))


def backdrop(front):
    """The tile's background: the front cover filling it, blurred and darkened."""
    from PIL import Image, ImageFilter

    w, h = 64, 48  # it's blurred: half the tile's size is plenty
    bg = front.resize((w, max(h, round(front.height * w / front.width))), Image.Resampling.LANCZOS)
    top = (bg.height - h) // 2
    bg = bg.crop((0, top, w, top + h)).filter(ImageFilter.GaussianBlur(2.1))
    return Image.blend(bg, Image.new("RGB", bg.size, (0, 0, 0)), 0.5)


def band(w: int, h: int):
    """The case's clear sleeve: a soft diagonal reflection (white, see-through), in the
    middle of its texture and clear at its sides, so it can slide off either edge."""
    from PIL import Image, ImageDraw, ImageFilter

    a = Image.new("L", (w, h), 0)
    x = w * BAND
    ImageDraw.Draw(a).polygon([(x, 0), (x + w * 0.35, 0), (x + w * 0.05, h), (x - w * 0.3, h)], fill=70)
    a = a.filter(ImageFilter.GaussianBlur(w / 12))
    for y in range(h):
        a.putpixel((0, y), 0)
        a.putpixel((w - 1, y), 0)
    return Image.merge("LA", (Image.new("L", (w, h), 255), a))


def shadow(w: int, h: int, shape: str, blur: float):
    """A soft black shadow of a rectangle (the case) or a circle (the disc), ``blur``
    texture pixels wide, inside a ``w`` x ``h`` texture."""
    from PIL import Image, ImageDraw, ImageFilter

    a = Image.new("L", (w, h), 0)
    m = round(blur * 2)
    box = (m, m, w - 1 - m, h - 1 - m)
    d = ImageDraw.Draw(a)
    if shape == "circle":
        d.ellipse(box, fill=255)
    else:
        d.rectangle(box, fill=255)
    a = a.filter(ImageFilter.GaussianBlur(blur)).point(lambda v: round(v * SHADOW[2]))
    return Image.merge("LA", (Image.new("L", (w, h), 0), a))


def sheen(n: int):
    """The disc's light, which stays put while the disc spins: two faint streaks through
    the middle (how a disc catches light), lighter toward the light at the top left,
    darker away from it, and a bright bevel on the rim. Grey and see-through: each pixel
    lightens or darkens what is under it."""
    from PIL import Image

    out = Image.new("LA", (n, n))
    px = out.load()
    assert px is not None
    c = n / 2
    for y in range(n):
        for x in range(n):
            dx, dy = (x + 0.5 - c) / c, (y + 0.5 - c) / c
            d = math.hypot(dx, dy)
            if d > 1.0:
                px[x, y] = (0, 0)
                continue
            th = math.atan2(dy, dx)
            streak = abs(math.cos(th - math.radians(-50))) ** 40 * min(1.0, max(0.0, (d - 0.18) / 0.3))
            g = -(dx * 0.6 + dy * 0.8)  # +1 toward the top left
            gp, gn = max(0.0, min(1.0, g)), max(0.0, min(1.0, -g))
            rim = math.exp(-(((d - 0.975) / 0.018) ** 2))
            inner = math.exp(-(((d - 0.165) / 0.012) ** 2))
            lit = min(255.0, 60 * streak + 28 * gp + rim * (40 + 60 * gp) + 50 * inner * gn) / 255
            dark = min(255.0, 45 * gn + rim * 50 * gn) / 255
            # lighten by lit after darkening by dark, as one blend toward a grey
            a = 1 - (1 - dark) * (1 - lit)
            i = round(255 * lit / a) if a > 0 else 0
            px[x, y] = (i, round(255 * a))
    return out


# --------------------------------------------------------------------------- the tile
EDGE = 0.2  # strips overlap by this much (tile units), so no gap ever shows between them


def tile(cover_png: bytes, full_png: Optional[bytes] = None, disc_png: Optional[bytes] = None) -> bytes:
    """icon.bin's U8 archive (not yet wrapped): the case from ``full_png`` (else the
    front ``cover_png`` with a plain spine) and the disc from ``disc_png`` (without one
    the case only sways)."""
    from PIL import Image

    front, spine_pic = split_case(full_png, cover_png)
    disc = Image.open(io.BytesIO(disc_png)).convert("RGBA") if disc_png else None
    strip_w = CASE_W / STRIPS
    du = EDGE / CASE_W

    lay = Layout(608, 456)
    lay.null("RootPane", 608, 456)
    lay.children()
    lay.pic("P_bg", "bg.tpl", 0, 0, 128, 96)
    lay.null("N_case")
    lay.children()
    rest = _rest_span()
    lay.pic("P_caseSha", "case_sha.tpl", SHADOW[0], SHADOW[1], rest + 2 * SHA_PAD, CASE_H + 2 * SHA_PAD)
    lay.pic("P_spine", "spine.tpl", 0, 0, CASE_D, CASE_H, material="M_spine")
    for i in range(STRIPS):
        # a strip of the front, and the sleeve's reflection on it (which moves with it)
        u = (i / STRIPS - du, (i + 1) / STRIPS + du)
        lay.pic(f"P_front{i}", "front.tpl", 0, 0, strip_w + 2 * EDGE, CASE_H, material="M_front", u=u)
        lay.children()
        lay.pic(f"P_band{i}", "band.tpl", 0, 0, strip_w + 2 * EDGE, CASE_H, material="M_band", u=u)
        lay.end()
    lay.end()
    if disc is not None:
        lay.null("N_disc")
        lay.children()
        pad = 6.0
        lay.pic("P_discSha", "disc_sha.tpl", SHADOW[0], SHADOW[1], 2 * (DISC_R + pad), 2 * (DISC_R + pad))
        lay.pic("P_disc", "disc.tpl", 0, 0, 2 * DISC_R, 2 * DISC_R)
        lay.pic("P_sheen", "sheen.tpl", 0, 0, 2 * DISC_R, 2 * DISC_R)
        lay.end()
    lay.end()

    # the pictures: sharp ones at the tile's size in full colour, soft ones (blurred, or
    # light and shadow) at half that, so the whole tile stays as small as the Wii Menu
    # needs (see MAX_TILE)
    lanczos = Image.Resampling.LANCZOS
    sha = _size(rest + 2 * SHA_PAD, CASE_H + 2 * SHA_PAD, SOFT)
    tex = {
        "bg.tpl": tpl(backdrop(front), enc_cmpr),
        "front.tpl": tpl(front.resize(_size(CASE_W, CASE_H), lanczos), enc_rgba8),
        "spine.tpl": tpl(spine_pic.resize(_size(max(CASE_D, 4), CASE_H), lanczos), enc_rgba8),
        "band.tpl": tpl(band(*_size(CASE_W, CASE_H, SOFT)), enc_ia8),
        "case_sha.tpl": tpl(shadow(*sha, "rect", SHA_PAD * SOFT / 2.8), enc_ia8),
    }

    frames = round(LOOP * FPS)
    # with a disc the case turns away for it; without one it only sways
    angle = case_angle if disc is not None else sway
    turns = (T_TURN, T_IN, T_BACK) if disc is not None else ()

    def fit(fn: Callable[[float], float], tol: float, breaks: tuple[float, ...] = turns) -> Keys:
        return keyframes(fn, tol, breaks, frames)

    def case_fit(fn: Callable[[float], float], tol: float) -> Keys:
        return fit(lambda t: fn(angle(t)), tol)

    def face_tracks(pose: Callable[[float], Face]) -> list[Track]:  # pose of the angle
        return [
            Track(b"RLPA", TX, case_fit(lambda a: pose(a).x, 0.03)),
            Track(b"RLPA", SX, case_fit(lambda a: pose(a).sx, 0.002)),
            Track(b"RLPA", SY, case_fit(lambda a: pose(a).sy, 0.0005)),
        ]

    panes: dict[str, list[Track]] = {
        "P_spine": face_tracks(spine),
        "P_caseSha": [
            Track(b"RLPA", TX, case_fit(case_shadow_x, 0.05)),
            Track(b"RLPA", SX, case_fit(case_shadow_sx, 0.003)),
        ],
    }
    for i in range(STRIPS):
        panes[f"P_front{i}"] = face_tracks(functools.partial(front_strip, i))
    shade_f = case_fit(lambda a: 255 * front_shade(a), 0.6)
    shade_s = case_fit(lambda a: 255 * spine_shade(a), 0.6)
    materials: dict[str, list[Track]] = {
        "M_front": [Track(b"RLMC", c, shade_f) for c in WHITE_RGB],
        "M_spine": [Track(b"RLMC", c, shade_s) for c in WHITE_RGB],
        # the sleeve's reflection slides through its texture
        "M_band": [Track(b"RLTS", TEX_S, case_fit(band_shift, 0.002))],
    }

    if disc is not None:
        n = round(2 * DISC_R * TEX)
        pad = 6.0
        m = round(2 * (DISC_R + pad) * SOFT)
        tex["disc.tpl"] = tpl(disc.resize((n, n), lanczos), enc_rgba8)
        tex["sheen.tpl"] = tpl(sheen(n), enc_ia8)
        tex["disc_sha.tpl"] = tpl(shadow(m, m, "circle", pad * SOFT / 2.8), enc_ia8)
        disc_turns = (T_IN, T_SPIN, T_OUT, T_BACK)
        panes["N_case"] = [Track(b"RLVC", ALPHA, step([(0, 255), (T_IN, 0), (T_BACK, 255)]))]
        panes["N_disc"] = [
            Track(b"RLPA", SX, fit(disc_sx, 0.002, disc_turns)),
            Track(b"RLVC", ALPHA, step([(0, 0), (T_IN, 255), (T_BACK, 0)])),
        ]
        rate = math.degrees(SPIN) / FPS
        panes["P_disc"] = [Track(b"RLPA", ROT, [(T_IN * FPS, 0.0, rate), (T_BACK * FPS, disc_rot(T_BACK), rate)])]
        panes["P_sheen"] = [Track(b"RLVC", ALPHA, fit(sheen_alpha, 0.6, disc_turns))]

    entries = [(n, False, t) for n, t in panes.items()] + [(n, True, t) for n, t in materials.items()]
    anim = brlan(frames, entries)
    out = u8({"arc": {"anim": {"icon.brlan": anim}, "blyt": {"icon.brlyt": lay.build()}, "timg": tex}})
    if len(out) > MAX_TILE:  # never: the sizes don't depend on the pictures
        raise ValueError(f"the tile is {len(out)} bytes, more than the Wii Menu takes")
    return out
