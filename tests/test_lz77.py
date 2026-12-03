"""The fast LZ10 compressor must produce what a standard decoder (libWiiPy's) reads back."""

import os
import random

import pytest
from libWiiPy.archive import lz77 as reference

from rewii.core import lz77


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"a",
        b"ab",
        b"abc",
        b"abcabcabcabc",
        bytes(70000),
        os.urandom(5000),
        b"x" * 18 + b"y" + b"x" * 18,  # longest match, then a literal
        os.urandom(4096) + os.urandom(10) + b"",  # nothing repeats
    ],
)
def test_round_trip(data):
    assert reference.decompress_lz77(lz77.compress(data)) == data


def test_matches_reach_back_to_the_window_edge():
    rnd = random.Random(7)
    chunk = bytes(rnd.getrandbits(8) for _ in range(40))
    filler = bytes(rnd.getrandbits(8) for _ in range(4096 - 40))
    data = chunk + filler + chunk + bytes(rnd.getrandbits(8) for _ in range(30)) + chunk
    assert reference.decompress_lz77(lz77.compress(data)) == data


def test_real_banner_parts_round_trip_and_shrink():
    from rewii.core import gcforwarder as GC
    from rewii.core.forwarder import asset

    body = asset("gc_banner_template.bnr")[0x640:]
    files = GC._u8_files(body)
    for name in ("banner.bin", "icon.bin"):
        raw = GC._imd5_unwrap(body[files[name][0] : sum(files[name])])
        packed = lz77.compress(raw)
        assert packed[:4] == b"LZ77" and packed[4] == 0x10
        assert reference.decompress_lz77(packed) == raw
        assert len(packed) < len(raw) // 2
