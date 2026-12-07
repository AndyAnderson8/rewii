"""Make ReWii Sync's channel banner: src/rewii/assets/sync/banner.bnr.

The banner is content 0 of Sync's channel (see rewii.core.syncapp): the Wii Menu tile
(icon), the banner shown when the tile is selected, and its music. Everything in it is
made here, from ReWii's logo (drawn as in tools/make_icon.py, in three layers so the
arrow can turn around the disc), DejaVu Sans, and a short tune written for it.

Run it again after changing anything here, then commit what it writes:

    PYTHONPATH=src uv run --with numpy python sync/tools/mkbanner.py

Writes the banner, plus preview pictures of the tile and banner and the tune as a WAV
in /tmp/rewii-banner/ to check them by eye and ear.

Formats (all big-endian): a channel banner is a 0x40-byte build header, the IMET header
(names and sizes), then a U8 archive of meta/icon.bin, meta/banner.bin and meta/sound.bin.
icon.bin and banner.bin are IMD5-wrapped, LZ77-compressed U8 archives of a layout
(BRLYT), its animations (BRLAN) and textures (TPL). sound.bin is an IMD5-wrapped BNS:
DSP-ADPCM, mono, 32 kHz, looping.
"""

from __future__ import annotations

import hashlib
import math
import struct
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from rewii.core import gcforwarder as G

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "src" / "rewii" / "assets" / "sync" / "banner.bnr"
PREVIEW = Path("/tmp/rewii-banner")
FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
NAME = "ReWii Sync"

# the logo's colours and shapes (tools/make_icon.py), on a 4096 px canvas
S = 4096
TOP, BOTTOM = (70, 170, 245), (14, 84, 190)
PALE = (205, 228, 250)
TEXT = (68, 76, 86)
ACCENT = (40, 150, 215)


# --------------------------------------------------------------------------- pictures
def _gradient(w: int, h: int, top: tuple, bottom: tuple) -> Image.Image:
    col = Image.new("RGB", (1, h))
    for y in range(h):
        t = y / max(1, h - 1)
        col.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)))
    return col.resize((w, h)).convert("RGBA")


def logo_tile(size: int) -> Image.Image:
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle((160, 160, S - 160, S - 160), radius=900, fill=255)
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    im.paste(_gradient(S, S, TOP, BOTTOM), (0, 0), mask)
    return im.resize((size, size), Image.Resampling.LANCZOS)


def logo_ring(size: int) -> Image.Image:
    """The white arrow, alone (it turns around the disc)."""
    im = Image.new("LA", (S, S), (255, 0))
    d = ImageDraw.Draw(im)
    c, r, w, start, end = S // 2, 1420, 250, 125, 385
    d.arc((c - r, c - r, c + r, c + r), start, end, fill=(255, 255), width=w)
    a = math.radians(end)
    mid = r - w / 2
    tip = (c + mid * math.cos(a), c + mid * math.sin(a))
    tang, norm = (-math.sin(a), math.cos(a)), (math.cos(a), math.sin(a))
    length, half = w * 1.5, w * 1.2
    d.polygon(
        [
            (tip[0] + tang[0] * length, tip[1] + tang[1] * length),
            (tip[0] + norm[0] * half, tip[1] + norm[1] * half),
            (tip[0] - norm[0] * half, tip[1] - norm[1] * half),
        ],
        fill=(255, 255),
    )
    return im.resize((size, size), Image.Resampling.LANCZOS)


def logo_disc(size: int) -> Image.Image:
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = S // 2
    for r, fill in ((760, "white"), (590, PALE), (215, "white"), (110, BOTTOM)):
        d.ellipse((c - r, c - r, c + r, c + r), fill=fill)
    return im.resize((size, size), Image.Resampling.LANCZOS)


def dashed_ring(size: int, dashes: int, width: float, gap: float) -> Image.Image:
    """A ring of ``dashes`` arcs (white; the material colours it). Turning it by
    360/dashes degrees looks the same, so a slow turn loops without a jump."""
    k = 4
    im = Image.new("LA", (size * k, size * k), (255, 0))
    d = ImageDraw.Draw(im)
    c, r = size * k / 2, size * k / 2 - width * k
    step = 360 / dashes
    for i in range(dashes):
        a0 = i * step + gap / 2
        d.arc((c - r, c - r, c + r, c + r), a0, a0 + step - gap, fill=(255, 255), width=round(width * k))
    return im.resize((size, size), Image.Resampling.LANCZOS)


def text_image(text: str, font: str, px: int) -> Image.Image:
    """White text on transparent, cropped to the text, sides a multiple of 8 and 4."""
    f = ImageFont.truetype(font, px)
    l, t, r, b = f.getbbox(text)
    w, h = r - l + 8, b - t + 8
    w, h = w + (-w) % 8, h + (-h) % 4
    im = Image.new("LA", (w, h), (255, 0))
    ImageDraw.Draw(im).text((4 - l, 4 - t), text, font=f, fill=(255, 255))
    return im


# --------------------------------------------------------------------------- TPL
def _blocks(w: int, h: int, bw: int, bh: int):
    for by in range(0, h, bh):
        for bx in range(0, w, bw):
            for y in range(by, by + bh):
                for x in range(bx, bx + bw):
                    yield x, y


def tpl_ia8(im: Image.Image) -> tuple[int, bytes]:
    la = im.convert("LA")
    px = la.load()
    out = bytearray()
    for x, y in _blocks(la.width, la.height, 4, 4):
        i, a = px[x, y]
        out += bytes((a, i))
    return 3, bytes(out)


def tpl_ia4(im: Image.Image) -> tuple[int, bytes]:
    """4-bit intensity and alpha: half the size of IA8, for the white shapes and text."""
    la = im.convert("LA")
    px = la.load()
    out = bytearray()
    for x, y in _blocks(la.width, la.height, 8, 4):
        i, a = px[x, y]
        out.append((a * 15 + 127) // 255 << 4 | (i * 15 + 127) // 255)
    return 2, bytes(out)


def tpl_rgb5a3(im: Image.Image) -> tuple[int, bytes]:
    rgba = im.convert("RGBA")
    return 5, G.rgb5a3_encode(rgba.tobytes(), rgba.width, rgba.height)  # the GameCube banners' encoder


def tpl_rgb565(im: Image.Image) -> tuple[int, bytes]:
    rgb = im.convert("RGB")
    px = rgb.load()
    out = bytearray()
    for x, y in _blocks(rgb.width, rgb.height, 4, 4):
        r, g, b = px[x, y]
        out += struct.pack(">H", (r >> 3) << 11 | (g >> 2) << 5 | (b >> 3))
    return 4, bytes(out)


def tpl(im: Image.Image, encode) -> bytes:
    fmt, data = encode(im)
    # image header: height, width, format, data offset, wrap s/t (clamp), filters (linear)
    img = struct.pack(">HHIIIIIIfBBBB", im.height, im.width, fmt, 0x40, 0, 0, 1, 1, 0.0, 0, 0, 0, 0)
    head = struct.pack(">III", 0x0020AF30, 1, 0x0C) + struct.pack(">II", 0x14, 0) + img
    return head + bytes(0x40 - len(head)) + data


# --------------------------------------------------------------------------- BRLYT
class Layout:
    """A layout of picture panes (each with its own material and texture)."""

    def __init__(self, width: float, height: float):
        self.width, self.height = width, height
        self.textures: list[str] = []
        self.materials: list[bytes] = []
        self.panes: list[bytes] = []  # pan1/pic1/pas1/pae1 sections in order

    def texture(self, name: str) -> int:
        if name not in self.textures:
            self.textures.append(name)
        return self.textures.index(name)

    def _material(self, name: str, tex: int, color: tuple) -> int:
        # colours: "fore" black and see-through, "back" the colour: an intensity texture
        # is tinted with it, a colour texture shows as it is (back white); alpha from the
        # texture. One texture, identity SRT, standard coordinates, alpha test always.
        rec = name.encode().ljust(20, b"\0")
        rec += struct.pack(">4h", 0, 0, 0, 0) + struct.pack(">4h", *color, 255) + struct.pack(">4h", 255, 255, 255, 255)
        rec += b"\xff" * 16
        rec += struct.pack(">I", 0x00800111)
        rec += struct.pack(">HBB", tex, 0, 0)
        rec += struct.pack(">5f", 0, 0, 0, 1, 1)
        rec += bytes((1, 4, 0x1E, 0))
        rec += bytes((0x77, 0, 0, 0))
        self.materials.append(rec)
        return len(self.materials) - 1

    @staticmethod
    def _pane(name: str, x: float, y: float, w: float, h: float, alpha: int, flags: int) -> bytes:
        return (
            bytes((flags, 4, alpha, 0))
            + name.encode().ljust(16, b"\0")
            + bytes(8)
            + struct.pack(">3f", x, y, 0)
            + struct.pack(">3f", 0, 0, 0)
            + struct.pack(">2f", 1, 1)
            + struct.pack(">2f", w, h)
        )

    def null(self, name: str, x: float = 0, y: float = 0, w: float = 0, h: float = 0, flags: int = 1) -> None:
        self.panes.append(_section(b"pan1", self._pane(name, x, y, w, h, 255, flags)))

    def pic(self, name: str, texture: str, x: float, y: float, w: float, h: float, color=(255, 255, 255), flags=1):
        mat = self._material(name, self.texture(texture), color)
        body = self._pane(name, x, y, w, h, 255, flags)
        body += b"\xff" * 16  # vertex colours
        body += struct.pack(">HBB", mat, 1, 0)
        body += struct.pack(">8f", 0, 0, 1, 0, 0, 1, 1, 1)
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


def _section(kind: bytes, body: bytes) -> bytes:
    body += bytes(-(len(body) + 8) % 4)
    return kind + struct.pack(">I", 8 + len(body)) + body


# --------------------------------------------------------------------------- BRLAN
# pane SRT targets (RLPA), and pane alpha (RLVC)
TX, TY, ROT, SX, SY, ALPHA = 0, 1, 5, 6, 7, 16


def brlan(frames: int, loop: bool, anims: dict[str, list[tuple[int, list[tuple[float, float, float]]]]]) -> bytes:
    """``anims``: pane name -> [(target, [(frame, value, slope), ...]), ...]."""
    entries = []
    for pane, tracks in anims.items():
        groups: dict[bytes, list] = {}
        for target, keys in tracks:
            groups.setdefault(b"RLVC" if target == ALPHA else b"RLPA", []).append((target, keys))
        tags = []
        for magic, items in groups.items():
            datas = []
            for target, keys in items:
                k = b"".join(struct.pack(">3f", *kf) for kf in keys)
                datas.append(struct.pack(">BBHHHI", 0, target, 0x200, len(keys), 0, 12) + k)
            head_len = 8 + 4 * len(datas)
            offs, off = b"", head_len
            for d in datas:
                offs += struct.pack(">I", off)
                off += len(d)
            tags.append(magic + struct.pack(">B3x", len(datas)) + offs + b"".join(datas))
        head_len = 24 + 4 * len(tags)
        offs, off = b"", head_len
        for t in tags:
            offs += struct.pack(">I", off)
            off += len(t)
        entries.append(pane.encode().ljust(20, b"\0") + struct.pack(">BBH", len(tags), 0, 0) + offs + b"".join(tags))
    table_off = 20
    offs, off = b"", table_off + 4 * len(entries)
    for e in entries:
        offs += struct.pack(">I", off)
        off += len(e)
    pai = struct.pack(">HBBHHI", frames, 1 if loop else 0, 0, 0, len(entries), table_off) + offs + b"".join(entries)
    sec = _section(b"pai1", pai)
    return b"RLAN" + struct.pack(">HHIHH", 0xFEFF, 0x0008, 16 + len(sec), 16, 1) + sec


def linear(f0: float, v0: float, f1: float, v1: float) -> list[tuple[float, float, float]]:
    s = (v1 - v0) / (f1 - f0)
    return [(f0, v0, s), (f1, v1, s)]


def eased(*points: tuple[float, float]) -> list[tuple[float, float, float]]:
    """Keyframes that stop at each point (slope 0): eases in and out."""
    return [(f, v, 0.0) for f, v in points]


# --------------------------------------------------------------------------- U8, IMD5
def u8(tree: dict) -> bytes:
    """A U8 archive from {"dir": {"file": bytes, ...}, ...}."""
    nodes: list[list] = []  # [type, name, data_or_parent, size_or_next]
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


def imd5(data: bytes, compress: bool) -> bytes:
    """A banner part: LZ77-compressed for the layouts (as the GameCube banners'), as it is
    for the sound."""
    if compress:
        return G._imd5_wrap(data)
    return b"IMD5" + struct.pack(">I", len(data)) + bytes(8) + hashlib.md5(data).digest() + data


# --------------------------------------------------------------------------- music
RATE = 32000
BPM = 100
BEAT = 60 / BPM
BARS = 4
LENGTH = round(BARS * 4 * BEAT * RATE)


def midi_hz(n: int) -> float:
    return 440.0 * 2 ** ((n - 69) / 12)


def _note(n: int) -> int:
    names = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
    base = names[n[0]] + (1 if "#" in n else 0)
    return 12 * (int(n[-1]) + 1) + base


# A tune written for Sync: D major, I - vi - IV - V, four bars at 100 bpm, looping.
MELODY = [  # (beat, length in beats, note)
    (0, 0.5, "A4"),
    (0.5, 0.5, "D5"),
    (1, 1, "F#5"),
    (2, 0.5, "E5"),
    (2.5, 0.5, "F#5"),
    (3, 1, "A5"),
    (4, 1.5, "B5"),
    (5.5, 0.5, "A5"),
    (6, 1, "F#5"),
    (7, 1, "D5"),
    (8, 0.5, "E5"),
    (8.5, 0.5, "F#5"),
    (9, 1, "G5"),
    (10, 1, "B5"),
    (11, 0.5, "A5"),
    (11.5, 0.5, "G5"),
    (12, 1, "F#5"),
    (13, 1, "E5"),
    (14, 0.5, "C#5"),
    (14.5, 0.5, "E5"),
    (15, 1, "A4"),
]
CHORDS = [
    ("D3", ["D4", "F#4", "A4"]),
    ("B2", ["D4", "F#4", "B4"]),
    ("G2", ["D4", "G4", "B4"]),
    ("A2", ["C#4", "E4", "A4"]),
]


def render_music() -> np.ndarray:
    reps = 3  # render three times and keep the middle: its start carries the end's echoes
    total = LENGTH * reps
    out = np.zeros(total + RATE * 3)

    def add(start: float, sig: np.ndarray) -> None:
        i = round(start * RATE)
        out[i : i + len(sig)] += sig[: max(0, len(out) - i)]

    def marimba(freq: float, dur: float, amp: float) -> np.ndarray:
        n = int((dur + 1.2) * RATE)
        t = np.arange(n) / RATE
        env = np.exp(-t / 0.42) * np.minimum(1, t / 0.003)
        s = np.sin(2 * np.pi * freq * t) + 0.25 * np.exp(-t / 0.08) * np.sin(2 * np.pi * freq * 3.98 * t)
        s += 0.08 * np.exp(-t / 0.03) * np.sin(2 * np.pi * freq * 9.2 * t)
        return amp * env * s

    def pad(freq: float, dur: float, amp: float) -> np.ndarray:
        n = int((dur + 0.6) * RATE)
        t = np.arange(n) / RATE
        env = np.minimum(1, t / 0.06) * np.where(t < dur, 0.55 + 0.45 * np.exp(-t / 0.5), 0)
        rel = np.where(t >= dur, np.exp(-(t - dur) / 0.18) * (0.55 + 0.45 * math.exp(-dur / 0.5)), 0)
        env = env + rel
        s = 0
        for det in (-0.12, 0.12):  # two voices a few cents apart
            f = freq * 2 ** (det / 12)
            s = s + np.sin(2 * np.pi * f * t) + 0.3 * np.sin(4 * np.pi * f * t) + 0.08 * np.sin(6 * np.pi * f * t)
        return amp * env * s / 2

    def bass(freq: float, dur: float, amp: float) -> np.ndarray:
        n = int((dur + 0.3) * RATE)
        t = np.arange(n) / RATE
        env = np.minimum(1, t / 0.01) * np.exp(-t / 0.5) * np.where(t < dur, 1, np.exp(-(t - dur) / 0.06))
        return amp * env * (np.sin(2 * np.pi * freq * t) + 0.2 * np.sin(4 * np.pi * freq * t))

    rng = np.random.default_rng(7)

    def shaker(amp: float) -> np.ndarray:
        n = int(0.06 * RATE)
        t = np.arange(n) / RATE
        noise = rng.standard_normal(n)
        noise = np.diff(noise, prepend=0)  # brighter
        return amp * noise * np.exp(-t / 0.012) * np.minimum(1, t / 0.004)

    def kick(amp: float) -> np.ndarray:
        n = int(0.25 * RATE)
        t = np.arange(n) / RATE
        f = 50 + 70 * np.exp(-t / 0.03)
        return amp * np.sin(2 * np.pi * np.cumsum(f) / RATE) * np.exp(-t / 0.09)

    def click(amp: float) -> np.ndarray:
        n = int(0.08 * RATE)
        t = np.arange(n) / RATE
        return amp * (
            np.sin(2 * np.pi * 1800 * t) * np.exp(-t / 0.01) + 0.4 * rng.standard_normal(n) * np.exp(-t / 0.006)
        )

    for r in range(reps):
        base = r * LENGTH / RATE
        for beat, length, note in MELODY:
            add(base + beat * BEAT, marimba(midi_hz(_note(note)), length * BEAT, 0.30))
        for bar, (root, chord) in enumerate(CHORDS):
            start = base + bar * 4 * BEAT
            for n in chord:
                add(start, pad(midi_hz(_note(n)), 3.8 * BEAT, 0.07))
            rf = midi_hz(_note(root))
            for beat, mul in ((0, 1), (1.5, 1), (2, 2), (3, 1)):
                add(start + beat * BEAT, bass(rf * mul, 0.45 * BEAT, 0.26))
            for k in range(8):
                add(start + k * BEAT / 2, shaker(0.05 if k % 2 else 0.03))
            for beat in (0, 2):
                add(start + beat * BEAT, kick(0.33))
            for beat in (1, 3):
                add(start + beat * BEAT, click(0.07))

    # a little room: a few feedback echoes, low-passed
    wet = np.zeros_like(out)
    for delay, gain in ((0.031, 0.35), (0.047, 0.3), (0.071, 0.25), (0.113, 0.2)):
        d = int(delay * RATE)
        for k in range(1, 7):
            wet[k * d :] += out[: -k * d] * gain**k
    lp = np.convolve(wet, np.ones(6) / 6, mode="same")
    mix = out + 0.35 * lp
    loop = mix[LENGTH : 2 * LENGTH]
    loop = loop / np.max(np.abs(loop)) * 0.82
    return np.round(loop * 32767).astype(np.int16)


# --------------------------------------------------------------------------- DSP-ADPCM
def _coefs(pcm: np.ndarray) -> np.ndarray:
    """Eight predictor pairs (1.11 fixed point) that suit this sound: the best pair for
    each 14-sample frame, grouped into eight."""
    x = pcm.astype(np.float64)
    pairs, weights = [], []
    for i in range(2, len(x) - 14, 14):
        y = x[i : i + 14]
        a = np.stack([x[i - 1 : i + 13], x[i - 2 : i + 12]], axis=1)
        energy = float(np.dot(y, y))
        if energy < 1:
            continue
        c, *_ = np.linalg.lstsq(a, y, rcond=None)
        pairs.append(np.clip(c, -3.9, 3.9))
        weights.append(math.log1p(energy))
    p, w = np.array(pairs), np.array(weights)
    rng = np.random.default_rng(1)
    centers = np.vstack([[0.0, 0.0], [1.0, 0.0], p[rng.choice(len(p), 6, replace=False)]])
    for _ in range(30):
        d = ((p[:, None, :] - centers[None]) ** 2).sum(-1)
        lab = d.argmin(1)
        for k in range(2, 8):  # keep (0,0) and (1,0) for silence and steps
            m = lab == k
            if m.any():
                centers[k] = (p[m] * w[m, None]).sum(0) / w[m].sum()
    return np.clip(np.round(centers * 2048), -32768, 32767).astype(np.int64)


def adpcm_encode(pcm: np.ndarray) -> tuple[bytes, np.ndarray]:
    coefs = _coefs(pcm)
    c1, c2 = coefs[:, 0][:, None], coefs[:, 1][:, None]  # 8 x 1
    shifts = np.arange(12)[None, :]  # 1 x 12
    out = bytearray()
    h1, h2 = 0, 0
    x = pcm.astype(np.int64)
    n = len(x)
    for start in range(0, n, 14):
        frame = x[start : start + 14]
        frame = np.concatenate([frame, np.zeros(14 - len(frame), np.int64)])
        y1 = np.full((8, 12), h1)
        y2 = np.full((8, 12), h2)
        err = np.zeros((8, 12))
        nib = np.zeros((14, 8, 12), np.int64)
        for k in range(14):
            pred = (c1 * y1 + c2 * y2 + 1024) >> 11
            q = np.clip(np.round((frame[k] - pred) / (1 << shifts)), -8, 7).astype(np.int64)
            val = np.clip(pred + ((q << shifts) << 11 >> 11), -32768, 32767)
            err += (frame[k] - val) ** 2
            nib[k] = q
            y2, y1 = y1, val
        ci, si = np.unravel_index(np.argmin(err), err.shape)
        out.append(ci << 4 | si)
        q = nib[:, ci, si] & 0xF
        for k in range(0, 14, 2):
            out.append(q[k] << 4 | q[k + 1])
        h1, h2 = int(y1[ci, si]), int(y2[ci, si])
    return bytes(out), coefs


def adpcm_decode(data: bytes, coefs: np.ndarray, n: int) -> np.ndarray:
    """For the preview: what the Wii will play."""
    out, h1, h2 = [], 0, 0
    for f in range(0, len(data), 8):
        ps = data[f]
        c1, c2 = int(coefs[ps >> 4][0]), int(coefs[ps >> 4][1])
        sh = ps & 0xF
        for b in data[f + 1 : f + 8]:
            for nibble in (b >> 4, b & 0xF):
                q = nibble - 16 if nibble >= 8 else nibble
                v = ((q << sh) << 11) + 1024 + c1 * h1 + c2 * h2 >> 11
                v = max(-32768, min(32767, v))
                out.append(v)
                h2, h1 = h1, v
    return np.array(out[:n], np.int16)


def bns(pcm: np.ndarray) -> tuple[bytes, np.ndarray]:
    data, coefs = adpcm_encode(pcm)
    n = len(pcm)
    # INFO, laid out like the BNS files the Wii Menu plays (mono)
    info = struct.pack(">BBBBHHII", 0, 1, 1, 0, RATE, 0, 0, n)
    info += struct.pack(">II", 0x18, 0)  # channel table at 0x18
    info += struct.pack(">I", 0x1C)  # channel 0's entry
    info += struct.pack(">III", 0, 0x28, 0)  # its data (from DATA) and its coefficients (from INFO+8)
    info += struct.pack(">16h", *coefs.flatten().tolist())
    info += struct.pack(">HHhhHhh", 0, data[0], 0, 0, data[0], 0, 0) + bytes(2)
    info_chunk = b"INFO" + struct.pack(">I", 8 + len(info)) + info
    data_chunk = b"DATA" + struct.pack(">I", 8 + len(data)) + data
    head = b"BNS " + struct.pack(">HHIHH", 0xFEFF, 0x0100, 0x20 + len(info_chunk) + len(data_chunk), 0x20, 2)
    head += struct.pack(">IIII", 0x20, len(info_chunk), 0x20 + len(info_chunk), len(data_chunk))
    return head + info_chunk + data_chunk, adpcm_decode(data, coefs, n)


# --------------------------------------------------------------------------- the tile
def icon() -> tuple[bytes, Image.Image]:
    lay = Layout(608, 456)
    lay.null("RootPane", 0, 0, 608, 456)
    lay.children()
    lay.pic("P_bg", "bg.tpl", 0, 0, 128, 96)
    lay.null("N_logo", 0, 10, 50, 50)
    lay.children()
    lay.pic("P_tile", "tile.tpl", 0, 0, 50, 50, flags=3)
    lay.pic("P_ring", "ring.tpl", 0, 0, 50, 50, flags=3)
    lay.pic("P_disc", "disc.tpl", 0, 0, 50, 50, flags=3)
    lay.end()
    name = text_image(NAME, FONT_BOLD, 30)
    lay.pic("P_name", "name.tpl", 0, -31, name.width / 2, name.height / 2, color=TEXT)
    lay.end()

    bg = _gradient(8, 96, (255, 255, 255), (222, 229, 236))
    tex = {
        "bg.tpl": tpl(bg, tpl_rgb565),
        "tile.tpl": tpl(logo_tile(128), tpl_rgb5a3),
        "ring.tpl": tpl(logo_ring(128), tpl_ia4),
        "disc.tpl": tpl(logo_disc(128), tpl_rgb5a3),
        "name.tpl": tpl(name, tpl_ia4),
    }
    # the Wii Menu doesn't play a long tile animation (one of 480 frames stayed still,
    # on a Wii and in Dolphin), so the loop is 180 frames: a turn, a pulse, a pause
    anim = brlan(
        180,
        True,
        {
            "P_ring": [(ROT, eased((0, 0), (20, 0), (100, -360), (180, -360)))],
            "P_disc": [
                (SX, eased((0, 1), (95, 1), (112, 1.08), (135, 1), (180, 1))),
                (SY, eased((0, 1), (95, 1), (112, 1.08), (135, 1), (180, 1))),
            ],
        },
    )
    arc = {"arc": {"anim": {"icon.brlan": anim}, "blyt": {"icon.brlyt": lay.build()}, "timg": tex}}

    # preview at 2x, as the Wii Menu shows the tile (about 256 x 192 on a 640 x 480 screen)
    pv = bg.resize((256, 192)).convert("RGBA")
    for im in (logo_tile(100), logo_ring(100).convert("RGBA"), logo_disc(100)):
        pv.alpha_composite(im, (78, 26))
    tint = Image.new("RGBA", name.size, TEXT + (255,))
    tint.putalpha(name.getchannel("A"))
    pv.alpha_composite(tint, ((256 - name.width) // 2, 96 + 62 - name.height // 2))
    return u8(arc), pv


# --------------------------------------------------------------------------- the banner
LOGO_X, LOGO_Y, LOGO = -165, 18, 190
TEXT_X = 118  # the centre of the text column


def banner() -> tuple[bytes, Image.Image]:
    lay = Layout(608, 456)
    lay.null("RootPane", 0, 0, 608, 456)
    lay.children()
    lay.pic("P_bg", "bg.tpl", 0, 0, 608, 456)
    lay.pic("P_ring1", "dash12.tpl", LOGO_X, LOGO_Y, 400, 400, color=(196, 222, 242))
    lay.pic("P_ring2", "dash8.tpl", LOGO_X, LOGO_Y, 290, 290, color=(214, 232, 246))
    lay.null("N_logo", LOGO_X, LOGO_Y, LOGO, LOGO)
    lay.children()
    lay.pic("P_tile", "tile.tpl", 0, 0, LOGO, LOGO, flags=3)
    lay.pic("P_ring", "ring.tpl", 0, 0, LOGO, LOGO, flags=3)
    lay.pic("P_disc", "disc.tpl", 0, 0, LOGO, LOGO, flags=3)
    lay.end()
    title = text_image(NAME, FONT_BOLD, 46)
    lay.pic("P_title", "title.tpl", TEXT_X, 40, title.width, title.height, color=TEXT)
    sub_text = "Your channels and saves,"
    sub2_text = "in step with ReWii"
    sub = text_image(sub_text, FONT, 21)
    sub2 = text_image(sub2_text, FONT, 21)
    lay.pic("P_sub", "sub.tpl", TEXT_X, -14, sub.width, sub.height, color=ACCENT)
    lay.pic("P_sub2", "sub2.tpl", TEXT_X, -42, sub2.width, sub2.height, color=ACCENT)
    lay.end()

    bg = _gradient(8, 128, (252, 253, 254), (214, 224, 234))
    tex = {
        "bg.tpl": tpl(bg, tpl_rgb565),
        "dash12.tpl": tpl(dashed_ring(256, 12, 3.0, 9), tpl_ia4),
        "dash8.tpl": tpl(dashed_ring(256, 8, 4.0, 14), tpl_ia4),
        "tile.tpl": tpl(logo_tile(256), tpl_rgb5a3),
        "ring.tpl": tpl(logo_ring(256), tpl_ia4),
        "disc.tpl": tpl(logo_disc(256), tpl_rgb5a3),
        "title.tpl": tpl(title, tpl_ia4),
        "sub.tpl": tpl(sub, tpl_ia4),
        "sub2.tpl": tpl(sub2, tpl_ia4),
    }
    start = brlan(
        60,
        False,
        {
            "P_ring1": [(ALPHA, eased((0, 0), (40, 255)))],
            "P_ring2": [(ALPHA, eased((0, 0), (40, 255)))],
            "N_logo": [
                (ALPHA, eased((0, 0), (18, 255))),
                (SX, eased((0, 0.6), (30, 1))),
                (SY, eased((0, 0.6), (30, 1))),
            ],
            "P_ring": [(ROT, eased((0, 140), (45, 0)))],
            "P_title": [
                (ALPHA, eased((0, 0), (10, 0), (30, 255))),
                (TX, eased((0, TEXT_X + 40), (10, TEXT_X + 40), (40, TEXT_X))),
            ],
            "P_sub": [
                (ALPHA, eased((0, 0), (24, 0), (44, 255))),
                (TX, eased((0, TEXT_X + 30), (24, TEXT_X + 30), (52, TEXT_X))),
            ],
            "P_sub2": [
                (ALPHA, eased((0, 0), (30, 0), (50, 255))),
                (TX, eased((0, TEXT_X + 30), (30, TEXT_X + 30), (58, TEXT_X))),
            ],
        },
    )
    pulse = eased((0, 1), (150, 1), (168, 1.07), (196, 1), (390, 1), (408, 1.07), (436, 1), (480, 1))
    loop = brlan(
        480,
        True,
        {
            "P_ring1": [(ROT, linear(0, 0, 480, -30))],
            "P_ring2": [(ROT, linear(0, 0, 480, 45))],
            "P_ring": [(ROT, eased((0, 0), (80, 0), (160, -360), (320, -360), (400, -720), (480, -720)))],
            "P_disc": [(SX, pulse), (SY, pulse)],
        },
    )
    arc = {
        "arc": {
            "anim": {"banner_Start.brlan": start, "banner_Loop.brlan": loop},
            "blyt": {"banner.brlyt": lay.build()},
            "timg": tex,
        }
    }

    pv = bg.resize((608, 456)).convert("RGBA")
    cx, cy = 304, 228

    def put(im: Image.Image, x: float, y: float, color=None) -> None:
        im = im.convert("RGBA")
        if color is not None:
            t = Image.new("RGBA", im.size, color + (255,))
            t.putalpha(im.getchannel("A"))
            im = t
        pv.alpha_composite(im, (round(cx + x - im.width / 2), round(cy - y - im.height / 2)))

    put(dashed_ring(256, 12, 3.0, 9).resize((400, 400)), LOGO_X, LOGO_Y, (196, 222, 242))
    put(dashed_ring(256, 8, 4.0, 14).resize((290, 290)), LOGO_X, LOGO_Y, (214, 232, 246))
    for im in (logo_tile(LOGO), logo_ring(LOGO), logo_disc(LOGO)):
        put(im, LOGO_X, LOGO_Y)
    put(title, TEXT_X, 40, TEXT)
    put(sub, TEXT_X, -14, ACCENT)
    put(sub2, TEXT_X, -42, ACCENT)
    return u8(arc), pv


# --------------------------------------------------------------------------- the whole banner
def imet(sizes: tuple[int, int, int]) -> bytes:
    block = bytearray(0x600)
    block[0x40:0x58] = b"IMET" + struct.pack(">IIIII", 0x600, 3, *sizes)
    name = NAME.encode("utf-16-be")
    for lang in range(10):
        a = 0x5C + lang * 84
        block[a : a + len(name)] = name
    block[0x5F0:0x600] = hashlib.md5(bytes(block)).digest()
    return bytes(block)


def main() -> None:
    PREVIEW.mkdir(parents=True, exist_ok=True)
    icon_u8, icon_pv = icon()
    banner_u8, banner_pv = banner()
    pcm = render_music()
    sound, decoded = bns(pcm)
    meta = {
        "meta": {
            "banner.bin": imd5(banner_u8, True),
            "icon.bin": imd5(icon_u8, True),
            "sound.bin": imd5(sound, False),
        }
    }
    data = bytes(0x40) + imet((len(icon_u8), len(banner_u8), len(sound))) + u8(meta)
    OUT.write_bytes(data)
    icon_pv.save(PREVIEW / "tile.png")
    banner_pv.save(PREVIEW / "banner.png")
    with wave.open(str(PREVIEW / "music.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(np.concatenate([decoded] * 2).astype(">i2").byteswap().tobytes())
    snr = 10 * math.log10(np.sum(pcm.astype(float) ** 2) / max(1, np.sum((pcm.astype(float) - decoded) ** 2)))
    print(
        f"{OUT.relative_to(ROOT)}: {len(data)} bytes (icon {len(icon_u8)}, banner {len(banner_u8)}, "
        f"sound {len(sound)}, {len(pcm) / RATE:.1f} s, ADPCM SNR {snr:.1f} dB)"
    )


if __name__ == "__main__":
    main()
