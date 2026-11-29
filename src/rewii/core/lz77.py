"""Nintendo LZ77 ("LZ10", type 0x10) compression, as used inside Wii banners.

libWiiPy can do this too, but its pure-Python matcher takes ~6 s per banner part;
this one keeps, for every 3-byte prefix, the positions it was seen at and only
compares against those, which makes a banner take a few hundredths of a second.
The output is the standard format any LZ10 decoder (the Wii Menu's included) reads.
"""
from __future__ import annotations

import struct

MIN_MATCH = 3
MAX_MATCH = 18           # 4 bits of length (+3)
WINDOW = 4096            # 12 bits of distance (+1)
MAX_CANDIDATES = 64      # how many earlier positions of the same prefix are tried


def compress(data: bytes) -> bytes:
    """Compress ``data``. Returns ``b"LZ77"`` + the LZ10 stream (header 0x10 + size)."""
    n = len(data)
    if n >= 1 << 24:
        raise ValueError("LZ10 can only hold 16 MB")
    out = bytearray(b"LZ77")
    out += struct.pack("<I", (n << 8) | 0x10)
    heads: dict[bytes, list[int]] = {}
    i = 0
    while i < n:
        flag_pos = len(out)
        out.append(0)
        flags = 0
        for bit in range(8):
            if i >= n:
                break
            best_len = best_dist = 0
            if i + MIN_MATCH <= n:
                key = data[i:i + MIN_MATCH]
                cands = heads.get(key)
                if cands:
                    limit = min(MAX_MATCH, n - i)
                    for j in reversed(cands[-MAX_CANDIDATES:]):
                        dist = i - j
                        if dist > WINDOW:
                            break
                        length = MIN_MATCH
                        while length < limit and data[j + length] == data[i + length]:
                            length += 1
                        if length > best_len:
                            best_len, best_dist = length, dist
                            if length == limit:
                                break
            if best_len >= MIN_MATCH:
                flags |= 0x80 >> bit
                v = ((best_len - MIN_MATCH) << 12) | (best_dist - 1)
                out += struct.pack(">H", v)
                step = best_len
            else:
                out.append(data[i])
                step = 1
            for k in range(i, min(i + step, n - MIN_MATCH + 1)):
                heads.setdefault(data[k:k + MIN_MATCH], []).append(k)
            i += step
        out[flag_pos] = flags
    return bytes(out)
